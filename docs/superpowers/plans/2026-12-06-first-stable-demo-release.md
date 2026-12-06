# First Stable Demo Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver an error-free, end-to-end operable localhost voice & text assistant with smooth tool calling (Safe, Web Search, RAG, Local Workspace, Google Workspace), live audio streaming, and a polished presenter-ready web UI for tomorrow's demo.

**Architecture:** Fix backend runtime defects (test runner compatibility, tool-registry scoping, missing imports, LangGraph confirmation audio resume, zero-key web search fallback, unified presenter identity, 2-byte PCM alignment) and upgrade the modular browser UI (`frontend/index.html`, `frontend/static/*`) with a text fallback bar, RAG document uploader, Google OAuth status/popup flow, capability badges, and resilient WebSocket/audio playback.

**Tech Stack:** Python 3.10, FastAPI, Uvicorn, Pydantic v2, LangGraph, ChatGroq (`qwen/qwen3.8-27b`), Deepgram Flux STT, ElevenLabs / Deepgram TTS, Silero VAD, HTML5 + Tailwind CDN + Vanilla ES Modules (`AudioWorklet`, `AudioContext`).

**Spec:** User requirements for first stable demo release (localhost presenter mode; built-in safe tools + RAG + live web search with zero-key fallback + Google Workspace with confirmation modal + local workspace tools) and `AGENTS.md`.

## Global Constraints

- Python 3.10+ required; virtual environment is `D:\Alabhya\Real-Time-Voice-Agent\venv`.
- All credentials loaded from environment variables via `python-dotenv`; never hardcode or log API keys/secrets.
- Pydantic v2 strict schemas (`extra="forbid"`) for all WebSocket protocol events.
- `asyncio` non-blocking execution throughout backend services; zero blocking HTTP/sync I/O on the event loop.
- Modular separation of concerns across `backend/services/`, `backend/tools/`, `backend/routers/`, and `frontend/static/`.
- All state-changing tools (`workspace_create_file`, `workspace_apply_patch`, `google_gmail_send`, `google_calendar_create`, etc.) must remain confirmation-gated.
- Both `.\venv\Scripts\python.exe -m pytest -q` and `node --check frontend/static/*.js` must pass cleanly.

## Review Focus

1. **Test runner blind spot (`pytest 9.2.0` crash):** `pytest 9.2.0` currently crashes at startup (`NodeId._str_cache`), causing 17+ pytest-style test files (`test_end_to_end.py`, `test_tool_integration.py`, `test_rag.py`, `test_memory.py`, etc.) to go unexecuted when falling back to `unittest`. Pinning `pytest<9.0.0` restores full suite execution.
2. **Odd-byte PCM chunks & audio truncation:** `httpx.Response.aiter_bytes()` can yield odd-byte chunks that throw `RangeError` in browser `new Int16Array()`, and `VoicePlaybackQueue.maxChunks = 64` silently drops audio on multi-sentence answers.
3. **Broken confirmation-resume speech & missing `import json`:** Confirming a gated tool sends a hardcoded text delta without resuming LLM summarization or TTS speech, and `pipeline_orchestrator.py` lacks `import json` so `web_search` citation cards silently fail.
4. **Local presenter `user_id` mismatch:** `authenticate_http` returns `"anonymous:http"` while `authenticate_websocket` returns `"anonymous:<client_ip>"`, preventing OAuth tokens and RAG docs uploaded over HTTP from being accessible inside the WebSocket session.
5. **Groq token/schema bloat & unconfigured Brave key:** Binding all 60+ tools (including MS Graph, ESP32, MERN, Twilio) overflows Groq's free-tier context, and `web_search` fails when `WEB_SEARCH_API_KEY` is empty.

---

### Task 1: Restore Full Pytest Suite & Curate Active Tool Registry

**Files:**
- Modify: `backend/requirements.txt:38-41`
- Modify: `backend/core/config.py:102-116`
- Modify: `backend/tools/registry.py:89-177`
- Modify: `backend/services/llm_service.py:19-36`
- Test: `tests/test_tool_foundation.py`, `tests/test_configuration.py`

**Interfaces:**
- Produces: `Settings.TOOL_GROUPS: list[str]` (default `["safe", "web", "workspace", "google"]`), `ToolRegistry(definitions=..., groups: Sequence[str] | None = None)`.
- Consumes: `settings.TOOL_GROUPS` in `LLMService.__init__`.

