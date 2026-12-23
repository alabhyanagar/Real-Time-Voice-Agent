import torch
import numpy as np
import logging
import threading
from backend.core.config import settings
from backend.audio.turn_detector import TurnDetector

logger = logging.getLogger("uvicorn.error")

class VADService:
    _model_cache = None
    _utils_cache = None
    _model_lock = threading.Lock()

    def __init__(self, sampling_rate: int = 16000, threshold: float = 0.5):
        self.sampling_rate = sampling_rate
        self.threshold = threshold
        self.model = None
        self.utils = None
        # Silero VAD requires exact window sizes: 512 for 16kHz, 256 for 8kHz
        self.window_size = 512 if sampling_rate == 16000 else 256
        self.bytes_per_window = self.window_size * 2  # 16-bit PCM = 2 bytes per sample
        self._buffer = bytearray()
        self._last_prob = 0.0
        self.turn_detector = TurnDetector(
            threshold=threshold,
            onset_frames=settings.VAD_SPEECH_ONSET_FRAMES,
            hangover_frames=settings.VAD_SILENCE_HANGOVER_FRAMES,
        )
        self._load_model()

    @classmethod
    def preload_model(cls) -> bool:
        """Preloads and caches the Silero VAD model during application startup."""
        try:
            with cls._model_lock:
                if cls._model_cache is None:
                    torch.set_num_threads(1)
                    model_loaded = False
                    # Try silero_vad package first (preferred, no torch.hub dependency).
                    # Prefer the ONNX variant: current torch releases no longer
                    # ship torch.jit.load, which the TorchScript variant needs.
                    try:
                        from silero_vad import load_silero_vad
                        try:
                            cls._model_cache = load_silero_vad(onnx=True)
                        except TypeError:
                            # Older silero-vad without the onnx parameter.
                            cls._model_cache = load_silero_vad()
                        cls._utils_cache = ()
                        model_loaded = True
                        logger.info("Silero VAD loaded from silero_vad package.")
                    except ImportError:
                        logger.debug("silero_vad package not available, trying torch.hub")
                    except Exception as e:
                        logger.warning("Failed to load from silero_vad package: %s", e)
                    
                    # Fallback to torch.hub if package not available
                    if not model_loaded:
                        try:
                            cls._model_cache, cls._utils_cache = torch.hub.load(
                                repo_or_dir="snakers4/silero-vad", model="silero_vad",
                                force_reload=False, trust_repo=True, skip_validation=True
                            )
                            model_loaded = True
                            logger.info("Silero VAD loaded from torch.hub.")
                        except Exception as e:
                            logger.error("Failed to load Silero VAD from torch.hub: %s", e)
                    
                    if not model_loaded:
                        raise RuntimeError("Could not load Silero VAD model from any source")
            logger.info("Silero VAD model preloaded successfully.")
            return True
        except Exception as e:
            logger.error("Failed to preload Silero VAD model: %s", e)
            return False

    @property
    def available(self) -> bool:
        """True when the real Silero model loaded (not the RMS fallback)."""
        return self.model is not None

    def _load_model(self):
        """Loads the pre-trained enterprise-grade Silero VAD model via torch.hub."""
        self.preload_model()
        self.model, self.utils = self.__class__._model_cache, self.__class__._utils_cache

    def process_chunk(self, audio_chunk: bytes) -> float:
        """
        Buffers raw PCM audio chunks (16-bit mono) and evaluates Silero VAD
        in exact 512-sample windows. Returns highest speech probability in chunk.
        """
        if not audio_chunk:
            return self._last_prob

        self._buffer.extend(audio_chunk)

        evaluated_probs = []
        while len(self._buffer) >= self.bytes_per_window:
            window_raw = bytes(self._buffer[:self.bytes_per_window])
            del self._buffer[:self.bytes_per_window]

            # Convert 16-bit PCM bytes to normalized float32 tensor
            audio_np = np.frombuffer(window_raw, dtype=np.int16).astype(np.float32) / 32768.0
            if self.model:
                audio_tensor = torch.from_numpy(audio_np)
                with torch.no_grad():
                    prob = self.model(audio_tensor, self.sampling_rate).item()
            else:
                # RMS-derived probability is deliberately conservative and only
                # used until Silero is available.
                prob = min(1.0, float(np.sqrt(np.mean(audio_np * audio_np)) * 8.0))
            evaluated_probs.append(prob)

        if evaluated_probs:
            self._last_prob = max(evaluated_probs)

        return self._last_prob

    def reset(self):
        """Resets the internal hidden states of the VAD model and buffer between utterances."""
        self._buffer.clear()
        self._last_prob = 0.0
        self.turn_detector.reset()
        if self.model and hasattr(self.model, "reset_states"):
            self.model.reset_states()
