"""LangGraph boundary for the conversational response agent."""
import asyncio
import contextlib
from typing import Annotated, Awaitable, Callable, TypedDict, Sequence
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import tools_condition
from langgraph.types import Command, Interrupt, _interrupt_id
from langgraph._internal._constants import (
    CONFIG_KEY_CHECKPOINT_NS,
    CONFIG_KEY_SCRATCHPAD,
    CONFIG_KEY_SEND,
    RESUME,
)
from backend.tools.executor import ToolExecutor
from backend.tools.registry import ToolDefinition, ToolRegistry, select_tool_names
from backend.tools.schemas import ToolCallRequest, ToolContext


def _interrupt_with_config(value: object, config: RunnableConfig):
    """Python 3.10-safe LangGraph interrupt that reads config directly."""
    conf = config["configurable"]
    scratchpad = conf[CONFIG_KEY_SCRATCHPAD]
    idx = scratchpad.interrupt_counter()
    if scratchpad.resume and idx < len(scratchpad.resume):
        resume_value = scratchpad.resume[idx]
        conf[CONFIG_KEY_SEND]([(RESUME, scratchpad.resume[: idx + 1])])
        return resume_value
    null_resume = scratchpad.get_null_resume(True)
    if null_resume is not None:
        scratchpad.resume.append(null_resume)
        conf[CONFIG_KEY_SEND]([(RESUME, scratchpad.resume)])
        return null_resume
    raise GraphInterrupt(
        (
            Interrupt(
                value=value,
                id=_interrupt_id(conf[CONFIG_KEY_CHECKPOINT_NS], len(scratchpad.resume)),
            ),
        )
    )

class VoiceAgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    session_id: str
    user_id: str
    turn_id: str
    generation_id: str
    granted_scopes: frozenset[str]
    tenant_id: str
    tool_call_count: int

