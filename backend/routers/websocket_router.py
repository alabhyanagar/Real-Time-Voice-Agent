import logging
import asyncio
import json
import re
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from backend.core.config import settings
from backend.core.rate_limit import ConnectionRateLimiter
from backend.core.security import authenticate_websocket
from backend.protocol.audio_frames import validate_audio_frame
from backend.protocol import parse_event
from backend.protocol.messages import AudioFormat, AudioFormatEvent, AudioFrameMetadata, CancelEvent, FlushEvent, HelloEvent, PingEvent, ToolConfirmationResponseEvent, UserTextEvent
from backend.services.pipeline_orchestrator import PipelineOrchestrator
from backend.sessions.session_manager import session_manager

router = APIRouter()
logger = logging.getLogger("uvicorn.error")
rate_limiter = ConnectionRateLimiter(settings.WS_RATE_LIMIT_PER_MINUTE, settings.WS_MAX_CONNECTIONS_PER_USER, settings.REDIS_URL)

def _origin_allowed(websocket: WebSocket) -> bool:
    """Allow non-browser clients while enforcing configured browser origins."""
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    return "*" in settings.ALLOWED_ORIGINS or origin in settings.ALLOWED_ORIGINS

def _next_sequence(websocket: WebSocket) -> int:
    sequence = int(websocket.scope.get("voice_sequence", 0))
    websocket.scope["voice_sequence"] = sequence + 1
    return sequence


def _claim_scopes(claims: dict) -> frozenset[str]:
    """Normalize common JWT scope claim shapes without trusting client frames."""
    raw = claims.get("scopes", claims.get("scope", []))
    if isinstance(raw, str):
        return frozenset(scope for scope in raw.split() if scope)
    if isinstance(raw, (list, tuple, set)):
        return frozenset(str(scope) for scope in raw if str(scope))
    return frozenset()


def _claim_tenant(claims: dict, user_id: str) -> str:
    tenant = claims.get("tenant_id", claims.get("tid", user_id))
    return str(tenant) if tenant else user_id


def _requested_session_id(websocket: WebSocket) -> str:
    """Accept only a reconnect handle; identity still comes from authenticated JWT."""
    params = getattr(websocket, "query_params", {}) or {}
    requested = params.get("session_id") if hasattr(params, "get") else None
    if requested and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", str(requested)):
        return str(requested)
    return str(uuid4())


def _event_metadata(session_id: str, *, sequence: int = 0, generation_id: str | None = None) -> dict:
    return {
        "protocol_version": "1.0",
        "session_id": session_id,
        "turn_id": "gateway",
        "sequence": sequence,
        "generation_id": generation_id,
        "timestamp_ms": __import__("time").time_ns() // 1_000_000,
    }


async def _send_error(websocket: WebSocket, session_id: str, code: str, message: str, *, retryable: bool = False, orchestrator=None):
    payload = {
        "type": "error",
        **_event_metadata(session_id, generation_id=websocket.scope.get("voice_generation_id") if hasattr(websocket, "scope") else None),
        "code": code,
        "message": message,
        "retryable": retryable,
    }
    send_raw = getattr(orchestrator, "send_raw_event", None)
    if send_raw is not None:
        await send_raw(payload)
    else:
        payload["sequence"] = _next_sequence(websocket)
        await websocket.send_json(payload)


async def _send_pong(websocket: WebSocket, session_id: str, orchestrator=None):
    payload = {
        "type": "pong",
        **_event_metadata(session_id, generation_id=websocket.scope.get("voice_generation_id")),
    }
    send_raw = getattr(orchestrator, "send_raw_event", None)
    if send_raw is not None:
        await send_raw(payload)
    else:
        payload["sequence"] = _next_sequence(websocket)
        await websocket.send_json(payload)


