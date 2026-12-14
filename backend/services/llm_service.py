"""Streaming LLM service backed by LangChain and a LangGraph boundary."""
import asyncio
import logging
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
        groups.append(normalized)
    return groups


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
    ) -> AsyncGenerator[str, None]:
        """Yield text chunks from the configured LangChain chat model."""
        yielded_any = False
        for attempt in range(2):
            try:
                if self.tools_enabled:
                    state = make_initial_state(
                        conversation_history,
                        session_id=session_id,
                        user_id=user_id,
                        turn_id=turn_id,
                        generation_id=generation_id,
                        retrieved_context=retrieved_context,
                    )
                    async for chunk in self.graph.astream(
                        to_langchain_messages(state),
                        session_id=session_id,
                        user_id=user_id,
                        turn_id=turn_id,
                        generation_id=generation_id,
                        granted_scopes=(
                            (granted_scopes or frozenset())
                            | get_default_google_oauth_service().scopes_for_user(user_id)
                            | get_default_microsoft_oauth_service().scopes_for_user(user_id)
                        ),
                    ):
                        text = self._text_content(getattr(chunk, "content", chunk))
                        if text:
                            yielded_any = True
                            yield text
                else:
                    async for text in self.graph.astream(
                        conversation_history,
                        session_id=session_id,
                        user_id=user_id,
                        turn_id=turn_id,
                        generation_id=generation_id,
                        retrieved_context=retrieved_context,
                    ):
                        if text:
                            yielded_any = True
                            yield text
                return
            except Exception as exc:
                err_lower = str(exc).lower()
                is_rate_limit = "429" in err_lower or "rate_limit" in err_lower
                if attempt == 0 and not yielded_any and is_rate_limit:
                    logger.warning("LLM stream hit rate limit; retrying once after 1.8s.")
                    await asyncio.sleep(1.8)
                    continue
                logger.error("Error streaming response from %s: %s", settings.LLM_PROVIDER, exc)
                if is_rate_limit:
                    yield "I hit a temporary rate limit with the language model. Please wait two seconds and try again."
                else:
                    yield "I encountered an error processing your request."
                return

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