- [ ] **Step 1: Write failing test for group-filtered `ToolRegistry` in `tests/test_tool_foundation.py`**

```python
def test_registry_filters_by_tool_groups():
    from backend.tools.registry import ToolRegistry
    reg = ToolRegistry(groups=("safe", "web"))
    names = {d.tool.name for d in reg.definitions}
    assert "calculate" in names
    assert "web_search" in names
    assert "device_command_execute" not in names
    assert "sms_send" not in names
```

- [ ] **Step 2: Pin `pytest>=8.0.0,<9.0.0` and `pytest-asyncio>=0.23.0,<1.0.0` in `backend/requirements.txt` and reinstall in `venv`**

Run: `.\venv\Scripts\pip install "pytest>=8.0.0,<9.0.0" "pytest-asyncio>=0.23.0,<1.0.0"`
Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_tool_foundation.py -k test_registry_filters_by_tool_groups`
Expected: FAIL with `TypeError: ToolRegistry.__init__() got an unexpected keyword argument 'groups'`.

- [ ] **Step 3: Clean `backend/tools/registry.py`, add `TOOL_GROUPS` to `backend/core/config.py`, and wire `LLMService`**
  - Delete leftover trailing lines 170–177 in `backend/tools/registry.py`.
  - Tag each `ToolDefinition` or map group membership (`safe`, `workspace`, `web`, `google`, `microsoft`, `integration`, `telephony`) and accept `groups: Sequence[str] | None = None` in `ToolRegistry.__init__` (`None` preserves all tools for backwards-compatible tests).
  - Add `TOOL_GROUPS: List[str] = Field(default_factory=lambda: ["safe", "web", "workspace", "google"])` to `Settings` in `backend/core/config.py`.
  - Pass `groups=settings.TOOL_GROUPS` when instantiating `ToolRegistry` in `LLMService.__init__`.

- [ ] **Step 4: Run full `pytest -q` baseline**

Run: `Remove-Item Env:DEBUG -ErrorAction SilentlyContinue; .\venv\Scripts\python.exe -m pytest -q`
Expected: All existing test files collect and pass (fix any stale/broken test assertions discovered when running the previously skipped pytest files).

- [ ] **Step 5: Commit**

```bash
git add backend/requirements.txt backend/core/config.py backend/tools/registry.py backend/services/llm_service.py tests/test_tool_foundation.py
git commit -m "fix: restore pytest 8 suite and add capability-grouped tool registry"
```

---

### Task 2: Fix Web Search Zero-Key Fallback & Citation Card Emission

**Files:**
- Modify: `backend/tools/web_tools.py:99-135`
- Modify: `backend/services/pipeline_orchestrator.py:1-15,176-203`
- Test: `tests/test_web_tools.py`, `tests/test_web_search_brave.py`

**Interfaces:**
- Produces: `WebService.search(query, max_results=5, domains=None) -> str` supporting Brave (when `WEB_SEARCH_API_KEY` set, without `format=json`) and zero-key DuckDuckGo HTML/Instant-Answer fallback (when `WEB_SEARCH_API_KEY` is empty).

- [ ] **Step 1: Write failing tests for missing-key DuckDuckGo fallback and citation event emission**

```python
# In tests/test_web_search_brave.py
def test_search_falls_back_to_public_duckduckgo_without_api_key():
    # Mock httpx.Client returning DuckDuckGo HTML result links when WEB_SEARCH_API_KEY == ""
    ...
    assert len(parsed["items"]) >= 1
    assert parsed["items"][0]["url"].startswith("https://")
```

- [ ] **Step 2: Run test to verify failure**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_web_search_brave.py`
Expected: FAIL (no DuckDuckGo fallback exists; attempts Brave without key).

- [ ] **Step 3: Update `WebService.search` and fix `import json` in `pipeline_orchestrator.py`**
  - Add `import json` to `backend/services/pipeline_orchestrator.py`.
  - In `WebService.search()`: if `settings.WEB_SEARCH_API_KEY` is set and provider is `brave`, omit `format=json` and send `X-Subscription-Token`; if `WEB_SEARCH_API_KEY` is empty, query DuckDuckGo HTML endpoint (`https://html.duckduckgo.com/html/`, parsing `<a class="result__a">` & snippets safely) or DuckDuckGo Instant Answer API fallback, respecting `WEB_MAX_RESPONSE_BYTES` and `domains` filtering.