@router.websocket("/ws/audio")
async def audio_websocket_endpoint(websocket: WebSocket):
    session_id = _requested_session_id(websocket)
    expected_audio_bytes = None
    claims = authenticate_websocket(websocket)
    if claims is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    user_id = str(claims.get("sub"))
    rate_limit_id = user_id if user_id != "anonymous" else f"anon_{session_id}"
    # Check origin before acquiring a connection slot: acquiring first and
    # then rejecting leaked the slot permanently.
    if not _origin_allowed(websocket):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    if not await rate_limiter.acquire_async(rate_limit_id):
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    session = session_manager.claim(session_id, user_id, _claim_scopes(claims), _claim_tenant(claims, user_id))
    if session is None:
        # Another live connection holds this session id; do not hijack it.
        await rate_limiter.release_async(rate_limit_id)
        try:
            await websocket.accept()
            if not hasattr(websocket, "scope"):
                websocket.scope = {}
            websocket.scope["voice_sequence"] = 0
            await _send_error(
                websocket, session_id, "SESSION_IN_USE",
                "This session is already connected. Close the other connection and try again.",
                retryable=True,
            )
        except Exception:
            pass
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    try:
        await websocket.accept()
    except Exception:
        session_manager.remove(session_id, session)
        await rate_limiter.release_async(rate_limit_id)
        raise
    if not hasattr(websocket, "scope"):
        websocket.scope = {}
    websocket.scope["voice_session_id"] = session_id
    websocket.scope["voice_user_id"] = user_id
    websocket.scope["voice_sequence"] = 0
    websocket.scope["voice_generation_id"] = session.generation_id
    client_ip = websocket.client.host if websocket.client else "unknown"
    logger.info(f"Client connected for live voice pipeline: {client_ip}")

    server_audio_format = AudioFormat(
        sample_rate_hz=settings.AUDIO_SAMPLE_RATE,
        channels=settings.AUDIO_CHANNELS,
        sample_width_bytes=settings.AUDIO_SAMPLE_WIDTH_BYTES,
    )
    await websocket.send_json({
        "type": "ready",
        **_event_metadata(session_id, sequence=_next_sequence(websocket), generation_id=session.generation_id),
        "server_version": "1.0.0",
        "audio_format": server_audio_format.model_dump(),
    })

    # Safely initialize the pipeline orchestrator
    try:
        try:
            orchestrator = PipelineOrchestrator(websocket, session=session)
        except TypeError as exc:
            # Preserve the transport seam for lightweight test/dummy adapters
            # that still implement the pre-session constructor.
            if "session" not in str(exc):
                raise
            orchestrator = PipelineOrchestrator(websocket)
        await orchestrator.start()
    except Exception as startup_err:
        logger.error(f"Failed to initialize pipeline orchestrator: {str(startup_err)}")
        try:
            await _send_error(
                websocket,
                session_id,
                "PIPELINE_STARTUP_FAILED",
                "Server pipeline setup failed",
                retryable=True,
            )
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
        except Exception:
            pass
        session_manager.remove(session_id, session)
        await rate_limiter.release_async(rate_limit_id)
        return

    try:
        while True:
            try:
                message = await asyncio.wait_for(
                    websocket.receive(), timeout=max(1, settings.WS_HEARTBEAT_SECONDS)
                )
            except asyncio.TimeoutError:
                await _send_pong(websocket, session_id, orchestrator)
                continue

            if message.get("type") == "websocket.disconnect":
                break

            # Audio frames are exempt from the control-message rate limit:
            # the browser sends metadata+binary every 20 ms (200 msg/s),
            # which alone exhausts a 12,000/min limit in ~60 s and killed
            # live voice sessions. Frame size is bounded separately below.
            _is_audio_meta = "text" in message and '"audio_frame"' in str(message.get("text", ""))[:64]
            if "bytes" not in message and not _is_audio_meta and not await rate_limiter.allow_message_async(rate_limit_id):
                await _send_error(websocket, session_id, "RATE_LIMITED", "WebSocket message rate exceeded", retryable=True)
                await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
                break

            if "bytes" in message:
                audio_chunk = message["bytes"]
                if not isinstance(audio_chunk, bytes):
                    await _send_error(websocket, session_id, "INVALID_AUDIO", "Binary audio frame is required")
                    await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                    break
                if not audio_chunk or len(audio_chunk) > settings.WS_MAX_MESSAGE_BYTES:
                    await _send_error(websocket, session_id, "AUDIO_FRAME_TOO_LARGE", "Audio frame exceeds the configured limit")
                    await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                    break
                if expected_audio_bytes is not None and len(audio_chunk) != expected_audio_bytes:
                    await _send_error(websocket, session_id, "AUDIO_LENGTH_MISMATCH", "Binary frame does not match its metadata")
                    await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                    break
                try:
                    validate_audio_frame(audio_chunk, AudioFrameMetadata(
                        session_id=session_id,
                        turn_id=websocket.scope.get("voice_turn_id", "gateway"),
                        byte_length=len(audio_chunk),
                        frame_index=0,
                    ), server_audio_format)
                except ValueError as frame_error:
                    await _send_error(websocket, session_id, "INVALID_AUDIO_FRAME", str(frame_error))
                    await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                    break
                expected_audio_bytes = None
                await orchestrator.handle_audio_chunk(audio_chunk)
                
            elif "text" in message:
                text_data = message["text"]
                try:
                    if len(text_data.encode("utf-8")) > settings.WS_MAX_MESSAGE_BYTES:
                        await _send_error(websocket, session_id, "MESSAGE_TOO_LARGE", "Control message exceeds the configured limit")
                        await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                        break
                    event = parse_event(text_data, direction="client")
                    if getattr(event, "session_id", session_id) != session_id:
                        # Events for another session are never processed.
                        await _send_error(
                            websocket, session_id, "SESSION_ID_MISMATCH",
                            "Message session_id does not match this connection.",
                            orchestrator=orchestrator,
                        )
                        continue
                    if (
                        event.type not in {"hello", "audio_format", "ping", "audio_frame", "cancel", "flush", "tool_confirmation_response", "user_text", "client_metrics"}
                        and event.generation_id
                        and event.generation_id != websocket.scope["voice_generation_id"]
                    ):
                        await _send_error(websocket, session_id, "STALE_GENERATION", "Message belongs to a cancelled generation")
                        continue
                    if isinstance(event, HelloEvent):
                        if event.session_id != session_id:
                            await _send_error(
                                websocket,
                                session_id,
                                "SESSION_ID_MISMATCH",
                                "hello.session_id must match the session advertised by ready",
                            )
                            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                            break
                        # Acknowledge hello so clients can tell a fresh
                        # session from a resumed one. Resumed only when
                        # the client presented a prior session handle.
                        ack = {
                            "type": "hello_ack",
                            **_event_metadata(session_id, generation_id=websocket.scope.get("voice_generation_id")),
                            "resumed": bool(event.resume_token and event.resume_token == session_id),
                            "server_version": "1.0.0",
                        }
                        send_raw = getattr(orchestrator, "send_raw_event", None)
                        if send_raw is not None:
                            await send_raw(ack)
                        else:
                            ack["sequence"] = _next_sequence(websocket)
                            await websocket.send_json(ack)
                    elif isinstance(event, PingEvent):
                        await _send_pong(websocket, session_id, orchestrator)
                    elif isinstance(event, AudioFormatEvent):
                        expected = server_audio_format
                        if event.format != expected:
                            await _send_error(websocket, session_id, "UNSUPPORTED_AUDIO_FORMAT", "Audio format does not match the server contract")
                            await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                            break
                    elif event.type == "audio_frame":
                        expected_audio_bytes = event.byte_length
                        # Use the client's turn_id from the audio_frame metadata for validation
                        websocket.scope["voice_turn_id"] = event.turn_id
                        if expected_audio_bytes > settings.WS_MAX_MESSAGE_BYTES:
                            await _send_error(websocket, session_id, "AUDIO_FRAME_TOO_LARGE", "Audio metadata exceeds the configured limit")
                            await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                            break
                    elif isinstance(event, (CancelEvent, FlushEvent)):
                        # The orchestrator is the single writer of
                        # audio_flush; the router must not emit a second
                        # one (duplicate, out-of-order sequences).
                        try:
                            await orchestrator.interrupt(reason=event.reason or "cancel")
                        except TypeError:
                            await orchestrator.interrupt()
                        websocket.scope["voice_generation_id"] = getattr(getattr(orchestrator, "session", None), "generation_id", websocket.scope["voice_generation_id"])
                    elif isinstance(event, ToolConfirmationResponseEvent):
                        # Tool confirmation handling should not cancel the main response generation task.
                        # The orchestrator handles confirmation internally and manages its own tasks.
                        task = asyncio.create_task(orchestrator.handle_tool_confirmation(event.confirmation_id, event.approved))
                        task.add_done_callback(
                            lambda t: logger.error("Confirmation task failed: %s", t.exception()) 
                            if not t.cancelled() and t.exception() else None
                        )
                        # Store confirmation task separately to avoid race with main response task
                        if not hasattr(orchestrator, "_confirmation_tasks"):
                            orchestrator._confirmation_tasks = set()
                        orchestrator._confirmation_tasks.add(task)
                        task.add_done_callback(orchestrator._confirmation_tasks.discard)
                    elif isinstance(event, UserTextEvent):
                        await orchestrator.handle_text_input(event.text)
                    elif event.type == "client_metrics":
                        # Browser mic diagnostics (track label/settings,
                        # silence detection). Log-only; never affects the
                        # turn. Values are bounded by the message size cap.
                        logger.info(
                            "Client metrics session=%s %s",
                            session_id,
                            {k: str(v)[:160] for k, v in list(event.metrics.items())[:20]},
                        )
                except (ValueError, json.JSONDecodeError) as protocol_error:
                    # One malformed message must not kill the session or leak
                    # internal validation details to the user.
                    logger.warning("Invalid protocol message from %s: %s", session_id, protocol_error)
                    await _send_error(
                        websocket,
                        session_id,
                        "INVALID_PROTOCOL_MESSAGE",
                        "That message could not be understood and was ignored.",
                        retryable=True,
                        orchestrator=orchestrator,
                    )
                    continue

    except WebSocketDisconnect:
        logger.info(f"Client disconnected: {client_ip}")
    except Exception as e:
        logger.error(f"WebSocket error with {client_ip}: {str(e)}")
    finally:
        await rate_limiter.release_async(rate_limit_id)
        await orchestrator.close()
        session_manager.remove(session_id, session)
