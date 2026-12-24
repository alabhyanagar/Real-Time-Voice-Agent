# Real-Time Voice Agent

This repository contains the baseline cascade voice assistant:

```text
Browser microphone
  -> FastAPI WebSocket
  -> Silero VAD
  -> Deepgram STT
  -> Groq/Qwen LLM
  -> ElevenLabs or Deepgram TTS
  -> Browser PCM playback
```

## Local setup

1. Create or activate a Python 3.10+ virtual environment.
2. Install backend dependencies:

   ```powershell
   python -m pip install -r backend/requirements.txt
   ```

   On Linux without a GPU, prefer the CPU-only install to avoid the
   multi-GB CUDA torch download:

   ```bash
   python -m pip install -r backend/requirements-cpu.txt
   ```

3. Copy `.env.example` to `.env` and add provider credentials.
4. Start the API from the repository root:

   ```powershell
   uvicorn backend.main:app --reload
   ```

5. Open `http://localhost:8000/` in a browser.

## Configuration

Configuration is loaded from process environment variables and, for local development, from `.env` in the project root or `backend/.env`. Use `.env.example` as the template. The provider-neutral settings are:

- `LLM_PROVIDER`: `groq`, `gemini`, `anthropic`, or `local`.
- `LLM_MODEL`: model identifier for the selected provider.
- `LLM_BASE_URL`: optional base URL for local/OpenAI-compatible servers.
- `ENVIRONMENT`: `development`, `test`, `staging`, or `production`.

Redis, PostgreSQL, ChromaDB, JWT, tool, VAD and telemetry settings are validated centrally. Redis/PostgreSQL/Chroma startup is enabled with `REQUIRE_EXTERNAL_SERVICES=true`.

## Baseline tests

Run the provider-free transport, configuration, session and audio tests with:

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
# or: python -m pytest -q
```

The WebSocket test uses a fake orchestrator. It verifies transport behavior without loading Silero or contacting external providers.

## Implementation status

This is a demo-stage cascade voice assistant, not a production release.
The browser voice/text pipeline (Silero VAD, Deepgram STT, LLM, TTS
playback), session memory, RAG upload/citations, and the tool
confirmation framework are implemented, but note the defaults:

- Knowledge-base search is semantic with Gemini as primary
  (`GEMINI_API_KEY`, model `gemini-embedding-001`) and a local model as
  runtime fallback: llama.cpp/Bionic serving Qwen3-Embedding-0.6B GGUF
  (`llama-server --embeddings --pooling last`, configured via
  `LLAMACPP_BASE_URL`/`LLAMACPP_EMBED_MODEL`), Ollama
  (`ollama pull nomic-embed-text`), or local sentence-transformers.
  Provider failure walks that chain before offline keyword-style
  matching; `/api/v1/capabilities` reports primary vs effective.
- Tools are **off by default** (`TOOLS_ENABLED=false`); a fresh clone
  is a tool-free voice/text chat.
- Without provider keys in `.env` (Deepgram, Groq or another LLM,
  ElevenLabs/Deepgram TTS) the UI loads and text turns reply that the
  model is not configured; voice input/output report themselves as
  not configured instead of failing silently.
- The hosted private beta described in the archived planning docs has
  not been built; Android/desktop clients and Docker deployment are
  not verified release paths.

Historical plan and handoff documents live under `docs/archive/` and
describe earlier stages; they overstate current completion. See
[`docs/archive/current_state_handoff.md`](docs/archive/current_state_handoff.md)
and [`docs/archive/step16_testing_evaluation.md`](docs/archive/step16_testing_evaluation.md)
for that history, and judge current behaviour from the code and tests.