- [ ] **Step 4: Run web tool tests**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_web_tools.py tests/test_web_search_brave.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/tools/web_tools.py backend/services/pipeline_orchestrator.py tests/test_web_search_brave.py
git commit -m "fix: add zero-key web search fallback and fix citation JSON import"
```

---

### Task 3: Fix LangGraph Tool Confirmation Resume, Spoken Audio, Text Input Event & PCM Alignment

**Files:**
- Modify: `backend/protocol/messages.py:60-72,128-131`
- Modify: `backend/routers/websocket_router.py:240-250`
- Modify: `backend/llm/graph.py:15-45,63-176`
- Modify: `backend/services/llm_service.py:89-100`
- Modify: `backend/services/pipeline_orchestrator.py:204-225,274-315,375-415`
- Modify: `backend/services/tts_service.py:25-87`
- Test: `tests/test_tool_confirmation_protocol.py`, `tests/test_websocket_contract.py`, `tests/test_protocol.py`

**Interfaces:**
- Produces: `UserTextEvent(type="user_text", text: str)` in `backend/protocol/messages.py`.
- Produces: `PipelineOrchestrator.handle_text_input(text: str)` and spoken TTS resume in `PipelineOrchestrator.handle_tool_confirmation(confirmation_id: str, approved: bool)`.
- Produces: `VoiceAgentGraph.resume_confirmation(...) -> tuple[ToolResult | None, str]`.

- [ ] **Step 1: Write failing tests for `UserTextEvent`, odd-byte PCM alignment in `TTSService`, and confirmation resume summary**

```python
# In tests/test_tool_confirmation_protocol.py
async def test_confirmation_resume_returns_spoken_summary():
    ...
    result, summary = await graph.resume_confirmation(...)
    assert result.status == "success"
    assert isinstance(summary, str) and len(summary) > 0
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_tool_confirmation_protocol.py tests/test_protocol.py`
Expected: FAIL.

- [ ] **Step 3: Implement backend fixes**
  - Add `UserTextEvent` (`text: str = Field(min_length=1, max_length=4000)`) to `_CLIENT` in `backend/protocol/messages.py`; dispatch `UserTextEvent` in `websocket_router.py` to `await orchestrator.handle_text_input(event.text)`.
  - In `backend/llm/graph.py`: track `tool_call_count` inside `VoiceAgentState`, ignore empty `AIMessage` content on interrupt in `astream()`, and make `resume_confirmation()` return `(self._last_confirmation_result, final_text)`.
  - In `backend/services/pipeline_orchestrator.py`:
    - Add `handle_text_input(text: str)` invoking the same turn/quota/memory/RAG/LLM/TTS pipeline as `handle_transcript(text, is_final=True)`.
    - In `handle_tool_confirmation()`: stream TTS audio (`AudioStartEvent` -> PCM chunks -> `AudioEndEvent` -> `ResponseTextDeltaEvent(..., is_final=True)` -> `LISTENING`) for the resumed summary.
    - Fix `QUOTA_EXCEEDED` branch in `handle_transcript()` to remain in `LISTENING` instead of invalid `"IDLE"`.
  - In `backend/services/tts_service.py`: honor `settings.TTS_PROVIDER` order (`elevenlabs` vs `deepgram`) and maintain a 1-byte remainder buffer per sentence so every yielded PCM chunk has an even byte length.

- [ ] **Step 4: Run tests**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_tool_confirmation_protocol.py tests/test_protocol.py tests/test_websocket_contract.py tests/test_end_to_end.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/protocol/messages.py backend/routers/websocket_router.py backend/llm/graph.py backend/services/llm_service.py backend/services/pipeline_orchestrator.py backend/services/tts_service.py tests/
git commit -m "fix: stream spoken confirmation resume, add user_text event, and align TTS PCM"
```

---

### Task 4: Unify Presenter Identity, Add Google OAuth Status/Popup Flow & Capabilities Endpoint

