import asyncio
import logging
import httpx
from typing import AsyncGenerator
from backend.core.config import settings

logger = logging.getLogger("uvicorn.error")


class TTSProviderError(RuntimeError):
    """Configured TTS providers failed; the user must be told."""

    def __init__(self, message: str, *, code: str = "TTS_FAILURE"):
        super().__init__(message)
        self.code = code
        self.retryable = True

class TTSService:
    def __init__(self):
        self.elevenlabs_api_key = settings.ELEVENLABS_API_KEY
        self.deepgram_api_key = settings.DEEPGRAM_API_KEY
        # Using ElevenLabs Flash v2.5 model optimized for ultra-low latency speech generation
        self.model_id = "eleven_flash_v2_5"
        # Default verified premade voice ID (e.g. George "JBFqnCBsd6RMkjVDRZzb")
        self.voice_id = getattr(settings, "ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
        self._cancelled = False
        self._elevenlabs_disabled = False
        self._client: httpx.AsyncClient | None = None

    @property
    def is_configured(self) -> bool:
        """True when at least one TTS provider key is present."""
        return bool((self.elevenlabs_api_key or "").strip() or (self.deepgram_api_key or "").strip())

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(
                connect=float(getattr(settings, "PROVIDER_CONNECT_TIMEOUT_SECONDS", 5.0)),
                read=float(getattr(settings, "PROVIDER_READ_TIMEOUT_SECONDS", 20.0)),
                write=float(getattr(settings, "PROVIDER_READ_TIMEOUT_SECONDS", 20.0)),
                pool=float(getattr(settings, "PROVIDER_CONNECT_TIMEOUT_SECONDS", 5.0)),
            ))
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def cancel(self) -> None:
        """Cancel the current provider stream (used by barge-in)."""
        self._cancelled = True

    def reset(self) -> None:
        self._cancelled = False

    @staticmethod
    async def align_pcm_chunks(chunks: AsyncGenerator[bytes, None]) -> AsyncGenerator[bytes, None]:
        """Ensure streamed 16-bit PCM chunks are always 2-byte aligned."""
        remainder = b""
        async for chunk in chunks:
            if not chunk:
                continue
            buf = remainder + chunk
            even_len = len(buf) - (len(buf) % 2)
            if even_len > 0:
                yield buf[:even_len]
            remainder = buf[even_len:]

    async def _stream_elevenlabs(self, text: str) -> AsyncGenerator[bytes, None]:
        if not self.elevenlabs_api_key or self._cancelled or self._elevenlabs_disabled:
            return
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream?output_format=pcm_16000"
        headers = {"xi-api-key": self.elevenlabs_api_key, "Content-Type": "application/json", "Accept": "audio/pcm"}
        payload = {"text": text, "model_id": self.model_id, "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}}
        client = self._get_client()
        async with client.stream("POST", url, headers=headers, json=payload) as response:
            if response.status_code != 200:
                if response.status_code in {401, 402, 403}:
                    self._elevenlabs_disabled = True
                logger.warning("ElevenLabs returned %s", response.status_code)
                return
            async for chunk in response.aiter_bytes(chunk_size=1024):
                if self._cancelled:
                    return
                if chunk:
                    yield chunk

    async def _stream_deepgram(self, text: str) -> AsyncGenerator[bytes, None]:
        if not self.deepgram_api_key or self._cancelled:
            return
        url = "https://api.deepgram.com/v1/speak?model=aura-orion-en&encoding=linear16&sample_rate=16000"
        headers = {"Authorization": f"Token {self.deepgram_api_key}", "Content-Type": "application/json"}
        client = self._get_client()
        async with client.stream("POST", url, headers=headers, json={"text": text}) as response:
            if response.status_code != 200:
                logger.warning("Deepgram TTS returned %s", response.status_code)
                return
            async for chunk in response.aiter_bytes(chunk_size=1024):
                if self._cancelled:
                    return
                if chunk:
                    yield chunk

    async def _stream_sentence(self, text: str) -> AsyncGenerator[bytes, None]:
        if self._cancelled or not text.strip():
            return
        providers = (
            [("deepgram", self._stream_deepgram), ("elevenlabs", self._stream_elevenlabs)]
            if getattr(settings, "TTS_PROVIDER", "elevenlabs") == "deepgram"
            else [("elevenlabs", self._stream_elevenlabs), ("deepgram", self._stream_deepgram)]
        )
        deadline = float(getattr(settings, "PROVIDER_TURN_TIMEOUT_SECONDS", 30.0))
        attempted = False
        failures: list[str] = []
        for name, fn in providers:
            if self._cancelled:
                return
            key = self.elevenlabs_api_key if name == "elevenlabs" else self.deepgram_api_key
            if not (key or "").strip():
                continue
            if name == "elevenlabs" and self._elevenlabs_disabled:
                failures.append("elevenlabs disabled after auth failure")
                continue
            attempted = True
            emitted = False
            try:
                stream = self.align_pcm_chunks(fn(text))
                iterator = stream.__aiter__()
                while True:
                    try:
                        chunk = await asyncio.wait_for(iterator.__anext__(), timeout=deadline)
                    except StopAsyncIteration:
                        break
                    emitted = True
                    yield chunk
                if emitted:
                    return
                failures.append(f"{name} returned no audio")
                logger.warning("%s TTS returned no audio; trying fallback provider", name)
            except asyncio.TimeoutError:
                if emitted:
                    return
                failures.append(f"{name} timed out")
                logger.warning("%s TTS stream timed out after %.0fs", name, deadline)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if emitted:
                    return
                failures.append(f"{name}: {exc}")
                logger.warning("%s TTS stream failed: %s", name, exc)
        if attempted and not self._cancelled:
            # Configured providers all failed: surface it instead of
            # pretending to speak with zero audio bytes.
            raise TTSProviderError(
                "Speech output failed (" + "; ".join(failures) + "). Showing the text response instead."
            )

    @staticmethod
    async def _sentences(text_iterator: AsyncGenerator[str, None]) -> AsyncGenerator[str, None]:
        buffer = ""
        async for token in text_iterator:
            buffer += token
            while True:
                boundary = next((i for i, char in enumerate(buffer) if char in ".!?\n"), -1)
                if boundary < 0 and len(buffer) < 180:
                    break
                if boundary < 0:
                    boundary = 179
                sentence, buffer = buffer[:boundary + 1], buffer[boundary + 1:]
                if sentence.strip():
                    yield sentence.strip()
        if buffer.strip():
            yield buffer.strip()

    async def stream_audio_from_text(self, text_iterator: AsyncGenerator[str, None]) -> AsyncGenerator[bytes, None]:
        """
        Consumes text tokens from an LLM stream, sends them to ElevenLabs (with Deepgram Aura fallback),
        and yields streaming raw 16kHz PCM audio chunks.
        """
        self.reset()
        async for sentence in self._sentences(text_iterator):
            if self._cancelled:
                break
            async for chunk in self._stream_sentence(sentence):
                yield chunk