class VoiceAgentGraph:
    """Compiled graph and insertion point for tools and memory."""
    def __init__(
        self,
        model: BaseChatModel,
        tools: Sequence[BaseTool] = (),
        tool_definitions: Sequence[ToolDefinition] = (),
        max_tool_calls: int = 4,
        on_tool_event: Callable[[dict], Awaitable[None]] | None = None,
    ):
        self.model = model
        self.tools = list(tools)
        self.tool_definitions = {definition.tool.name: definition for definition in tool_definitions}
        self.max_tool_calls = max_tool_calls
        self.on_tool_event = on_tool_event
        self._tool_calls = 0
        self.force_full_tools_once = False
        self._last_confirmation_result = None
        self.last_resume_text = ""
        self.last_resume_interrupted = False
        self.bound_model = model.bind_tools(self.tools) if self.tools else model
        self.executor = ToolExecutor(
            ToolRegistry(tool_definitions or None),
            on_status=self._emit_tool_event,
        )
        builder = StateGraph(VoiceAgentState)
        builder.add_node("respond", self._respond)
        builder.add_edge(START, "respond")
        if self.tools:
            builder.add_node("tools", self._run_tools)
            builder.add_conditional_edges("respond", tools_condition, {"tools": "tools", END: END})
            builder.add_edge("tools", "respond")
        else:
            builder.add_edge("respond", END)
        # Approval pauses must be resumable by the authenticated WebSocket
        # client.  Step 10 replaces this process-local checkpointer with a
        # durable store, but the graph contract is already native LangGraph.
        self.graph = builder.compile(checkpointer=InMemorySaver())

    async def _emit_tool_event(self, payload: dict):
        if self.on_tool_event is not None:
            await self.on_tool_event(payload)

    async def _run_tools(self, state: VoiceAgentState, config: RunnableConfig) -> dict[str, object]:
        """Execute model-selected tools with policy, timeout, and status hooks."""
        last_message = state["messages"][-1]
        tool_messages: list[BaseMessage] = []
        tool_call_count = int(state.get("tool_call_count", 0))
        for call in getattr(last_message, "tool_calls", []):
            name = call.get("name", "unknown")
            call_id = call.get("id", name)
            definition = self.tool_definitions.get(name)
            if definition is None:
                tool_call_count += 1
                content = f"Tool '{name}' is not registered."
                await self._emit_tool_event({"tool_name": name, "call_id": call_id, "status": "failed", "detail": content})
            elif tool_call_count >= self.max_tool_calls:
                tool_call_count += 1
                content = "The tool call limit for this turn has been reached."
                await self._emit_tool_event({"tool_name": name, "call_id": call_id, "status": "failed", "detail": content})
            else:
                arguments = dict(call.get("args", {}))
                idempotency_key = arguments.pop("idempotency_key", None)
                request = ToolCallRequest(tool_name=name, call_id=call_id, arguments=arguments, idempotency_key=idempotency_key)
                context = ToolContext(
                    session_id=state.get("session_id", "legacy-session"),
                    user_id=state.get("user_id", "legacy-user"),
                    turn_id=state.get("turn_id", "legacy-turn"),
                    generation_id=state.get("generation_id", "legacy-generation"),
                    granted_scopes=state.get("granted_scopes", frozenset()),
                    tenant_id=state.get("tenant_id", "") or state.get("user_id", "legacy-user"),
                )
                result = await self.executor.execute(request, context)
                if result.status == "success":
                    tool_call_count += 1
                    content = str(result.output)
                elif result.status == "confirmation_required":
                    decision = _interrupt_with_config({
                        "kind": "tool_confirmation",
                        "confirmation_id": result.confirmation_id,
                        "tool_name": name,
                        "call_id": call_id,
                        "prompt": result.error_message or "User confirmation is required before this tool can run.",
                        "action": result.confirmation_action or "",
                        "details": result.confirmation_details,
                        "spoken_prompt": result.confirmation_spoken_prompt or "",
                    }, config)
                    if not isinstance(decision, dict) or decision.get("confirmation_id") != result.confirmation_id:
                        resumed = await self.executor.reject_confirmation(result.confirmation_id or "", context)
                    elif decision.get("approved") is True:
                        resumed = await self.executor.execute_confirmation(result.confirmation_id or "", context)
                    else:
                        resumed = await self.executor.reject_confirmation(result.confirmation_id or "", context)
                    self._last_confirmation_result = resumed
                    tool_call_count += 1
                    if resumed.status == "cancelled" and resumed.error_code == "CONFIRMATION_DECLINED":
                        # Declined: no further tool calls this turn (a retry
                        # with tweaked args would re-prompt the user).
                        tool_call_count = max(tool_call_count, self.max_tool_calls)
                    if resumed.status == "success":
                        content = str(resumed.output)
                    else:
                        content = resumed.error_message or "The requested tool action was not completed."
                else:
                    tool_call_count += 1
                    content = result.error_message or "Tool execution failed."
            if len(content) > 2_500:
                content = content[:2_500] + "... [truncated]"
            tool_messages.append(ToolMessage(content=content, tool_call_id=call_id, name=name))
        self._tool_calls = tool_call_count
        return {"messages": tool_messages, "tool_call_count": tool_call_count}

    async def _respond(self, state: VoiceAgentState, config: RunnableConfig) -> dict[str, list[BaseMessage]]:
        token_queue = (config.get("configurable") or {}).get("_token_queue")
        if int(state.get("tool_call_count", 0)) >= self.max_tool_calls or not self.tools:
            active_model = self.model
        elif self.force_full_tools_once:
            # Recovery retry after the provider rejected a call to a tool
            # outside the intent subset: bind the full core set once.
            self.force_full_tools_once = False
            active_model = self.model.bind_tools(self.tools)
        else:
            # Bind only intent-relevant tools: full core schemas cost
            # ~2.2k tokens per call and exhaust Groq's TPM budget.
            recent = " ".join(
                str(getattr(m, "content", "") or "") + " " + str(getattr(m, "name", "") or "")
                for m in state["messages"][-6:]
            )
            names = select_tool_names(recent, {t.name for t in self.tools})
            subset = [t for t in self.tools if t.name in names]
            active_model = self.model.bind_tools(subset) if subset else self.model
        if token_queue is not None and hasattr(active_model, "astream"):
            full = None
            async for chunk in active_model.astream(state["messages"]):
                full = chunk if full is None else full + chunk
                if not getattr(chunk, "tool_call_chunks", None) and not getattr(full, "tool_calls", None):
                    text = self._extract_text(getattr(chunk, "content", ""))
                    if text:
                        await token_queue.put(text)
            if full is not None:
                return {"messages": [full]}
        response = await active_model.ainvoke(state["messages"])
        return {"messages": [response]}

    async def ainvoke(
        self,
        messages: list[BaseMessage],
        *,
        session_id: str = "legacy-session",
        user_id: str = "legacy-user",
        turn_id: str = "legacy-turn",
        generation_id: str = "legacy-generation",
        granted_scopes: frozenset[str] = frozenset(),
        tenant_id: str = "",
    ) -> list[BaseMessage]:
        self._tool_calls = 0
        config = self._thread_config(session_id, turn_id, generation_id)
        result = await self.graph.ainvoke(
            {
                "messages": messages,
                "session_id": session_id,
                "user_id": user_id,
                "turn_id": turn_id,
                "generation_id": generation_id,
                "granted_scopes": granted_scopes,
                "tenant_id": tenant_id or user_id,
                "tool_call_count": 0,
            },
            config={**config, "recursion_limit": max(4, self.max_tool_calls * 2 + 2)},
        )
        return result["messages"]

    @staticmethod
    def _thread_config(session_id: str, turn_id: str, generation_id: str) -> dict:
        return {"configurable": {"thread_id": f"{session_id}:{turn_id}:{generation_id}"}}

    @staticmethod
    def _extract_text(content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(block.get("text", "") for block in content if isinstance(block, dict))
        return str(content or "")

    async def resume_confirmation(
        self,
        confirmation_id: str,
        approved: bool,
        *,
        session_id: str,
        turn_id: str,
        generation_id: str,
    ):
        """Resume the exact LangGraph interrupt associated with one tool approval."""
        self._last_confirmation_result = None
        self.last_resume_text = ""
        self.last_resume_interrupted = False
        config = self._thread_config(session_id, turn_id, generation_id)
        resumed_state = await self.graph.ainvoke(
            Command(resume={"confirmation_id": confirmation_id, "approved": approved}),
            config={**config, "recursion_limit": max(4, self.max_tool_calls * 2 + 2)},
        )
        self.last_resume_interrupted = bool(isinstance(resumed_state, dict) and resumed_state.get("__interrupt__"))
        messages = resumed_state.get("messages", []) if isinstance(resumed_state, dict) else []
        if messages and not self.last_resume_interrupted:
            last = messages[-1]
            if not getattr(last, "tool_calls", None):
                self.last_resume_text = self._extract_text(getattr(last, "content", "")).strip()
        return self._last_confirmation_result

    async def astream(self, messages: list[BaseMessage], **context):
        """Stream model chunks through the graph-owned model boundary."""
        if self.tools:
            if not hasattr(self.bound_model, "astream"):
                result = await self.ainvoke(messages, **context)
                if result:
                    last = result[-1]
                    has_pending_tools = bool(getattr(last, "tool_calls", None))
                    text = self._extract_text(getattr(last, "content", "")).strip()
                    if not (has_pending_tools and not text):
                        yield last
                return
            session_id = context.get("session_id", "legacy-session")
            user_id = context.get("user_id", "legacy-user")
            turn_id = context.get("turn_id", "legacy-turn")
            generation_id = context.get("generation_id", "legacy-generation")
            granted_scopes = context.get("granted_scopes", frozenset())
            tenant_id = context.get("tenant_id", "") or user_id
            token_queue: asyncio.Queue[str | None] = asyncio.Queue()
            config = self._thread_config(session_id, turn_id, generation_id)
            config["configurable"]["_token_queue"] = token_queue
            config["recursion_limit"] = max(4, self.max_tool_calls * 2 + 2)
            run_task = asyncio.create_task(
                self.graph.ainvoke(
                    {
                        "messages": messages,
                        "session_id": session_id,
                        "user_id": user_id,
                        "turn_id": turn_id,
                        "generation_id": generation_id,
                        "granted_scopes": granted_scopes,
                        "tenant_id": tenant_id,
                        "tool_call_count": 0,
                    },
                    config=config,
                )
            )
            run_task.add_done_callback(lambda _t: token_queue.put_nowait(None))
            streamed = False
            try:
                while True:
                    token = await token_queue.get()
                    if token is None:
                        break
                    streamed = True
                    yield token
                final_state = await run_task
                if not streamed and isinstance(final_state, dict) and final_state.get("messages"):
                    last = final_state["messages"][-1]
                    has_pending_tools = bool(getattr(last, "tool_calls", None))
                    text = self._extract_text(getattr(last, "content", "")).strip()
                    if not (has_pending_tools and not text):
                        yield last
            except asyncio.CancelledError:
                if not run_task.done():
                    run_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await run_task
                raise
            return
        async for chunk in self.bound_model.astream(messages):
            yield chunk
