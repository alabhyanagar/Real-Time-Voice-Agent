# Real-Time Multimodal Voice Agent — Project Context

## 1. Overview & Active Stack
A real-time cascade voice & text assistant with tool calling, RAG, and human-in-the-loop confirmation.
- **Backend:** Python 3.10 (`.\venv\Scripts\python.exe`), FastAPI, Uvicorn, WebSockets, Pydantic v2, LangGraph (`langgraph>=1.2.0,<1.3.0`).
- **Frontend:** HTML5, Tailwind CSS (CDN), Vanilla ES Modules (`AudioWorklet`, `AudioContext`) in `frontend/`.
- **AI & Speech Providers (configured in `.env`):**
  - **VAD:** Silero VAD (`silero_vad` package, offline-first preload; `BARGE_IN_ENABLED=false` by default for demo stability).
  - **STT:** Deepgram Flux (`flux-general-multi`, `language_hint=["en"]`, `eot_threshold=0.8`).
  - **LLM:** Groq (`openai/gpt-oss-120b` via `ChatGroq`, token-streamed).
  - **TTS:** ElevenLabs (`eleven_flash_v2_5`, 16 kHz PCM) with Deepgram Aura fallback and persistent `httpx.AsyncClient` pooling.
  - **Web Search:** Serper (`SERPER_API_KEY`) → Google Custom Search → Brave → DuckDuckGo zero-key fallback.

## 2. Key Files & Responsibilities
- **`backend/main.py`**: FastAPI app, lifespan, static frontend serving (`/`, `/privacy`, `/support`), `/health`, `/livez`, `/readyz`, `/api/v1/capabilities`.
- **`backend/core/config.py`**: Typed Pydantic `Settings` loaded from `.env`.
- **`backend/core/security.py`**: JWT auth in production; unified `"anonymous:local"` identity in local dev.
- **`backend/routers/websocket_router.py`**: `WS /api/v1/ws/audio` handling binary 20ms PCM frames and versioned JSON events (`user_text`, `tool_confirmation_response`, `cancel`, `hello`, `audio_format`).
- **`backend/services/pipeline_orchestrator.py`**: Coordinates VAD → STT → RAG → LangGraph LLM → TTS, confirmation modal resume (`_speak_text`), and once-per-turn tool filler.
- **`backend/llm/graph.py`**: Tool-enabled `VoiceAgentGraph` with Python 3.10-safe `_interrupt_with_config`, `_token_queue` streaming, and `5,000`-char tool output cap.
- **`backend/tools/registry.py`**: `ToolRegistry` (`CORE_TOOLS_ONLY=True` binds 15 core tools across `safe`, `web`, `workspace`, `google` groups).
- **`backend/tools/web_tools.py`**: `web_search`, `web_fetch` (multi-redirect, nav-stripped, `4,000`-char cap), `get_weather` (Open-Meteo, zero-key).
- **`backend/tools/google_tools.py` & `backend/routers/google_oauth_router.py`**: Gmail & Calendar tools + OAuth2 PKCE flow (`/status`, `/start`, `/callback`, `/revoke`).
- **`backend/routers/rag_router.py` & `backend/memory/rag/`**: Document upload/query/delete for grounded Q&A.
- **`frontend/index.html` & `frontend/static/app_modular.js`**: Single-page UI with mic/text hybrid input, quick demo prompts, live capabilities strip, tool/citation logs, RAG uploader, Google Workspace connect/status, and confirmation modal.

## 3. Running & Testing
- **Start Demo Server:** `.\scripts\start_demo.ps1` → open `http://localhost:8000`
- **Run Full Test Suite:** `Remove-Item Env:DEBUG -ErrorAction SilentlyContinue; .\venv\Scripts\python.exe -m pytest -q`
- **Check Frontend JS Syntax:** `node --check frontend/static/*.js`
- **Detailed History:** See `docs/current_state_handoff.md`.
