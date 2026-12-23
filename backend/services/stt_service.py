import asyncio
import logging
import threading
from typing import Awaitable, Callable, Optional, Any
from deepgram import DeepgramClient
from deepgram.core.events import EventType
from backend.core.config import settings

logger = logging.getLogger("uvicorn.error")

def _get_attr(obj: Any, key: str, default: Any = None) -> Any:
    """Helper to safely extract fields whether obj is a dictionary or a Pydantic/SDK model."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)

class STTService:
    def __init__(self, on_transcript_callback: Callable[[str, bool], Awaitable[None]]):
        self.api_key = settings.DEEPGRAM_API_KEY.strip().strip("'").strip('"') if settings.DEEPGRAM_API_KEY else ""
        self.on_transcript_callback = on_transcript_callback
        
        self.client: Optional[DeepgramClient] = None
        self._connection: Optional[Any] = None
        self._is_connected: bool = False
        self._connection_lock = threading.RLock()  # Protects connection state
        
        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._stop_event = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._current_transcript: str = ""
        self._connection_error: Optional[Exception] = None

        if self.api_key:
            self.client = DeepgramClient(api_key=self.api_key)

    @property
    def is_configured(self) -> bool:
        """True when a Deepgram API key is present, so voice input can work."""
        return bool(self.api_key)

    @property
    def is_connected(self) -> bool:
        with self._connection_lock:
            return self._is_connected

    @property
    def connection(self) -> Optional[Any]:
        with self._connection_lock:
            return self._connection

    def _set_connected(self, value: bool) -> None:
        with self._connection_lock:
            self._is_connected = value

    def _set_connection(self, conn: Optional[Any]) -> None:
        with self._connection_lock:
            self._connection = conn

    def _submit_callback(self, text: str, is_final: bool) -> None:
        """Bridge SDK worker-thread callbacks into asyncio without orphaned errors."""
        loop = self._loop
        if not loop or not loop.is_running() or loop.is_closed():
            return
        future = asyncio.run_coroutine_threadsafe(
            self.on_transcript_callback(text, is_final), loop
        )
        def _log_failure(f):
            if not f.cancelled() and f.exception() is not None:
                logger.error("Transcript handling failed: %s", f.exception())
        future.add_done_callback(_log_failure)

    def reset_turn(self) -> None:
        self._current_transcript = ""

    async def connect(self):
        """Establishes live streaming WebSocket connection to Deepgram Flux v2 with multilingual (English + Hindi) support."""
        if not self.api_key or not self.client:
            logger.error("DEEPGRAM_API_KEY is missing or empty. STT service cannot connect.")
            return

        self._loop = asyncio.get_running_loop()
        self._ready_event.clear()
        self._stop_event.clear()
        self._set_connected(False)
        self._connection_error = None
        self._current_transcript = ""

        # Launch listener in dedicated worker thread
        self._thread = threading.Thread(target=self._run_listener, daemon=True)
        self._thread.start()

        # Await connection ready event without blocking asyncio event loop.
        # Bounded so a bad key / unreachable provider cannot hang startup.
        connect_timeout = float(getattr(settings, "PROVIDER_CONNECT_TIMEOUT_SECONDS", 5.0)) + 1.0
        try:
            connected = await asyncio.to_thread(self._ready_event.wait, timeout=connect_timeout)
            if not connected or not self.is_connected:
                error = self._connection_error or "Unknown connection error"
                logger.error("Timed out or failed while connecting to Deepgram Live STT: %s", error)
                self._set_connected(False)
            else:
                logger.info("Connected to Deepgram Live STT (flux-general-multi) successfully.")
        except Exception as e:
            logger.error(f"Error during Deepgram connect: {str(e)}")
            self._set_connected(False)

    def _run_listener(self):
        """Worker thread running Deepgram live WebSocket listener."""
        try:
            keyterms = [t.strip() for t in str(getattr(settings, "STT_KEYTERMS", "") or "").split(",") if t.strip()]
            hints = [h.strip() for h in str(getattr(settings, "STT_LANGUAGE_HINTS", "en,hi") or "").split(",") if h.strip()] or ["en"]
            connect_kwargs = dict(
                model="flux-general-multi",
                language_hint=hints,
                eot_threshold=0.8,
                eot_timeout_ms=5000,
                encoding="linear16",
                sample_rate=16000,
            )
            if keyterms:
                # Repeated keyterm params; plain terms, no weights.
                connect_kwargs["keyterm"] = keyterms
                logger.info("Deepgram keyterm prompting enabled for %d term(s).", len(keyterms))
            with self.client.listen.v2.connect(**connect_kwargs) as connection:
                self._set_connection(connection)

                def on_open(_):
                    self._set_connected(True)
                    self._ready_event.set()

                def on_close(_):
                    self._set_connected(False)
                    logger.info("Deepgram STT WebSocket closed.")

                def on_error(err):
                    logger.error(f"Deepgram STT WebSocket error: {err}")
                    self._set_connected(False)
                    self._connection_error = err
                    self._ready_event.set()

                def on_message(result):
                    try:
                        event = _get_attr(result, "event")
                        turn_index = _get_attr(result, "turn_index")
                        eot_confidence = _get_attr(result, "end_of_turn_confidence")
                        transcript = _get_attr(result, "transcript")

                        if event == "StartOfTurn":
                            logger.info("Deepgram StartOfTurn (turn %s)", turn_index)
                            self._current_transcript = ""

                        if transcript:
                            self._current_transcript = transcript
                            is_final = (event == "EndOfTurn")
                            logger.info("Deepgram transcript event=%s final=%s: %r", event, is_final, transcript[:120])
                            
                            loop = self._loop
                            if loop and loop.is_running() and not loop.is_closed():
                                self._submit_callback(transcript, is_final)

                        if event == "EndOfTurn":
                            logger.info("Deepgram EndOfTurn (turn %s, confidence %s)", turn_index, eot_confidence)
                            # If transcript was not in this message but accumulated earlier
                            if not transcript and self._current_transcript:
                                loop = self._loop
                                if loop and loop.is_running() and not loop.is_closed():
                                    self._submit_callback(self._current_transcript, True)
                            self._current_transcript = ""

                    except Exception as ex:
                        logger.error(f"Error handling Deepgram message: {str(ex)}")

                connection.on(EventType.OPEN, on_open)
                connection.on(EventType.CLOSE, on_close)
                connection.on(EventType.ERROR, on_error)
                connection.on(EventType.MESSAGE, on_message)

                logger.info("Starting Deepgram live STT listening loop...")
                connection.start_listening()

        except Exception as e:
            logger.error(f"Failed to connect or maintain Deepgram STT stream: {str(e)}")
            self._connection_error = e
            self._set_connected(False)
            self._ready_event.set()
        finally:
            self._set_connected(False)
            self._set_connection(None)

    async def send_audio(self, audio_chunk: bytes):
        """Streams raw binary PCM audio chunks to Deepgram."""
        if not self.is_connected:
            return
        conn = self.connection
        if not conn:
            return
        try:
            conn.send_media(audio_chunk)
        except Exception as e:
            logger.error(f"Error sending audio chunk to Deepgram: {str(e)}")
            self._set_connected(False)

    async def close(self):
        """Closes the Deepgram WebSocket connection cleanly."""
        self._set_connected(False)
        conn = self.connection
        if conn:
            try:
                conn.send_close_stream()
            except Exception:
                pass
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            await asyncio.to_thread(self._thread.join, timeout=1.5)
        self._set_connection(None)
        logger.info("Deepgram STT service closed cleanly.")
