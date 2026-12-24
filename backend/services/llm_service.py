"""Streaming LLM service backed by LangChain and a LangGraph boundary."""
import asyncio
import logging
import math
import re
from collections.abc import AsyncGenerator
from backend.core.config import settings
from backend.agent.graph import VoiceAgentGraph
from backend.agent.nodes import to_langchain_messages
from backend.agent.state import make_initial_state
from backend.llm.graph import VoiceAgentGraph as ToolVoiceAgentGraph
from backend.providers.llm.factory import build_provider
from backend.tools.registry import ToolRegistry
from backend.integrations.google_oauth import get_default_google_oauth_service
from backend.integrations.microsoft_oauth import get_default_microsoft_oauth_service
from backend.tools.schemas import ToolContext, ToolResult

logger = logging.getLogger("uvicorn.error")


class ProviderTurnError(RuntimeError):
    """A provider call failed or timed out; the turn must end visibly."""

    def __init__(self, message: str, *, code: str = "PROVIDER_FAILURE", retryable: bool = True):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def effective_tool_groups(config=settings) -> list[str]:
    """Filter configured tool groups to only those whose runtime dependencies exist."""
    groups: list[str] = []
    has_google = bool(
        (getattr(config, "GOOGLE_OAUTH_CLIENT_ID", "") and getattr(config, "GOOGLE_OAUTH_CLIENT_SECRET", ""))
        or getattr(config, "GOOGLE_ACCESS_TOKEN", "")
    )
    has_workspace = bool(getattr(config, "WORKSPACE_ROOTS", None))
    has_telephony = bool(
        getattr(config, "TWILIO_ACCOUNT_SID", "")
        and getattr(config, "TWILIO_AUTH_TOKEN", "")
        and getattr(config, "TWILIO_FROM_NUMBER", "")
    )
    for group in getattr(config, "TOOL_GROUPS", []):
        normalized = str(group).strip().lower()
        if not normalized:
            continue
        if normalized == "google" and not has_google:
            continue
        if normalized == "workspace" and not has_workspace:
            continue
        if normalized == "telephony" and not has_telephony:
            continue
        if normalized not in groups:
            groups.append(normalized)
    # Safe + knowledge-base tools have no external dependency and are named
    # in the system prompt; always register them even if a stale .env
    # TOOL_GROUPS predates the knowledge group (else the model calls
    # knowledge_base_list, which is not in request.tools, and the turn dies).
    for always in ("safe", "knowledge", "memory", "reminders"):
        if always not in groups:
            groups.append(always)
    return groups


def parse_retry_after_seconds(error_text: str, default: float = 2.0) -> float:
    """Extract provider retry-after hint (e.g. Groq 'try again in 23.5s')."""
    text = str(error_text or "")
    match = re.search(r"try again in\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|s|sec|seconds|m|min|minutes)?", text, re.I)
    if not match:
        match = re.search(r"retry[-_ ]?after[^0-9]*([0-9]+(?:\.[0-9]+)?)", text, re.I)
    if not match:
        return default
    value = float(match.group(1))
    unit = (match.group(2) or "s").lower() if match.lastindex and match.lastindex >= 2 else "s"
    if unit == "ms":
        value /= 1000.0
    elif unit.startswith("m"):
        value *= 60.0
    return max(0.5, min(value, 300.0))


