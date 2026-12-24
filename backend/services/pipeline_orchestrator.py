"""Coordinates VAD, STT, LLM, and TTS while emitting protocol events."""

import asyncio
import contextlib
import inspect
import json
import logging
import time
from typing import Dict, List, Optional
from uuid import uuid4

from backend.protocol.messages import (
    AudioEndEvent,
    AudioFlushEvent,
    AudioStartEvent,
    ErrorEvent,
    ResponseTextDeltaEvent,
    StateEvent,
    ToolConfirmationEvent,
    ToolStatusEvent,
    ToolConfirmationResponseEvent,
    TranscriptEvent,
    TelemetryEvent,
    UiCardEvent,
)
from backend.services.llm_service import LLMService, parse_retry_after_seconds
from backend.core.config import settings
from backend.core.quota_manager import quota_manager
from backend.integrations.google_oauth import get_default_google_oauth_service
from backend.integrations.microsoft_oauth import get_default_microsoft_oauth_service
from backend.services.stt_service import STTService
from backend.services.tts_service import TTSService
from backend.services.vad_service import VADService
from backend.memory import get_default_memory
from backend.memory.rag import get_default_retriever
from backend.sessions.session_controller import SessionController
from backend.sessions.session_state import SessionState
from backend.sessions.outbound_queue import OutboundQueue
from backend.observability.metrics import get_metrics
from backend.observability.cost_tracking import get_cost_tracker

logger = logging.getLogger("uvicorn.error")


def bounded_history(history: list[dict], *, max_messages: int = 8, max_chars: int = 800) -> list[dict]:
    """Last few exchanges, char-capped for provider token budgets.

    Keep enough turns that the model can see its own earlier statements
    (a 4-message window made it deny things it had just said), while the
    per-message cap keeps one long tool/email turn from blowing the
    tokens-per-minute budget on every following turn.
    """
    messages = list(history or [])
    if messages and messages[0].get("role") == "system":
        messages = [messages[0], *messages[-(max_messages - 1):]] if len(messages) > max_messages else messages
    elif len(messages) > max_messages:
        messages = messages[-max_messages:]
    return [{**msg, "content": str(msg.get("content", ""))[:max_chars]} for msg in messages]


async def _wait_event_clear(event: asyncio.Event):
    while event.is_set():
        await asyncio.sleep(0.05)


