"""Tool-free LangGraph runner with token streaming and cancellation support."""
import asyncio
import contextlib
from collections.abc import AsyncGenerator
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from .nodes import finalize_turn, load_context, model_result_update, to_langchain_messages
from .state import AgentState, make_initial_state


class VoiceAgentGraph:
    """Initial conversational graph; tools are deliberately not bound in Step 8."""

    def __init__(self, model):
        self.model = model
        self._last_state: AgentState | None = None
        builder = StateGraph(AgentState)
        builder.add_node("load_context", load_context)
        builder.add_node("call_model", self._call_model)
        builder.add_node("stream_response", self._stream_marker)
        builder.add_node("finalize_turn", finalize_turn)
        builder.add_edge(START, "load_context")
        builder.add_edge("load_context", "call_model")
        builder.add_edge("call_model", "stream_response")
        builder.add_edge("stream_response", "finalize_turn")
        builder.add_edge("finalize_turn", END)
        self.graph = builder.compile()

    async def _call_model(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        token_queue = (config.get("configurable") or {}).get("_token_queue")
        if self.model is None:
            text = "I'm sorry, my language model is not configured yet."
            if token_queue is not None:
                await token_queue.put(text)
            return model_result_update(text)
        chunks = []
        async for chunk in self.model.astream(to_langchain_messages(state)):
            chunks.append(chunk)
            text = self._chunk_text(chunk)
            if text and token_queue is not None:
                await token_queue.put(text)
        response_text = "".join(self._chunk_text(chunk) for chunk in chunks)
        return {"model_response": chunks[-1] if chunks else None, "response_text": response_text}

    async def _stream_marker(self, state: AgentState) -> dict[str, Any]:
        return {"response_text": state.get("response_text", "")}

    @staticmethod
    def _chunk_text(chunk: Any) -> str:
        content = getattr(chunk, "content", chunk)
        if isinstance(content, list):
            return "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in content)
        return str(content or "")

    async def astream(
        self,
        messages: list[dict[str, str]],
        *,
        session_id: str = "local-session",
        user_id: str = "anonymous",
        turn_id: str = "local-turn",
        generation_id: str = "local-generation",
        retrieved_context: list[dict[str, Any]] | None = None,
        long_term_memories: list[str] | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncGenerator[str, None]:
        """Run graph stages while preserving provider token timing."""
        state = make_initial_state(
            messages,
            session_id=session_id,
            user_id=user_id,
            turn_id=turn_id,
            generation_id=generation_id,
            retrieved_context=retrieved_context,
            long_term_memories=long_term_memories,
        )
        token_queue: asyncio.Queue[str | None] = asyncio.Queue()
        response_text = ""
        streamed = False
        run_task: asyncio.Task[AgentState] = asyncio.create_task(
            self.graph.ainvoke(state, config={"configurable": {"_token_queue": token_queue}})
        )

        def _signal_done(_task):
            token_queue.put_nowait(None)

        run_task.add_done_callback(_signal_done)
        try:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError
                token = await token_queue.get()
                if token is None:
                    break
                if token:
                    streamed = True
                    response_text += token
                    yield token
            final_state = await run_task
            if not streamed and final_state.get("response_text"):
                yield final_state["response_text"]
            self._last_state = final_state
        except asyncio.CancelledError:
            if not run_task.done():
                run_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await run_task
            state["errors"] = [{"code": "CANCELLED", "message": "Graph generation cancelled"}]
            self._last_state = state
            raise

    async def ainvoke(self, state: AgentState) -> AgentState:
        """Execute the compiled graph for non-streaming callers and tests."""
        result = await self.graph.ainvoke(state)
        self._last_state = result
        return result

    @property
    def last_state(self) -> AgentState | None:
        return self._last_state