**Files:**
- Modify: `backend/core/security.py:19-55`
- Modify: `backend/routers/google_oauth_router.py:1-48`
- Modify: `backend/main.py:89-106`
- Test: `tests/test_auth.py`, `tests/test_google_oauth_and_writes.py`, `tests/test_static_routes.py`

**Interfaces:**
- Produces: `GET /api/v1/oauth/google/status` returning `{"configured": bool, "connected": bool, "scopes": list[str]}`.
- Produces: `GET /api/v1/oauth/google/start?scopes=...&redirect=true` (302 redirect when `redirect=true`) and HTML popup closer on `/api/v1/oauth/google/callback`.
- Produces: `GET /api/v1/capabilities` returning active providers, `tools_enabled`, `active_tools`, `web_search_mode`, `google_oauth_configured`, and `workspace_roots_count`.

- [ ] **Step 1: Write failing tests for unified anonymous dev ID, `/oauth/google/status`, and `/api/v1/capabilities`**

```python
# In tests/test_static_routes.py
def test_capabilities_endpoint_returns_runtime_summary():
    resp = client.get("/api/v1/capabilities")
    assert resp.status_code == 200
    body = resp.json()
    assert "tools_enabled" in body and "active_tools" in body
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_auth.py tests/test_static_routes.py`
Expected: FAIL.

- [ ] **Step 3: Implement identity unification, OAuth UX routes, and `/api/v1/capabilities`**
  - In `backend/core/security.py`: when `JWT_SECRET` is unset and `ENVIRONMENT != "production"`, return `{"sub": "anonymous:local"}` consistently in both `authenticate_websocket` and `authenticate_http` (keep existing fail-closed behavior in `production` or when `JWT_SECRET` is set).
  - In `backend/routers/google_oauth_router.py`: add `/status`, support `redirect: bool = False` on `/start`, and return `HTMLResponse` on `/callback` that notifies `window.opener.postMessage({type: "google_oauth_connected"}, window.location.origin)` and closes cleanly.
  - In `backend/main.py`: add `GET /api/v1/capabilities`.

- [ ] **Step 4: Run auth, OAuth, and static route tests**

Run: `.\venv\Scripts\python.exe -m pytest -q tests/test_auth.py tests/test_google_oauth_and_writes.py tests/test_static_routes.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/core/security.py backend/routers/google_oauth_router.py backend/main.py tests/
git commit -m "feat: unify local presenter identity and add OAuth status and capabilities endpoints"
```

---

### Task 5: Upgrade Frontend Audio Playback, Text Chat Fallback, RAG Upload UI & Polished Interface

**Files:**
- Modify: `frontend/static/playback-queue.js:1-32`
- Modify: `frontend/static/audio-client.js:20-61`
- Modify: `frontend/index.html:1-146`
- Modify: `frontend/static/app_modular.js:1-315`

**Interfaces:**
- Consumes: `WSS /api/v1/ws/audio` (`user_text` event, `ready`, `state`, `transcript`, `response_text_delta`, `tool_status`, `tool_confirmation`, `ui_card`, `telemetry`, `error`).
- Consumes: `GET /api/v1/capabilities`, `GET /api/v1/oauth/google/status`, `POST /api/v1/rag/documents`, `DELETE /api/v1/rag/documents/{source_id}`.

- [ ] **Step 1: Fix `VoicePlaybackQueue` & `AudioClient`**
  - In `frontend/static/playback-queue.js`: slice odd trailing byte before `new Int16Array(...)`, remove silent drop at 64 chunks so full spoken responses play smoothly.
  - In `frontend/static/audio-client.js`: call `await this.context.resume()` in `start()` and resume if `suspended` in `enqueue()`.