class PipelineOrchestrator:
    """Run the voice pipeline and publish versioned server events."""

    def __init__(self, websocket, session=None):
        self.websocket = websocket
        self.vad = VADService(sampling_rate=16000, threshold=0.5)
        self.llm = LLMService(on_tool_event=self.handle_tool_event)
        self.tts = TTSService()
        self.state = "LISTENING"
        scope = getattr(websocket, "scope", {})
        self.session = session or SessionController(
            str(scope.get("voice_session_id", "local-session")),
            str(scope.get("voice_user_id", "anonymous")),
        )
        if isinstance(scope, dict):
            scope["voice_generation_id"] = self.session.generation_id
        self.outbound = OutboundQueue(websocket)
        self.memory = get_default_memory()
        self.rag = get_default_retriever()
        self.conversation_history: List[Dict[str, str]] = []
        self.current_task: Optional[asyncio.Task] = None
        self.stt = STTService(on_transcript_callback=self.handle_transcript)
        self.accumulated_transcript = ""
        self.turn_id = str(uuid4())
        self.response_id: Optional[str] = None
        self._sequence = 0
        self._filler_task: Optional[asyncio.Task] = None
        self._filler_turn_id: Optional[str] = None
        self._pending_confirmations: Dict[str, tuple[str, str]] = {}
        self._speaking_started_at: float = 0.0
        self._voice_unavailable_warned: set[str] = set()
        self._send_lock = asyncio.Lock()
        self._quota_counted_turn: Optional[str] = None
        self._turn_started_at: float = 0.0
        self._stt_audio_seconds: float = 0.0
        self._session_recorded = False
        self._audio_frames_received = 0
        self._audio_frames_forwarded = 0
        self._audio_max_rms = 0.0
        self._audio_max_vad = 0.0
        self._stt_reconnect_at = 0.0
        self._stt_reconnect_task = None
        self._closed = False
        self._progress_spoken_turn: Optional[str] = None
        self._progress_speaking = asyncio.Event()
        self._response_audio_turn: Optional[str] = None
        self._reminder_task: Optional[asyncio.Task] = None
        self._reminder_speech_task: Optional[asyncio.Task] = None
        self._speak_text_in_progress = 0

    async def _safe_send_json(self, data: dict):
        try:
            await self.outbound.put_json(data)
        except Exception:
            pass

    async def _safe_send_bytes(self, data: bytes):
        try:
            await self.outbound.put_bytes(data)
        except Exception:
            pass

    def _session_id(self) -> str:
        scope = getattr(self.websocket, "scope", {})
        if isinstance(scope, dict):
            return str(scope.get("voice_session_id", self.session.session_id))
        return self.session.session_id

    def _next_sequence(self) -> int:
        scope = getattr(self.websocket, "scope", {})
        if isinstance(scope, dict) and "voice_sequence" in scope:
            sequence = int(scope["voice_sequence"])
            scope["voice_sequence"] = sequence + 1
            return sequence
        sequence = self._sequence
        self._sequence += 1
        return sequence

    async def _send_event(self, event):
        """Send a validated protocol event using the connection sequence.

        Sequence allocation and enqueue happen under one lock so events
        can never be delivered with regressing sequence numbers, even
        when the router also sends control events (pong/error/flush).
        """
        lock = getattr(self, "_send_lock", None)
        if lock is None:
            lock = self._send_lock = asyncio.Lock()
        async with lock:
            payload = event.model_copy(update={
                "sequence": self._next_sequence(),
                "generation_id": self.session.generation_id,
            }).model_dump(exclude_none=True)
            await self._safe_send_json(payload)

    async def send_raw_event(self, payload: dict):
        """Send a router-built control event through the same writer."""
        lock = getattr(self, "_send_lock", None)
        if lock is None:
            lock = self._send_lock = asyncio.Lock()
        async with lock:
            payload = {**payload, "sequence": self._next_sequence()}
            await self._safe_send_json(payload)
            return payload["sequence"]

    async def _set_state(self, state: str):
        self.state = state.upper()
        target = {
            "LISTENING": SessionState.LISTENING,
            "PROCESSING": SessionState.PROCESSING,
            "SPEAKING": SessionState.SPEAKING,
            "INTERRUPTING": SessionState.INTERRUPTING,
            "ERROR": SessionState.ERROR,
        }.get(self.state)
        if target:
            try:
                self.session.transition(target)
            except ValueError as exc:
                # Log the invalid transition but don't force it - this indicates a bug
                # that should be fixed rather than masked. Only allow specific
                # recovery transitions that are known to be safe.
                logger.warning(
                    "Invalid state transition %s -> %s: %s. "
                    "This may indicate a race condition or logic error.",
                    self.session.state, target, exc
                )
                # Only force transition for known recovery paths
                if target == SessionState.LISTENING and self.session.state in (
                    SessionState.ERROR, SessionState.INTERRUPTING
                ):
                    self.session.state = target
                else:
                    # Re-raise for unexpected transitions to surface the bug
                    raise
        try:
            await self.memory.set_session_state(
                self.session.user_id,
                self._session_id(),
                state=self.state.lower(),
                generation_id=self.session.generation_id,
            )
        except Exception as exc:
            logger.warning("Conversation memory state update failed: %s", exc)

    async def _send_state(self, state: str):
        await self._send_event(StateEvent(
            session_id=self._session_id(),
            turn_id=self.turn_id,
            state=state,
        ))

    async def _stream_tool_filler(self):
        async def filler_text():
            yield "Let me check that."

        async for audio_chunk in self.tts.stream_audio_from_text(filler_text()):
            await self._safe_send_bytes(audio_chunk)

    async def _stop_tool_filler(self):
        if self._filler_task and not self._filler_task.done():
            self._filler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._filler_task
        self._filler_task = None

    async def handle_tool_event(self, payload: dict):
        """Publish tool status and start or cancel low-latency filler audio."""
        name = payload.get("tool_name", "unknown")
        status = payload.get("status")
        call_id = payload.get("call_id", name)
        if status == "confirmation_required":
            await self._stop_tool_filler()
            confirmation_id = payload.get("confirmation_id", call_id)
            if not hasattr(self, "_pending_confirmations"):
                self._pending_confirmations = {}
            self._pending_confirmations[confirmation_id] = (self.turn_id, self.session.generation_id)
            await self._send_event(ToolConfirmationEvent(
                session_id=self._session_id(),
                turn_id=self.turn_id,
                confirmation_id=confirmation_id,
                tool_name=name,
                prompt=payload.get("prompt", "Confirmation required."),
                action=payload.get("action", ""),
                details=payload.get("details") or [],
                spoken_prompt=payload.get("spoken_prompt", ""),
            ))
            # Speak exactly what will happen, not just show it: the user may
            # be hands-free. Cancelled if they approve/reject first; manual
            # Stop Speaking still interrupts via the normal cancel path.
            spoken = (payload.get("spoken_prompt") or "").strip()
            if spoken:
                task = asyncio.create_task(self._speak_text(spoken, turn_id=self.turn_id, emit_text=False))
                if not hasattr(self, "_confirmation_prompt_tasks"):
                    self._confirmation_prompt_tasks = {}
                self._confirmation_prompt_tasks[confirmation_id] = task
            return
        if status == "completed":
            get_metrics().record_tool_success(name)
        elif status == "failed":
            get_metrics().record_tool_failure(name)
        await self._send_event(ToolStatusEvent(
            session_id=self._session_id(),
            turn_id=self.turn_id,
            tool_name=name,
            status=status if status in {"requested", "running", "completed", "failed"} else "failed",
            detail=payload.get("detail"),
        ))
        if status == "requested":
            if getattr(self, "_filler_turn_id", None) != self.turn_id:
                self._filler_turn_id = self.turn_id
                await self._stop_tool_filler()
                self._filler_task = asyncio.create_task(self._stream_tool_filler())
        elif status in {"completed", "failed"}:
            await self._stop_tool_filler()
            if status == "completed" and name == "web_search":
                try:
                    raw_output = payload.get("output")
                    if raw_output and isinstance(raw_output, str):
                        data = json.loads(raw_output)
                        items = data.get("items", [])
                        if items:
                            citations = [
                                {
                                    "citation_id": idx + 1,
                                    "title": item.get("title", ""),
                                    "url": item.get("url", ""),
                                    "snippet": item.get("snippet", ""),
                                    "source": item.get("source", ""),
                                }
                                for idx, item in enumerate(items)
                            ]
                            await self._send_event(UiCardEvent(
                                session_id=self._session_id(),
                                turn_id=self.turn_id,
                                card_type="citations",
                                payload={"citations": citations},
                            ))
                except Exception as exc:
                    logger.debug("Could not parse web_search citations for UI: %s", exc)

    async def handle_tool_confirmation(self, confirmation_id: str, approved: bool):
        """Execute or reject a user-bound pending tool confirmation and speak the result."""
        prompt_task = getattr(self, "_confirmation_prompt_tasks", {}).pop(confirmation_id, None)
        if prompt_task is not None and not prompt_task.done():
            prompt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await prompt_task
        self._confirmation_in_progress = getattr(self, "_confirmation_in_progress", 0) + 1
        try:
            await self._handle_tool_confirmation_inner(confirmation_id, approved)
        finally:
            self._confirmation_in_progress = max(0, getattr(self, "_confirmation_in_progress", 1) - 1)

    async def _handle_tool_confirmation_inner(self, confirmation_id: str, approved: bool):
        pending_map = getattr(self, "_pending_confirmations", None)
        if isinstance(pending_map, dict):
            turn_id, generation_id = pending_map.pop(confirmation_id, (self.turn_id, self.session.generation_id))
        else:
            turn_id, generation_id = self.turn_id, self.session.generation_id

        result = None
        summary = ""
        for attempt in range(2):
            try:
                if hasattr(self.llm, "resolve_tool_confirmation_with_summary"):
                    result, summary = await self.llm.resolve_tool_confirmation_with_summary(
                        confirmation_id,
                        approved,
                        session_id=self._session_id(),
                        user_id=self.session.user_id,
                        turn_id=turn_id,
                        generation_id=generation_id,
                    )
                else:
                    result = await self.llm.resolve_tool_confirmation(
                        confirmation_id,
                        approved,
                        session_id=self._session_id(),
                        user_id=self.session.user_id,
                        turn_id=turn_id,
                        generation_id=generation_id,
                    )
                    summary = ""
                break
            except Exception as exc:
                if attempt == 0 and ("429" in str(exc) or "rate_limit" in str(exc).lower()):
                    wait = parse_retry_after_seconds(str(exc), default=1.5)
                    logger.warning("Post-confirmation summary hit rate limit; retrying once after %.1fs.", wait)
                    await asyncio.sleep(wait)
                    continue
                logger.error("Confirmation resolution failed: %s", exc)
                fallback = (
                    "The action ran, though the assistant hit a temporary rate limit while summarizing."
                    if approved
                    else "The action was cancelled."
                )
                await self._speak_text(fallback, turn_id=turn_id)
                return
        if result is None:
            if getattr(self.llm, "tools_enabled", False):
                # Tools work; this confirmation was already resolved/expired
                # (e.g. double approve). Do not show a false disabled banner.
                logger.info("Confirmation %s already resolved or expired; ignoring.", confirmation_id)
                return
            await self._send_event(ErrorEvent(session_id=self._session_id(), turn_id=turn_id, code="TOOLS_DISABLED", message="Tool execution is disabled."))
            return
        status = "completed" if result.status == "success" else "failed"
        await self._send_event(ToolStatusEvent(session_id=self._session_id(), turn_id=turn_id, tool_name=result.tool_name, status=status, detail=result.error_message))
        if getattr(getattr(self.llm, "graph", None), "last_resume_interrupted", False):
            return
        default_msg = "The requested action is complete." if result.status == "success" else (result.error_message or "The requested action was not completed.")
        message = summary or default_msg
        await self._speak_text(message, turn_id=turn_id)

    async def _speak_text(self, message: str, *, turn_id: Optional[str] = None, emit_text: bool = True):
        """Deliver an assistant message as text, plus audio when TTS works.

        The speaking state and audio_start/audio_end are only emitted
        once real audio bytes arrive; a text-only reply must not fake
        speaking with zero audio.
        """
        if not message.strip():
            return
        self._speak_text_in_progress = getattr(self, "_speak_text_in_progress", 0) + 1
        try:
            await self._speak_text_inner(message, turn_id=turn_id, emit_text=emit_text)
        finally:
            self._speak_text_in_progress = max(0, self._speak_text_in_progress - 1)

    async def _speak_text_inner(self, message: str, *, turn_id: Optional[str] = None, emit_text: bool = True):
        active_turn_id = turn_id or self.turn_id
        self.response_id = str(uuid4())
        audio_started = False
        audio_bytes = 0
        try:
            if self.state == "LISTENING":
                await self._set_state("PROCESSING")
                await self._send_state("processing")

            async def _text_iter():
                yield message

            async for audio_chunk in self.tts.stream_audio_from_text(_text_iter()):
                if not audio_chunk:
                    continue
                if not audio_started:
                    audio_started = True
                    self._response_audio_turn = turn_id
                    self._speaking_started_at = time.monotonic()
                    await self._set_state("SPEAKING")
                    await self._send_state("speaking")
                    await self._send_event(AudioStartEvent(
                        session_id=self._session_id(),
                        turn_id=active_turn_id,
                        response_id=self.response_id,
                    ))
                if self.state != "SPEAKING":
                    break
                audio_bytes += len(audio_chunk)
                await self._safe_send_bytes(audio_chunk)

            if audio_started and self.state == "SPEAKING":
                await self._send_event(AudioEndEvent(
                    session_id=self._session_id(),
                    turn_id=active_turn_id,
                    response_id=self.response_id,
                ))
                get_cost_tracker().record_tts_usage(
                    self._session_id(), getattr(settings, "TTS_PROVIDER", "elevenlabs"), len(message)
                )
            self.conversation_history.append({"role": "assistant", "content": message})
            try:
                await self.memory.append_turn(
                    self.session.user_id,
                    self._session_id(),
                    role="assistant",
                    content=message,
                    turn_id=active_turn_id,
                    metadata={"response_id": self.response_id, "generation_id": self.session.generation_id},
                )
            except Exception as exc:
                logger.warning("Assistant confirmation turn could not be persisted: %s", exc)
            if emit_text:
                await self._send_event(ResponseTextDeltaEvent(
                    session_id=self._session_id(),
                    turn_id=active_turn_id,
                    response_id=self.response_id,
                    text=message,
                    is_final=True,
                ))
            await self._set_state("LISTENING")
            await self._send_state("listening")
        except asyncio.CancelledError:
            logger.info("Confirmation TTS task cancelled cleanly.")
            # Manual stop / prompt cancel must not leave a stuck SPEAKING
            # state that the audio-loop recovery then has to force-reset.
            if not getattr(self, "_closed", False) and self.state in ("SPEAKING", "PROCESSING"):
                try:
                    await self._set_state("LISTENING")
                    await self._send_state("listening")
                except Exception:
                    pass
            raise
        except Exception as exc:
            logger.error("Error speaking confirmation response: %s", exc)
            await self._send_event(ErrorEvent(
                session_id=self._session_id(),
                turn_id=active_turn_id,
                response_id=self.response_id,
                code=getattr(exc, "code", "TTS_FAILURE"),
                message="Audio synthesis failed, showing text response.",
                retryable=True,
            ))
            if emit_text:
                await self._send_event(ResponseTextDeltaEvent(
                    session_id=self._session_id(),
                    turn_id=active_turn_id,
                    response_id=self.response_id,
                    text=message,
                    is_final=True,
                ))
            await self._set_state("LISTENING")
            await self._send_state("listening")

    def _quota_identity(self) -> str:
        """Quota bucket: authenticated user, else this session only.

        Anonymous users must not share one daily bucket that a single
        visitor can exhaust for everyone.
        """
        user_id = self.session.user_id
        if user_id and not user_id.startswith("anonymous"):
            return user_id
        return f"anonymous:{self._session_id()}"

    async def _refund_quota_if_counted(self, turn_id: str) -> None:
        if getattr(self, "_quota_counted_turn", None) == turn_id:
            self._quota_counted_turn = None
            try:
                await quota_manager.refund_turn(self._quota_identity())
            except Exception as exc:
                logger.warning("Quota refund failed: %s", exc)

    async def _warn_voice_unavailable(self):
        """Tell the user once per problem when voice cannot work.

        Without this, missing provider keys, a failed VAD load, or a
        failed STT connection look like the assistant is listening but
        ignoring the user.
        """
        warned = getattr(self, "_voice_unavailable_warned", None)
        if not isinstance(warned, set):
            warned = set()
            self._voice_unavailable_warned = warned
        problems = []
        if not getattr(self.vad, "available", True):
            problems.append(("VAD_UNAVAILABLE", "Voice detection is unavailable on the server, so spoken input may not be recognised. Text input still works."))
        stt = getattr(self, "stt", None)
        if stt is not None and not getattr(stt, "is_configured", True):
            problems.append(("STT_NOT_CONFIGURED", "Speech recognition is not configured (missing Deepgram API key), so the assistant cannot hear you. Text input still works."))
        elif stt is not None and getattr(stt, "is_configured", False) and not getattr(stt, "is_connected", True):
            problems.append(("STT_CONNECTION_FAILED", "Speech recognition could not connect (check the Deepgram API key and network), so the assistant cannot hear you right now. Text input still works."))
        if not getattr(self.tts, "is_configured", True):
            problems.append(("TTS_NOT_CONFIGURED", "Speech output is not configured (missing ElevenLabs/Deepgram API key), so replies will be text only."))
        llm = getattr(self, "llm", None)
        if llm is not None and not getattr(llm, "is_configured", True):
            problems.append(("LLM_NOT_CONFIGURED", "The language model is not configured (missing provider API key), so replies are unavailable until it is set up."))
        for code, message in problems:
            if code in warned:
                continue
            warned.add(code)
            await self._send_event(ErrorEvent(
                session_id=self._session_id(),
                turn_id=self.turn_id,
                code=code,
                message=message,
                retryable=False,
            ))

    async def handle_text_input(self, text: str):
        """Process a client text turn through the same pipeline as finalized STT speech."""
        cleaned = (text or "").strip()
        if not cleaned:
            return
        if self.state in ("SPEAKING", "PROCESSING"):
            await self.interrupt(preserve_vad=True)
        await self._set_state("LISTENING")
        await self.handle_transcript(cleaned, is_final=True)

    async def start(self):
        await self.outbound.start()
        try:
            self.session.transition(SessionState.CONNECTING)
        except ValueError:
            pass
        await self.stt.connect()
        self.vad.reset()
        try:
            snapshot = await self.memory.load(self.session.user_id, self._session_id())
            self.conversation_history = [
                {"role": str(item.get("role", "user")), "content": str(item.get("content", ""))}
                for item in snapshot.messages
                if item.get("role") in {"user", "assistant", "system"} and str(item.get("content", "")).strip()
            ]
            if snapshot.summary:
                self.conversation_history.insert(0, {
                    "role": "system",
                    "content": "Conversation summary for continuity: " + snapshot.summary,
                })
            logger.info("Recovered %d conversation messages for session %s", len(self.conversation_history), self._session_id())
        except Exception as exc:
            logger.warning("Conversation memory recovery failed: %s", exc)
        await self._set_state("LISTENING")
        await self._send_state("listening")
        if getattr(settings, "REMINDERS_ENABLED", True):
            self._reminder_task = asyncio.create_task(self._reminder_loop())
        await self._warn_voice_unavailable()
        if not self._session_recorded:
            self._session_recorded = True
            get_metrics().record_session_start(reconnect=bool(self.conversation_history))
        logger.info("Pipeline Orchestrator started.")

    async def _reminder_loop(self):
        """Poll durable reminders; fire due ones spoken+shown in-app.

        First pass right after connect surfaces overdue reminders (app was
        closed at due time) honestly as overdue. Manual Stop Speaking
        (interrupt) cancels reminder speech like any other speech.
        """
        poll = max(1.0, float(getattr(settings, "REMINDER_POLL_SECONDS", 5.0) or 5.0))
        while not self._closed:
            try:
                await self._fire_due_reminders()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Reminder check failed: %s", exc)
            await asyncio.sleep(poll)

    async def _fire_due_reminders(self):
        if self.state != "LISTENING" or self.accumulated_transcript.strip():
            return  # wait for a quiet moment; do not claim yet
        from backend.memory.reminders import get_reminder_store
        due = get_reminder_store().claim_due(
            self.session.user_id, getattr(self.session, "tenant_id", "") or self.session.user_id)
        for reminder in due:
            overdue = reminder.get("overdue_seconds", 0) > 120
            prefix = "Overdue reminder" if overdue else "Reminder"
            message = f"{prefix}: {reminder['text']} (was due {reminder['due']})."
            self._reminder_speech_task = asyncio.create_task(
                self._speak_text(message, turn_id=str(uuid4())))
            await self._reminder_speech_task

    async def handle_audio_chunk(self, audio_chunk: bytes):
        get_metrics().record_frames(received=1)
        # 16 kHz 16-bit mono: 32000 bytes per second of audio.
        self._stt_audio_seconds += len(audio_chunk) / 32000.0
        self._audio_frames_received = getattr(self, "_audio_frames_received", 0) + 1
        try:
            samples = memoryview(audio_chunk).cast("h")
            if len(samples):
                rms = (sum(int(v) * int(v) for v in samples) / len(samples)) ** 0.5 / 32768.0
                self._audio_max_rms = max(getattr(self, "_audio_max_rms", 0.0), rms)
        except Exception:
            pass
        # A Deepgram connection that died mid-session must not silently
        # swallow speech forever: reconnect (throttled) while listening.
        if (
            not getattr(self, "_closed", False)
            and self.state == "LISTENING"
            and getattr(self.stt, "is_configured", False)
            and not self.stt.is_connected
            and time.monotonic() - getattr(self, "_stt_reconnect_at", 0.0) > 5.0
            and (getattr(self, "_stt_reconnect_task", None) is None or self._stt_reconnect_task.done())
        ):
            self._stt_reconnect_at = time.monotonic()
            logger.warning("Deepgram STT disconnected while listening; reconnecting.")
            self._stt_reconnect_task = asyncio.create_task(self.stt.connect())
        await self._warn_voice_unavailable()
        # Recover from a stuck non-listening state with no live response
        # task; otherwise audio would never reach STT again and the
        # assistant would silently ignore the user forever.
        if self.state in ("PROCESSING", "SPEAKING", "INTERRUPTING", "ERROR"):
            task = getattr(self, "current_task", None)
            # Confirmation resolution runs outside current_task; recovering
            # state mid-confirmation caused LISTENING->SPEAKING failures.
            if getattr(self, "_confirmation_in_progress", 0) or getattr(self, "_speak_text_in_progress", 0):
                pass  # reminder/confirmation speech runs outside current_task
            elif task is None or task.done():
                logger.warning("Recovering stuck state %s to LISTENING", self.state)
                try:
                    await self._set_state("LISTENING")
                    await self._send_state("listening")
                except Exception as exc:
                    logger.warning("State recovery failed: %s", exc)
                    self.state = "LISTENING"
        try:
            speech_prob = self.vad.process_chunk(audio_chunk)
            self.vad.turn_detector.process(speech_prob)
            is_speech = self.vad.turn_detector.speaking
        except Exception as exc:
            # VAD is advisory (barge-in is manual by design); a VAD
            # failure must never starve Deepgram of audio.
            if not getattr(self, "_vad_error_logged", False):
                self._vad_error_logged = True
                logger.error("VAD processing error (audio still forwarded to STT): %s", exc)
            speech_prob = 0.0
            is_speech = False

        if (
            getattr(settings, "BARGE_IN_ENABLED", False)
            and self.state == "SPEAKING"
            and is_speech
            and speech_prob >= 0.72
            and (time.monotonic() - getattr(self, "_speaking_started_at", 0.0)) > 0.6
        ):
            logger.info("Barge-in detected; interrupting agent speech.")
            await self.interrupt(preserve_vad=True)

        self._audio_max_vad = max(getattr(self, "_audio_max_vad", 0.0), float(speech_prob or 0.0))
        if self.state in ("LISTENING", "USER_SPEAKING") and self.stt.is_connected:
            if not getattr(self, "_audio_forwarded_logged", False):
                self._audio_forwarded_logged = True
                logger.info("Forwarding microphone audio to Deepgram STT.")
            self._audio_frames_forwarded = getattr(self, "_audio_frames_forwarded", 0) + 1
            await self.stt.send_audio(audio_chunk)
        if self._audio_frames_received % 250 == 0:
            # Every ~5 s of mic audio: distinguishes silence/wrong device
            # (rms~0) from Deepgram not transcribing real speech.
            logger.info(
                "Audio stats: received=%d forwarded=%d max_rms=%.4f max_vad=%.3f state=%s stt_connected=%s",
                self._audio_frames_received,
                getattr(self, "_audio_frames_forwarded", 0),
                getattr(self, "_audio_max_rms", 0.0),
                getattr(self, "_audio_max_vad", 0.0),
                self.state,
                self.stt.is_connected,
            )
            self._audio_max_rms = 0.0
            self._audio_max_vad = 0.0

    async def handle_transcript(self, text: str, is_final: bool):
        if is_final and text.strip():
            logger.info("Final transcript received: %r", text.strip()[:120])
        self.accumulated_transcript = text
        await self._send_event(TranscriptEvent(
            session_id=self._session_id(),
            turn_id=self.turn_id,
            text=text,
            is_final=is_final,
        ))

        if is_final and text.strip():
            if self.state in ("PROCESSING", "INTERRUPTING", "ERROR"):
                await self.interrupt(preserve_vad=True)
                self.accumulated_transcript = text
            if self.state == "SPEAKING":
                logger.info("Final transcript ignored while agent is speaking (manual Stop Speaking required): %r", text.strip()[:120])
            if self.state == "LISTENING":
                self.turn_id = self.session.begin_turn()
                self._turn_started_at = time.monotonic()
                llm_configured = getattr(getattr(self, "llm", None), "is_configured", True)
                if llm_configured:
                    allowed, quota_warning = await quota_manager.check_turn(self._quota_identity())
                    if allowed:
                        self._quota_counted_turn = self.turn_id
                else:
                    # Canned "not configured" replies must not burn quota.
                    allowed, quota_warning = True, ""
                if not allowed:
                    await self._send_event(ErrorEvent(
                        session_id=self._session_id(),
                        turn_id=self.turn_id,
                        code="QUOTA_EXCEEDED",
                        message=quota_warning,
                        retryable=False,
                    ))
                    await self._set_state("LISTENING")
                    await self._send_state("listening")
                    return
                await self._set_state("PROCESSING")
                await self._send_state("processing")
                self.conversation_history.append({"role": "user", "content": text})
                try:
                    await self.memory.append_turn(
                        self.session.user_id,
                        self._session_id(),
                        role="user",
                        content=text,
                        turn_id=self.turn_id,
                        metadata={"generation_id": self.session.generation_id},
                    )
                except Exception as exc:
                    logger.warning("User turn could not be persisted to conversation memory: %s", exc)
                self.current_task = asyncio.create_task(self.generate_and_stream_response())

    async def _speak_progress(self, turn_id: str):
        """Speak one progress line; never overlap the final reply audio."""
        if getattr(self, "_progress_spoken_turn", None) == turn_id:
            return
        if self.state != "PROCESSING" or self.turn_id != turn_id:
            return
        if getattr(self, "_response_audio_turn", None) == turn_id:
            return
        self._progress_spoken_turn = turn_id
        speaking = getattr(self, "_progress_speaking", None)
        if speaking is None:
            speaking = self._progress_speaking = asyncio.Event()
        speaking.set()
        progress_id = str(uuid4())
        audio_started = False
        try:
            async def _text_iter():
                yield "Still working on that."

            async for chunk in self.tts.stream_audio_from_text(_text_iter()):
                if not chunk:
                    continue
                # Manual Stop Speaking / new turn cancels via task cancel;
                # also stop if state moved on.
                if self.turn_id != turn_id or self.state not in ("PROCESSING", "SPEAKING"):
                    break
                if not audio_started:
                    audio_started = True
                    await self._send_event(AudioStartEvent(
                        session_id=self._session_id(), turn_id=turn_id,
                        response_id=progress_id,
                    ))
                await self._safe_send_bytes(chunk)
            if audio_started:
                await self._send_event(AudioEndEvent(
                    session_id=self._session_id(), turn_id=turn_id,
                    response_id=progress_id,
                ))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Progress speech failed (panel update already sent): %s", exc)
        finally:
            speaking.clear()

    async def _progress_updates(self, turn_id: str, *, first_delay: float = 8.0, interval: float = 12.0):
        """Panel progress every interval; speak the first one aloud."""
        try:
            await asyncio.sleep(first_delay)
            while True:
                await self._send_event(ToolStatusEvent(
                    session_id=self._session_id(), turn_id=turn_id,
                    tool_name="assistant", status="running",
                    detail="Still working on that…",
                ))
                # Speak only the first progress update; later ones stay
                # in the panel so speech is not nagging/overlapping.
                await self._speak_progress(turn_id)
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass

    async def generate_and_stream_response(self):
        turn_id = self.turn_id
        full_assistant_response = ""
        audio_started = False
        progress_task = asyncio.create_task(self._progress_updates(turn_id))
        try:
            generation_id = self.session.generation_id
            self.response_id = str(uuid4())

            retrieved_context = []
            try:
                retrieval_started = time.perf_counter()
                query = self.accumulated_transcript or self.conversation_history[-1].get("content", "")
                rag_result = await self.rag.retrieve(
                    query,
                    user_id=self.session.user_id,
                    tenant_id=self.session.tenant_id,
                    conversation=self.conversation_history[-4:],
                    top_k=int(getattr(settings, "RAG_TOP_K", 3) or 3),
                )
                retrieved_context = list(rag_result.get("context", []))
                await self._send_event(TelemetryEvent(
                    session_id=self._session_id(),
                    turn_id=turn_id,
                    measurements={
                        "rag_retrieval_ms": round((time.perf_counter() - retrieval_started) * 1000, 2),
                        "rag_result_count": len(rag_result.get("results", [])),
                    },
                ))
                if rag_result.get("citations"):
                    await self._send_event(UiCardEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        card_type="citations",
                        payload={
                            "citations": rag_result["citations"],
                            "rewritten_query": rag_result.get("rewritten_query", query),
                        },
                    ))
            except Exception as exc:
                logger.warning("RAG retrieval failed; continuing without documents: %s", exc)

            history_for_llm = bounded_history(self.conversation_history)

            llm_stream = self.llm.stream_response(
                history_for_llm,
                session_id=self._session_id(),
                user_id=self.session.user_id,
                turn_id=turn_id,
                generation_id=generation_id,
                granted_scopes=(
                    self.session.granted_scopes
                    | get_default_google_oauth_service().scopes_for_user(self.session.user_id)
                    | get_default_microsoft_oauth_service().scopes_for_user(self.session.user_id)
                ),
                retrieved_context=retrieved_context,
                tenant_id=self.session.tenant_id,
            )

            async def token_collector():
                nonlocal full_assistant_response
                async for token in llm_stream:
                    speaking = getattr(self, "_progress_speaking", None)
                    if speaking is not None and speaking.is_set() and not full_assistant_response:
                        # Let the spoken progress line finish first so
                        # progress and final reply audio never overlap.
                        try:
                            await asyncio.wait_for(
                                _wait_event_clear(speaking), timeout=10.0
                            )
                        except asyncio.TimeoutError:
                            pass
                    if await self.memory.is_cancelled(self.session.user_id, self._session_id(), generation_id):
                        raise asyncio.CancelledError
                    full_assistant_response += token
                    await self._send_event(ResponseTextDeltaEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        response_id=self.response_id,
                        text=token,
                        is_final=False,
                    ))
                    yield token

            # Speaking state / audio_start only once real audio arrives;
            # a text-only turn stays in PROCESSING and ends as text.
            audio_bytes = 0
            async for audio_chunk in self.tts.stream_audio_from_text(token_collector()):
                if not audio_chunk or not full_assistant_response.strip():
                    # No response text yet (e.g. tool confirmation pending
                    # or filler): never present as speaking.
                    continue
                if not audio_started:
                    audio_started = True
                    self._speaking_started_at = time.monotonic()
                    await self._set_state("SPEAKING")
                    await self._send_state("speaking")
                    await self._send_event(AudioStartEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        response_id=self.response_id,
                    ))
                if self.state != "SPEAKING":
                    break
                audio_bytes += len(audio_chunk)
                await self._safe_send_bytes(audio_chunk)

            if self.state in ("SPEAKING", "PROCESSING"):
                if audio_started:
                    await self._send_event(AudioEndEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        response_id=self.response_id,
                    ))
                if not full_assistant_response.strip() and getattr(self, "_pending_confirmations", None):
                    # Tool confirmation is pending; the spoken summary
                    # arrives via handle_tool_confirmation. Not an error.
                    pass
                elif not full_assistant_response.strip():
                    # Empty provider response is a failure, not a turn.
                    await self._refund_quota_if_counted(turn_id)
                    get_metrics().turns_error.increment()
                    await self._send_event(ErrorEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        response_id=self.response_id,
                        code="PROVIDER_FAILURE",
                        message="The assistant produced no response. Please try again.",
                        retryable=True,
                    ))
                else:
                    self.conversation_history.append({"role": "assistant", "content": full_assistant_response})
                    try:
                        await self.memory.append_turn(
                            self.session.user_id,
                            self._session_id(),
                            role="assistant",
                            content=full_assistant_response,
                            turn_id=turn_id,
                            metadata={"response_id": self.response_id, "generation_id": self.session.generation_id},
                        )
                    except Exception as exc:
                        logger.warning("Assistant turn could not be persisted to conversation memory: %s", exc)
                    # Final delta is an empty terminator: the full text
                    # was already streamed token-by-token, and repeating
                    # it here makes naive clients render the reply twice.
                    await self._send_event(ResponseTextDeltaEvent(
                        session_id=self._session_id(),
                        turn_id=turn_id,
                        response_id=self.response_id,
                        text="",
                        is_final=True,
                    ))
                    # Real recording so metrics/costs are not permanent zeros.
                    metrics = get_metrics()
                    metrics.turns_completed.increment()
                    if self._turn_started_at:
                        metrics.hist_total_turn.record((time.monotonic() - self._turn_started_at) * 1000)
                    if getattr(getattr(self, "llm", None), "is_configured", True):
                        metrics.record_provider_success(settings.LLM_PROVIDER)
                        prompt_chars = sum(len(str(m.get("content", ""))) for m in history_for_llm)
                        get_cost_tracker().record_llm_usage(
                            self._session_id(), settings.LLM_PROVIDER, settings.active_llm_model,
                            max(1, prompt_chars // 4), max(1, len(full_assistant_response) // 4),
                        )
                    if audio_bytes:
                        get_cost_tracker().record_tts_usage(
                            self._session_id(), getattr(settings, "TTS_PROVIDER", "elevenlabs"),
                            len(full_assistant_response),
                        )
                await self._set_state("LISTENING")
                await self._send_state("listening")
                self.accumulated_transcript = ""

        except asyncio.CancelledError:
            logger.info("Response generation task cancelled cleanly.")
            await self._refund_quota_if_counted(turn_id)
        except Exception as exc:
            logger.error("Error in response generation pipeline: %s", exc)
            await self._refund_quota_if_counted(turn_id)
            get_metrics().turns_error.increment()
            code = getattr(exc, "code", "PIPELINE_FAILURE")
            if "TIMEOUT" in str(code):
                get_metrics().record_provider_timeout(settings.LLM_PROVIDER)
            else:
                get_metrics().record_provider_failure(settings.LLM_PROVIDER)
            await self._send_event(ErrorEvent(
                session_id=self._session_id(),
                turn_id=turn_id,
                response_id=self.response_id,
                code=code,
                message=str(exc) if getattr(exc, "code", None) else "Pipeline processing failed. Please try again.",
                retryable=True,
            ))
            if full_assistant_response.strip():
                await self._send_event(ResponseTextDeltaEvent(
                    session_id=self._session_id(),
                    turn_id=turn_id,
                    response_id=self.response_id,
                    text="",
                    is_final=True,
                ))
            else:
                # Never die silently after a long wait: speak the error.
                message = str(exc) if getattr(exc, "code", None) else "Sorry, something went wrong. Please try again."
                try:
                    if self.state != "LISTENING":
                        await self._set_state("LISTENING")
                    await self._speak_text(message, turn_id=turn_id)
                except Exception:
                    await self._send_event(ResponseTextDeltaEvent(
                        session_id=self._session_id(), turn_id=turn_id,
                        response_id=self.response_id, text=message, is_final=True,
                    ))
            if self.state != "LISTENING":
                await self._set_state("LISTENING")
                await self._send_state("listening")
            self.accumulated_transcript = ""
        finally:
            progress_task.cancel()
            if (
                getattr(self, "current_task", None) is asyncio.current_task()
                and self.state not in ("LISTENING", "INTERRUPTING")
            ):
                await self._set_state("LISTENING")
                await self._send_state("listening")

    async def interrupt(self, preserve_vad: bool = False, reason: str = "barge_in"):
        await self._set_state("INTERRUPTING")
        cancelled_generation = self.session.generation_id
        self.session.interrupt()
        try:
            await self.memory.cancel_generation(self.session.user_id, self._session_id(), cancelled_generation)
        except Exception as exc:
            logger.warning("Cancellation signal could not be persisted: %s", exc)
        scope = getattr(self.websocket, "scope", {})
        if isinstance(scope, dict):
            scope["voice_generation_id"] = self.session.generation_id
        if self.current_task and not self.current_task.done():
            self.current_task.cancel()
            get_metrics().turns_cancelled.increment()
        reminder_speech = getattr(self, "_reminder_speech_task", None)
        if reminder_speech and not reminder_speech.done():
            reminder_speech.cancel()
        self.tts.cancel()
        await self._set_state("LISTENING")
        self.accumulated_transcript = ""
        if not preserve_vad:
            self.vad.reset()
            self.stt.reset_turn()
        else:
            self.vad.turn_detector.reset()
        await self._stop_tool_filler()
        await self._send_event(AudioFlushEvent(
            session_id=self._session_id(),
            turn_id=self.turn_id,
            response_id=self.response_id,
            reason=reason,
        ))
        await self._send_state("listening")

    async def close(self):
        self._closed = True
        reminder_task = getattr(self, "_reminder_task", None)
        if reminder_task and not reminder_task.done():
            reminder_task.cancel()
        if self.current_task and not self.current_task.done():
            self.current_task.cancel()
        await self._stop_tool_filler()
        await self.stt.close()
        self.tts.cancel()
        close_tts = getattr(self.tts, "close", None)
        if callable(close_tts):
            res = close_tts()
            if inspect.isawaitable(res):
                await res
        self.session.close()
        try:
            await self.memory.set_session_state(self.session.user_id, self._session_id(), state="closed", generation_id=self.session.generation_id)
        except Exception as exc:
            logger.warning("Conversation memory close state update failed: %s", exc)
        if getattr(self, "_stt_audio_seconds", 0) > 0:
            get_cost_tracker().record_stt_usage(self._session_id(), "deepgram", self._stt_audio_seconds)
            self._stt_audio_seconds = 0.0
        if getattr(self, "_session_recorded", False):
            self._session_recorded = False
            get_metrics().record_session_end()
        await self.outbound.close()
        logger.info("Pipeline Orchestrator closed.")