class LLMService:
    """Expose one provider-neutral streaming interface to the pipeline."""
    def __init__(self, on_tool_event=None):
        self.model = build_provider(settings)
        self.on_tool_event = on_tool_event
        self.tool_registry = ToolRegistry(
            groups=effective_tool_groups(settings),
            core_only=getattr(settings, "CORE_TOOLS_ONLY", True),
        )
        self.tools_enabled = False
        self._rate_limited_until = 0.0  # monotonic cooldown gate
        self.graph = VoiceAgentGraph(self.model)
        if settings.TOOLS_ENABLED and self.model is not None:
            try:
                self.graph = ToolVoiceAgentGraph(
                    self.model,
                    tools=self.tool_registry.tools,
                    tool_definitions=self.tool_registry.definitions,
                    max_tool_calls=settings.MAX_TOOL_CALLS_PER_TURN,
                    on_tool_event=on_tool_event,
                )
                self.tools_enabled = True
            except Exception as exc:
                logger.warning("Tool graph is unavailable; using tool-free graph: %s", exc)

    @property
    def is_configured(self) -> bool:
        """True when a real LLM model is available (not the canned reply)."""
        return self.model is not None

    async def _raw_stream(self, conversation_history, *, session_id, user_id, turn_id, generation_id, granted_scopes, retrieved_context, tenant_id=""):
        long_term_memories: list[str] = []
        if getattr(settings, "LONG_TERM_MEMORY_ENABLED", True):
            try:
                from backend.memory.long_term import extract_auto_memories, get_long_term_memory
                store = get_long_term_memory()
                last_user = next((str(m.get("content","")) for m in reversed(conversation_history) if m.get("role")=="user"), "")
                for fact in extract_auto_memories(last_user):
                    store.remember(user_id, tenant_id or user_id, fact, source="auto")
                long_term_memories = store.relevant(user_id, tenant_id or user_id, last_user)
            except Exception as exc:
                logger.warning("Long-term memory unavailable this turn: %s", exc)
        if self.tools_enabled:
            state = make_initial_state(
                conversation_history,
                session_id=session_id,
                user_id=user_id,
                turn_id=turn_id,
                generation_id=generation_id,
                retrieved_context=retrieved_context,
                long_term_memories=long_term_memories,
            )
            async for chunk in self.graph.astream(
                to_langchain_messages(state),
                session_id=session_id,
                user_id=user_id,
                turn_id=turn_id,
                generation_id=generation_id,
                tenant_id=tenant_id or user_id,
                granted_scopes=(
                    (granted_scopes or frozenset())
                    | get_default_google_oauth_service().scopes_for_user(user_id)
                    | get_default_microsoft_oauth_service().scopes_for_user(user_id)
                ),
            ):
                text = self._text_content(getattr(chunk, "content", chunk))
                if text:
                    yield text
        else:
            async for text in self.graph.astream(
                conversation_history,
                session_id=session_id,
                user_id=user_id,
                turn_id=turn_id,
                generation_id=generation_id,
                retrieved_context=retrieved_context,
                long_term_memories=long_term_memories,
            ):
                if text:
                    yield text

    async def stream_response(
        self,
        conversation_history: list[dict[str, str]],
        *,
        session_id: str = "local-session",
        user_id: str = "anonymous",
        turn_id: str = "local-turn",
        generation_id: str = "local-generation",
        granted_scopes: frozenset[str] | None = None,
        retrieved_context: list[dict] | None = None,
        tenant_id: str = "",
    ) -> AsyncGenerator[str, None]:
        """Yield text chunks, failing visibly instead of hanging.

        Each chunk must arrive within the provider read timeout; a
        stalled or failing provider raises ProviderTurnError so the
        pipeline can show the user an error and end the turn.
        """
        yielded_any = False
        # Cooldown gate: after a 429, wait out the provider window inside
        # the turn (spoken progress covers the wait) instead of sending
        # immediately and burning more TPM on another doomed request.
        import time as _gate_time
        remaining_cooldown = getattr(self, "_rate_limited_until", 0.0) - _gate_time.monotonic()
        if remaining_cooldown > 45:
            raise ProviderTurnError(
                f"I hit a temporary rate limit with the language model. Please wait about {math.ceil(remaining_cooldown)} seconds and try again.",
                code="PROVIDER_RATE_LIMITED",
            )
        if remaining_cooldown > 0:
            logger.warning("LLM rate-limit cooldown: waiting %.1fs before sending.", remaining_cooldown)
            await asyncio.sleep(remaining_cooldown)
        idle_timeout = float(getattr(settings, "PROVIDER_TURN_TIMEOUT_SECONDS", 60.0))
        total_timeout = float(getattr(settings, "PROVIDER_TURN_TOTAL_TIMEOUT_SECONDS", 180.0))
        import time as _time
        deadline = _time.monotonic() + total_timeout
        for attempt in range(2):
            stream = self._raw_stream(
                conversation_history,
                session_id=session_id,
                user_id=user_id,
                turn_id=turn_id,
                generation_id=generation_id,
                granted_scopes=granted_scopes,
                retrieved_context=retrieved_context,
                tenant_id=tenant_id or user_id,
            )
            iterator = stream.__aiter__()
            try:
                while True:
                    remaining = deadline - _time.monotonic()
                    if remaining <= 0:
                        raise asyncio.TimeoutError()
                    try:
                        text = await asyncio.wait_for(iterator.__anext__(), timeout=min(idle_timeout, remaining))
                    except StopAsyncIteration:
                        break
                    yielded_any = True
                    yield text
                return
            except asyncio.TimeoutError as exc:
                logger.error("LLM stream from %s timed out after %.0fs", settings.LLM_PROVIDER, idle_timeout)
                raise ProviderTurnError(
                    "The language model took too long to respond. Please try again.",
                    code="PROVIDER_TIMEOUT",
                ) from exc
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_lower = str(exc).lower()
                is_rate_limit = "429" in err_lower or "rate_limit" in err_lower
                is_bad_tool_json = (
                    "failed to parse tool call" in err_lower
                    or "parse tool call arguments" in err_lower
                    or "tool call arguments as json" in err_lower
                )
                if is_rate_limit:
                    wait = parse_retry_after_seconds(str(exc))
                    import time as _rl_time
                    self._rate_limited_until = _rl_time.monotonic() + wait
                    if attempt == 0 and not yielded_any and wait <= 40:
                        # Wait out the window and retry once in-turn; the
                        # pipeline's spoken progress covers the silence.
                        logger.warning("LLM stream hit rate limit; retrying once after %.1fs.", wait)
                        await asyncio.sleep(wait)
                        self._rate_limited_until = 0.0
                        continue
                if attempt == 0 and not yielded_any and is_bad_tool_json:
                    logger.warning("LLM emitted malformed tool-call JSON; retrying turn once.")
                    continue
                is_unbound_tool = (
                    "not in request.tools" in err_lower
                    or "attempted to call tool" in err_lower
                )
                if attempt == 0 and not yielded_any and is_unbound_tool and self.tools_enabled:
                    # Model called a tool outside the intent subset (the
                    # prompt may name it). Nothing executed yet, so retry
                    # the turn once with the full core tool set bound.
                    logger.warning("LLM called an unbound tool; retrying turn once with full tool set.")
                    self.graph.force_full_tools_once = True
                    continue
                logger.error("Error streaming response from %s: %s", settings.LLM_PROVIDER, exc)
                if is_rate_limit:
                    wait = math.ceil(parse_retry_after_seconds(str(exc)))
                    raise ProviderTurnError(
                        f"I hit a temporary rate limit with the language model. Please wait about {wait} seconds and try again.",
                        code="PROVIDER_RATE_LIMITED",
                    ) from exc
                if is_bad_tool_json:
                    raise ProviderTurnError(
                        "The language model produced an invalid tool request. Please try again.",
                        code="PROVIDER_FAILURE",
                    ) from exc
                raise ProviderTurnError(
                    "The language model could not be reached. Please check the provider configuration and try again.",
                    code="PROVIDER_FAILURE",
                ) from exc
            finally:
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:
                        pass

    async def resolve_tool_confirmation(self, confirmation_id: str, approved: bool, *, session_id: str, user_id: str, turn_id: str, generation_id: str) -> ToolResult | None:
        """Resume or reject a pending executor confirmation for this session."""
        if not self.tools_enabled:
            return None
        return await self.graph.resume_confirmation(
            confirmation_id,
            approved,
            session_id=session_id,
            turn_id=turn_id,
            generation_id=generation_id,
        )

    async def resolve_tool_confirmation_with_summary(self, confirmation_id: str, approved: bool, *, session_id: str, user_id: str, turn_id: str, generation_id: str) -> tuple[ToolResult | None, str]:
        """Resume or reject a pending confirmation and return both ToolResult and resumed LLM text."""
        result = await self.resolve_tool_confirmation(
            confirmation_id,
            approved,
            session_id=session_id,
            user_id=user_id,
            turn_id=turn_id,
            generation_id=generation_id,
        )
        summary = str(getattr(self.graph, "last_resume_text", "") or "").strip()
        return result, summary

    @staticmethod
    def _text_content(content) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in content)
        return str(content or "")