- [ ] **Step 2: Upgrade `frontend/index.html` & `frontend/static/app_modular.js` for presentation-ready end-user UX**
  - Use `window.location.host || 'localhost:8000'` for WebSocket URL.
  - Remove erroneous `scheduleReconnect()` call on server `error` messages while WS is open.
  - Add a **Text / Hybrid Input Bar** (`#text-prompt-form`, `#text-prompt-input`) that sends `user_text` over WS (or connects WS on submit if disconnected in text-only mode!) plus clickable demo prompt pills (`What time is it?`, `Search latest AI news`, `Calculate 245 * 18`).
  - Add a **Knowledge Base (RAG) Card** allowing `.txt`/`.md`/`.json` upload (`POST /api/v1/rag/documents`) and source deletion (`DELETE /api/v1/rag/documents/{id}`).
  - Add **Live Capabilities & Active Tools Strip** populated from `/api/v1/capabilities`, timestamped tool execution log entries (don't overwrite same-tool history), `Escape` key handler on the confirmation modal, and live Google OAuth status polling + popup `postMessage` listener.

- [ ] **Step 3: Validate JS syntax**

Run: `node --check frontend/static/app_modular.js frontend/static/audio-client.js frontend/static/audio-worklet.js frontend/static/playback-queue.js frontend/static/protocol.js frontend/static/session-state.js frontend/static/telemetry.js`
Expected: Exit code 0 with zero syntax errors.

- [ ] **Step 4: Commit**

```bash
git add frontend/index.html frontend/static/
git commit -m "feat: upgrade frontend UI with text fallback, RAG uploader, OAuth flow, and audio queue fixes"
```

---

### Task 6: Demo Workspace, LLM Tool-Calling Tuning & One-Command Demo Launcher

**Files:**
- Modify: `backend/agent/prompts.py:1-21`
- Modify: `backend/llm/providers.py:5-7`
- Create: `data/demo_workspace/project_overview.md`
- Create: `data/demo_workspace/meeting_notes.txt`
- Modify: `.env.example` & local `.env` (non-secret flags `TOOLS_ENABLED=true`, `WORKSPACE_ROOTS=["data/demo_workspace"]`)
- Create: `scripts/start_demo.ps1`

- [ ] **Step 1: Tune system prompt & token budget**
  - Update `backend/llm/providers.py` `_common_kwargs` `max_tokens` from `150` to `400` so tool-calling JSON arguments and summaries never truncate.
  - Update `backend/agent/prompts.py` `SYSTEM_PROMPT` to instruct concise 1–3 sentence spoken answers, natural reading of numbers/times, and explicit guidance to use tools when asked about current time, calculations, web info, uploaded documents, workspace files, or Google Workspace.

- [ ] **Step 2: Create safe demo workspace fixtures & `.env` non-secret defaults**
  - Create `data/demo_workspace/project_overview.md` and `data/demo_workspace/meeting_notes.txt` for safe live workspace tool demos.
  - Set `TOOLS_ENABLED=true` and `WORKSPACE_ROOTS=["data/demo_workspace"]` in `.env` (preserving all existing API keys untouched) and mirror defaults in `.env.example`.
  - Add `scripts/start_demo.ps1` to launch `.\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000` cleanly.

- [ ] **Step 3: Run configuration and agent tests**

Run: `Remove-Item Env:DEBUG -ErrorAction SilentlyContinue; .\venv\Scripts\python.exe -m pytest -q tests/test_configuration.py tests/test_agent_graph.py`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add backend/agent/prompts.py backend/llm/providers.py data/demo_workspace/ .env.example scripts/start_demo.ps1
git commit -m "chore: tune LLM tool prompt/tokens and add demo workspace & launcher"
```

---

### Task 7: End-to-End Verification, Live Server Smoke Test & Handoff Update

**Files:**
- Create: `tests/test_demo_smoke.py`
- Modify: `docs/current_state_handoff.md`

- [ ] **Step 1: Add automated FastAPI TestClient smoke test covering `/api/v1/capabilities`, RAG upload+query, `user_text` -> tool execution, and confirmation modal flow**
- [ ] **Step 2: Run full `pytest -q` and `node --check` across all files**

Run: `Remove-Item Env:DEBUG -ErrorAction SilentlyContinue; .\venv\Scripts\python.exe -m pytest -q`
Expected: 100% pass across all 33 test files.

- [ ] **Step 3: Live localhost server smoke check (with real configured Groq + Deepgram + ElevenLabs keys)**

Run Uvicorn on `127.0.0.1:8000` and verify `/health`, `/readyz`, `/api/v1/capabilities`, and a live WebSocket `user_text` turn invoking `get_current_time`, `calculate`, `web_search`, and RAG Q&A returning non-empty TTS PCM bytes and UI citation cards.

- [ ] **Step 4: Update `docs/current_state_handoff.md` and commit**

```bash
git add tests/test_demo_smoke.py docs/current_state_handoff.md
git commit -m "docs: verify first stable demo release and update handoff"
```
