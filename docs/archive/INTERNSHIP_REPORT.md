# AI/ML Internship Report: Real-Time Multimodal Cascade Voice Agent

**Submitted by:** `[Intern Full Name]` (`[Enrollment / Roll Number]`)  
**Role:** AI / Machine Learning Engineering Intern  
**Organization:** `[Organization Name]`, `[City, Country]`  
**Industry / Faculty Supervisor:** `[Supervisor / Mentor Name]`  
**Internship Period:** `12-10-2026` to `07-12-2026`  
**Project Repository:** `Real-Time-Voice-Agent`

---

## Table of Contents

1. [1. ORGANIZATION PROFILE](#1-organization-profile)
   - [1.1 Overview of the Organization](#11-overview-of-the-organization)
   - [1.2 Core Offerings and Domain Focus](#12-core-offerings-and-domain-focus)
   - [1.3 Internship Role and Responsibilities](#13-internship-role-and-responsibilities)
   - [1.4 Work Environment and Learning Experience](#14-work-environment-and-learning-experience)
2. [2. INTRODUCTION](#2-introduction)
   - [2.1 Project Overview](#21-project-overview)
   - [2.2 Problem Statement](#22-problem-statement)
   - [2.3 Objectives](#23-objectives)
   - [2.4 Scope and Boundaries](#24-scope-and-boundaries)
   - [2.5 Development Methodology and Workflow](#25-development-methodology-and-workflow)
3. [3. SYSTEM ANALYSIS & DESIGN](#3-system-analysis--design)
   - [3.1 Existing System vs. Proposed Solution](#31-existing-system-vs-proposed-solution)
   - [3.2 Functional and Non-Functional Requirements](#32-functional-and-non-functional-requirements)
   - [3.3 Hardware and Software Requirements](#33-hardware-and-software-requirements)
   - [3.4 System Architecture](#34-system-architecture)
   - [3.5 Data Flow and Control Logic](#35-data-flow-and-control-logic)
   - [3.6 UML Diagrams](#36-uml-diagrams)
     - [3.6.1 Use Case Diagram](#361-use-case-diagram)
     - [3.6.2 Activity Diagram](#362-activity-diagram)
     - [3.6.3 Class / Component Diagram](#363-class--component-diagram)
     - [3.6.4 Sequence Diagram](#364-sequence-diagram)
4. [4. IMPLEMENTATION](#4-implementation)
   - [4.1 Tech Stack, Libraries, and Tools](#41-tech-stack-libraries-and-tools)
   - [4.2 Module Breakdown and Key Features](#42-module-breakdown-and-key-features)
   - [4.3 End-to-End Execution Flow](#43-end-to-end-execution-flow)
   - [4.4 Database / Storage Schema or API Design](#44-database--storage-schema-or-api-design)
   - [4.5 Challenges Encountered and Resolutions](#45-challenges-encountered-and-resolutions)
5. [5. RESULTS, TESTING & EVALUATION](#5-results-testing--evaluation)
   - [5.1 Testing Strategy and Test Cases](#51-testing-strategy-and-test-cases)
   - [5.2 System Outputs and Demonstrations](#52-system-outputs-and-demonstrations)
   - [5.3 Performance Metrics and Analysis](#53-performance-metrics-and-analysis)
   - [5.4 Limitations and Edge Cases](#54-limitations-and-edge-cases)
6. [6. CONCLUSION AND FUTURE SCOPE](#6-conclusion-and-future-scope)
   - [6.1 Key Learnings from the Internship](#61-key-learnings-from-the-internship)
   - [6.2 Conclusion](#62-conclusion)
   - [6.3 Future Scope and Enhancements](#63-future-scope-and-enhancements)
- [REFERENCES](#references)
- [APPENDIX A: SAMPLE CONFIGURATIONS, SCHEMAS, OR CODE](#appendix-a-sample-configurations-schemas-or-code)
- [APPENDIX B: ADDITIONAL SCREENSHOTS OR LOGS](#appendix-b-additional-screenshots-or-logs)

---

## 1. ORGANIZATION PROFILE

### 1.1 Overview of the Organization
`[Organization Name]` is a technology-driven organization based in `[City, Country]` focused on applied Artificial Intelligence, software engineering, and intelligent automation systems. During the internship period (`12-10-2026` to `07-12-2026`), the engineering team concentrated on building low-latency conversational AI interfaces, retrieval-augmented generation (RAG) pipelines, and policy-governed agent workflows ready for real-world deployment.

### 1.2 Core Offerings and Domain Focus
- **Applied AI & LLM Systems:** Design of conversational assistants, multi-turn memory layers, and tool-using agents built on modern open-weight and hosted inference engines.
- **Retrieval-Augmented Generation (RAG):** Document ingestion, chunking, vector indexing, and grounded question answering with source attribution.
- **Speech & Real-Time Streaming Applications:** Asynchronous audio/WebSocket pipelines combining Voice Activity Detection (VAD), streaming Speech-to-Text (STT), and low-latency Text-to-Speech (TTS).
- **Cloud-Native & Cross-Platform Engineering:** Production-oriented FastAPI services, Docker/Kubernetes infrastructure templates, observability telemetry, and web/mobile/desktop client surfaces.

### 1.3 Internship Role and Responsibilities
As an **AI / Machine Learning Engineering Intern**, responsibilities spanned end-to-end research, backend/frontend implementation, reliability hardening, and automated verification:
1. Researching cascade voice-agent architectures, real-time speech protocols, and LangGraph tool-calling patterns.
2. Implementing isolated async modules for VAD (`vad_service.py`), live STT (`stt_service.py`), LangGraph LLM orchestration (`llm_service.py`, `llm/graph.py`), and streaming TTS (`tts_service.py`).
3. Building policy-governed tool integrations (Web Search, Open-Meteo Weather, Workspace file/Git mutations, and OAuth-authenticated Google Gmail/Calendar/Contacts) with human-in-the-loop confirmation.
4. Developing the modular Vanilla JavaScript Web Audio frontend (`frontend/index.html`, `frontend/static/`), RAG document manager, and hybrid text/voice UX.
5. Diagnosing production edge cases (rate limits, Python 3.10 async compatibility, audio framing, environment variable precedence) and authoring automated unit, contract, and smoke tests.

### 1.4 Work Environment and Learning Experience
Work followed an iterative, milestone-driven software engineering workflow structured around daily internship logbook tracking, design documentation (`docs/`), incremental modular commits, and automated `pytest` + Node.js verification gates. Working across asynchronous Python (`asyncio`), LangGraph state graphs, WebSockets, OAuth 2.0, and browser Web Audio APIs provided practical experience bridging ML/LLM research with reliable, user-facing system engineering.

---

## 2. INTRODUCTION

### 2.1 Project Overview
The **Real-Time Multimodal Cascade Voice Agent** is a full-stack conversational AI assistant that lets users speak naturally—or type via a hybrid text input bar—over a persistent WebSocket connection while receiving streaming spoken audio (`16 kHz` linear PCM) alongside real-time text deltas, grounded RAG citations, and interactive confirmation prompts for sensitive external actions.

Rather than functioning as a closed-book chatbot, the system integrates a bounded **LangGraph tool-calling agent** supporting **16 active core tools** across four capability groups (`safe`, `web`, `workspace`, `google`), plus a modular `telephony` group deferred cleanly for upgraded carrier accounts.

### 2.2 Problem Statement
Traditional request-response voice assistants suffer from three practical bottlenecks:
1. **High Perceived Latency:** Batch audio recording followed by full-text LLM generation and non-streaming TTS creates multi-second silences before the user hears a reply.
2. **Unsafe or Unbounded Tool Execution:** Allowing LLMs to execute workspace file mutations, send emails, or create calendar invites without explicit user confirmation, timeouts, rate limits, and recursion bounds risks unintended side effects or infinite retry loops.
3. **Fragile Session & Rate-Limit State:** Free-tier inference/speech APIs impose strict tokens-per-minute (TPM) and credit quotas, while mid-turn interruptions (or browser/IDE environment mismatches) can easily desynchronize audio playback, WebSocket generation IDs, or conversation state.

### 2.3 Objectives
- Build an asynchronous **VAD → STT → RAG → LangGraph LLM → TTS** cascade pipeline over `FastAPI` WebSockets with streaming PCM audio (`20 ms` capture frames, `16 kHz` mono `pcm_s16le`).
- Implement **human-in-the-loop tool confirmation** (`tool_confirmation` / `tool_confirmation_response`) and explicit Google OAuth scopes (`gmail.readonly`, `gmail.send`, `calendar.readonly`, `calendar.events`, `contacts.readonly`) for external actions.
- Provide **provider resilience and low-latency defaults**: offline-first Silero VAD preloading, `openai/gpt-oss-20b` on Groq with automatic `429` retry, persistent `httpx.AsyncClient` connection pooling in TTS, automatic ElevenLabs-to-Deepgram Aura failover, and multi-provider Web Search (Serper → Google Custom Search → Brave → DuckDuckGo).
- Deliver a responsive, accessible single-page **Vanilla ES6 JS + Tailwind CSS** web interface featuring live state visualization, hybrid text fallback, **Stop Speaking** barge-in control, RAG document upload/deletion, and live capability pills.
- Validate system correctness and regressions with a comprehensive automated test suite (`145` passing `pytest` tests and JS syntax checks).

### 2.4 Scope and Boundaries
- **In Scope:**
  - Real-time local browser microphone capture (`AudioWorklet`) and WebSocket streaming (`WS /api/v1/ws/audio`) plus text turn parity (`user_text`).
  - Grounded Q&A over user-uploaded `.txt`, `.md`, and `.json` documents via ChromaDB RAG (`/api/v1/rag/*`).
  - Active tool groups (`TOOL_GROUPS=["safe", "web", "workspace", "google"]`, `CORE_TOOLS_ONLY=true`): `calculate`, `get_current_time`, workspace list/search/read/create/patch, `web_search`, `web_fetch`, `get_weather`, `google_gmail_search`, `google_gmail_read`, `google_gmail_send`, `google_calendar_list`, `google_calendar_create` (with automatic Google Meet conferencing), and fuzzy/list-all `google_contacts_search`.
  - Companion client/deployment scaffolding preserved in `android/`, `desktop/`, and `infra/`.
- **Out of Scope / Deferred:**
  - `telephony` (`sms_send`, `call_place` in `backend/tools/telephony_tools.py`) is implemented with inline TwiML and detailed Twilio error reporting, and unit-tested, but disabled via `TOOL_GROUPS` for the localhost demo due to Twilio trial error `572006` (predefined SMS template restriction).
  - Real-time laptop speaker echo cancellation in hardware/WebRTC AEC is mitigated in software using `BARGE_IN_ENABLED=false` alongside a manual **Stop Speaking** control.

### 2.5 Development Methodology and Workflow
The project was executed iteratively using structured planning, specification documents (`docs/step0_baseline.md` through `docs/step16_testing_evaluation.md` and `docs/phase1_tool_foundation.md` through `docs/phase10_sms_phone.md`), modular per-service isolation (`AGENTS.md` guardrails), and verification-before-completion checks (`pytest -q`, `node --check`, and live HTTP/WebSocket smoke verification).

---

## 3. SYSTEM ANALYSIS & DESIGN

### 3.1 Existing System vs. Proposed Solution

| Aspect | Traditional Turn-Based Assistant | Proposed Cascade Voice Agent |
|---|---|---|
| **Audio Transport** | HTTP multipart file upload per turn | Bidirectional WebSocket (`WS /api/v1/ws/audio`) with `20 ms` `pcm_s16le` frames |
| **Speech Detection** | Fixed push-to-talk / manual submit | Offline-first **Silero VAD** + **Deepgram Flux v2** (`eot_threshold=0.8`) + optional text bar |
| **LLM & Tool Loop** | Tool-free chat or unguarded functions | **LangGraph** `StateGraph` with `ToolRegistry`, `max_tool_calls`, and confirmation interrupts |
| **TTS Delivery** | Wait for full response → synthesize single audio clip | Sentence-chunked streaming TTS with persistent `httpx.AsyncClient` and Deepgram Aura fallback |
| **Cancellation / State** | Overlapping audio or stale responses after cancel | `SessionController` `generation_id` fencing + `audio_flush` reset |
| **Resilience** | Single search/TTS/model API point of failure | Serper → Google → Brave → DuckDuckGo fallback; ElevenLabs → Deepgram TTS fallback; LLM `429` retry |

### 3.2 Functional and Non-Functional Requirements

#### Functional Requirements
1. **Live Voice & Text Interaction:** Capture microphone audio (`16 kHz`, mono, `pcm_s16le`), transcribe speech incrementally (`transcript` interim and final events), and accept direct text turns (`user_text`).
2. **Agentic Tool Calling & Confirmation:** Execute safe read/compute tools directly (`calculate`, `get_weather`, `web_search`, `google_contacts_search`) and pause before side-effect tools (`workspace_create_file`, `workspace_apply_patch`, `google_gmail_send`, `google_calendar_create`) until user approval via `tool_confirmation_response`.
3. **Google Workspace Integration:** Support OAuth 2.0 flow (`/api/v1/oauth/google/start`, `/callback`, `/status`, `/revoke`), fuzzy contact lookup across local `contacts.json` + Google People API + Gmail history, email sending, and Calendar event creation with Google Meet links.
4. **Knowledge Base (RAG):** Allow runtime document upload, vector chunk retrieval with `[S1]..[Sn]` citations (`ui_card`), and document deletion.
5. **Session & Privacy Controls:** Support manual **Stop Speaking** cancellation, microphone mute/unmute, transcript JSON export, and server-side session memory purge (`/api/v1/memory/{session_id}/forget`).

#### Non-Functional Requirements
- **Low Latency:** Stream LLM tokens sentence-by-sentence into TTS and reuse persistent HTTP connections (`httpx.AsyncClient`).
- **Strict Payload Validation & Security:** Enforce Pydantic v2 `extra="forbid"` schemas (`backend/protocol/messages.py`), bounded binary frame sizes (`WS_MAX_MESSAGE_BYTES=65536`), CORS origin allowlists, environment-isolated credentials via `.env`, and workspace path sandboxing.
- **Fault Isolation:** Isolate service failures via circuit breakers (`backend/core/circuit_breaker.py`), timeouts (`PROVIDER_READ_TIMEOUT_SECONDS=20.0`, `TOOL_EXECUTION_TIMEOUT_SECONDS=15.0`), and automatic provider fallbacks.

### 3.3 Hardware and Software Requirements

| Category | Minimum / Development Specification |
|---|---|
| **Processor & RAM** | Multi-core x86_64 CPU (e.g., Intel i5 / Ryzen 5 or higher), ≥ 8 GB RAM |
| **Audio I/O** | Standard microphone & speakers/headset (`16 kHz` Web Audio API capture/playback) |
| **Operating System** | Windows 10/11 (PowerShell 5.1) or Linux/macOS (Docker files provided in `infra/`) |
| **Python Runtime** | Python 3.10+ (`.\venv\Scripts\python.exe`) |
| **Frontend Browser** | Modern Chromium/Edge/Firefox supporting `AudioWorklet` & WebSockets |
| **Network** | Outbound HTTPS/WSS to Groq, Deepgram, ElevenLabs, Google APIs, Serper/Open-Meteo |

### 3.4 System Architecture

The backend (`backend/`) cleanly decouples WebSocket gateway validation, stateful turn orchestration, LangGraph reasoning/tool execution, memory/RAG retrieval, and external service clients:

```mermaid
flowchart LR
    UI["Browser UI (HTML5 + Vanilla ES6 JS + AudioWorklet)"]
    WS["FastAPI WebSocket Gateway (/api/v1/ws/audio)"]
    ORCH["PipelineOrchestrator + OutboundQueue"]
    VAD["Silero VAD (Offline Preload)"]
    STT["Deepgram Live STT (flux-general-multi)"]
    RAG["ChromaDB RAG Retriever"]
    LG["LangGraph VoiceAgentGraph + ToolExecutor"]
    LLM["Groq ChatGroq (openai/gpt-oss-20b)"]
    TOOLS["16 Core Tools (Safe / Web / Workspace / Google)"]
    TTS["TTSService (ElevenLabs Flash v2.5 + Deepgram Aura Fallback)"]

    UI <-->|"20ms PCM Frames + Versioned JSON Events"| WS
    WS <--> ORCH
    ORCH --> VAD
    ORCH --> STT
    ORCH --> RAG
    ORCH <--> LG
    LG <--> LLM
    LG <--> TOOLS
    ORCH --> TTS
    TTS -->|"16kHz Aligned PCM Stream"| WS
```

### 3.5 Data Flow and Control Logic
1. **Session Initialization & Capability Sync:** On page load, the frontend queries `GET /api/v1/capabilities` and `GET /api/v1/oauth/google/status`, rendering active model/tool/search badges and OAuth scope state.
2. **State Machine Lifecycle (`SessionState`):** Each WebSocket session tracks authoritative state transitions (`IDLE` → `LISTENING` → `PROCESSING` → `SPEAKING` → `LISTENING`, plus `INTERRUPTING` and `ERROR`), paired with a monotonic `generation_id`.
3. **Turn Superseding & Recovery:** Finalized user utterances (`is_final=True`) received while `PROCESSING`/`INTERRUPTING`/`ERROR` supersede the prior task via `interrupt(preserve_vad=True)` so newer requests are never dropped, and a `finally` block in `generate_and_stream_response()` guarantees return to `LISTENING`.
4. **Generation-ID Fencing:** When the user clicks **Stop Speaking** (`cancel`), the server advances `session.generation_id`, cancels `current_task`, calls `tts.cancel()`, resets buffers, and emits `audio_flush`. Stale events from cancelled turns are rejected cleanly by `VoiceProtocol.accepts(event)`.

### 3.6 UML Diagrams

#### 3.6.1 Use Case Diagram

```mermaid
flowchart LR
    User(["End User / Presenter"])
    Google(["Google OAuth & Workspace APIs"])
    CloudAI(["Groq / Deepgram / ElevenLabs / Serper"])

    subgraph VoiceAgent["Real-Time Multimodal Voice Agent"]
        UC1["Start Voice Session & Speak Naturally"]
        UC2["Send Hybrid Text Prompts & Demo Chips"]
        UC3["Stop Agent Speech Mid-Turn"]
        UC4["Upload & Query RAG Documents"]
        UC5["Approve or Reject Sensitive Tool Actions"]
        UC6["Search Web, Weather & Workspace Files"]
        UC7["Authorize Google, Search Contacts, Email & Schedule Meet"]
        UC8["Export Transcript or Clear Session Memory"]
    end

    User --> UC1
    User --> UC2
    User --> UC3
    User --> UC4
    User --> UC5
    User --> UC6
    User --> UC7
    User --> UC8
    UC1 --> CloudAI
    UC2 --> CloudAI
    UC7 --> Google
```

#### 3.6.2 Activity Diagram

```mermaid
flowchart TD
    Start(["Session Connected: State = LISTENING"]) --> Input{"Voice PCM or Text Input?"}
    Input -->|"20ms Mic Audio"| VAD["Silero VAD + Deepgram STT Streaming"]
    Input -->|"user_text JSON"| Final["Mark Finalized Turn"]
    VAD -->|"EndOfTurn"| Final
    Final --> StateCheck{"State in PROCESSING / ERROR?"}
    StateCheck -->|"Yes"| InterruptPrior["interrupt(preserve_vad=True)"] --> Process
    StateCheck -->|"No"| Process["State = PROCESSING: Check Quota & Retrieve RAG"]
    Process --> LLM["LangGraph _respond + Tool Loop"]
    LLM -->|"No Tool Call"| TTS["Sentence-Streamed TTS -> SPEAKING"]
    LLM -->|"Safe / Read Tool"| RunTool["ToolExecutor Runs Bounded Tool"] --> LLM
    LLM -->|"Side-Effect Tool"| Confirm{"Emit tool_confirmation Modal"}
    Confirm -->|"Approved"| ExecConf["Execute Tool & Resume LLM Summary"] --> TTS
    Confirm -->|"Rejected"| CancelTool["Inform Rejection & Resume"] --> TTS
    TTS -->|"Audio End / Stop"| Reset["State = LISTENING"]
```

#### 3.6.3 Class / Component Diagram

```mermaid
classDiagram
    class PipelineOrchestrator {
        +SessionController session
        +VADService vad
        +STTService stt
        +LLMService llm
        +TTSService tts
        +OutboundQueue outbound
        +handle_audio_chunk(bytes)
        +handle_transcript(str, bool)
        +handle_text_input(str)
        +handle_tool_confirmation(str, bool)
        +interrupt(bool)
    }
    class LLMService {
        +VoiceAgentGraph graph
        +ToolRegistry tool_registry
        +stream_response(history)
        +resolve_tool_confirmation_with_summary(id, approved)
    }
    class VoiceAgentGraph {
        +int max_tool_calls
        +ToolExecutor executor
        +astream(messages)
        +resume_confirmation(id, approved)
    }
    class ToolExecutor {
        +ToolRegistry registry
        +execute(request, context)
        +execute_confirmation(id, context)
        +reject_confirmation(id, context)
    }
    class TTSService {
        +AsyncClient _client
        +align_pcm_chunks(chunks)
        +stream_audio_from_text(tokens)
        +cancel()
    }
    class GoogleWorkspaceService {
        +contacts_search(query, max_results)
        +gmail_send(to, subject, body)
        +calendar_create(summary, start, end, add_google_meet)
    }

    PipelineOrchestrator --> LLMService
    PipelineOrchestrator --> TTSService
    LLMService --> VoiceAgentGraph
    VoiceAgentGraph --> ToolExecutor
    ToolExecutor --> GoogleWorkspaceService
```

#### 3.6.4 Sequence Diagram

```mermaid
sequenceDiagram
    participant U as Browser UI
    participant WS as WebSocket Router
    participant O as PipelineOrchestrator
    participant G as LangGraph / Groq LLM
    participant T as GoogleWorkspaceService
    participant TTS as TTSService

    U->>WS: binary 20ms PCM frames / user_text
    WS->>O: handle_audio_chunk() / handle_text_input()
    O->>G: stream_response(bounded_history, rag_context)
    G->>T: google_contacts_search(query="Aadharva Nagar")
    T-->>G: {"contacts":[{"email":"nagaratharva7@gmail.com"}]}
    G-->>O: tool_confirmation (google_gmail_send)
    O-->>U: JSON tool_confirmation event
    U->>WS: JSON tool_confirmation_response (approved=true)
    WS->>O: handle_tool_confirmation()
    O->>G: Command(resume={approved:true})
    G->>T: google_gmail_send(...)
    T-->>G: {"status":"SENT"}
    G-->>O: Spoken summary text
    O->>TTS: stream_audio_from_text(summary)
    TTS-->>WS: 16kHz 2-byte-aligned PCM chunks
    WS-->>U: Binary PCM + response_text_delta (is_final=true)
```

---

## 4. IMPLEMENTATION

### 4.1 Tech Stack, Libraries, and Tools

| Layer | Technology / Library | Purpose in Project |
|---|---|---|
| **Web & WS Server** | Python 3.10, `FastAPI >= 0.110.0`, `Uvicorn >= 0.28.0`, `websockets >= 12.0` | Non-blocking ASGI REST & WebSocket server |
| **Schema & Config** | `Pydantic >= 2.6.0`, `pydantic-settings >= 2.2.1`, `python-dotenv >= 1.0.1` | Typed `.env` loading & strict `extra="forbid"` WS contracts |
| **Agent Orchestration** | `LangGraph >= 1.2.0,<1.3.0`, `LangChain >= 1.0.0`, `langchain-groq >= 1.0.0` | Tool-calling state graph, confirmation interrupts, Groq inference (`openai/gpt-oss-20b`) |
| **Speech Processing** | `silero-vad >= 4.0`, `torch >= 2.5.0`, `deepgram-sdk >= 3.0.0` | Offline VAD preloading, Deepgram Live STT (`flux-general-multi`), Aura TTS |
| **TTS & HTTP Pooling** | ElevenLabs API (`eleven_flash_v2_5`), `httpx >= 0.27.0` | Persistent async client pooling for low-latency streaming synthesis |
| **Memory & RAG** | `redis >= 5.2.0`, `chromadb >= 0.6.0`, `langchain-chroma`, `langchain-text-splitters` | Short-term session memory + vector chunk retrieval with citations |
| **Frontend** | HTML5, Tailwind CSS (CDN), Vanilla ES6 Modules, Web Audio (`AudioWorklet`) | Mic capture, PCM queue scheduling, confirmation modal, RAG/OAuth UI |
| **Testing & QA** | `pytest >= 8.0.0,<9.0.0`, `pytest-asyncio >= 0.23.0,<1.0.0`, `ruff`, Node CLI | Automated test suite (`145` tests) and frontend syntax verification |

### 4.2 Module Breakdown and Key Features
- **Configuration & Security (`backend/core/config.py`, `security.py`, `quota_manager.py`, `circuit_breaker.py`):** Centralizes `Settings`, enforces per-user daily turn/search/voice budgets, unifies local dev identity (`anonymous:local`), and protects upstream providers with circuit breakers.
- **Audio & Speech Services (`backend/services/vad_service.py`, `stt_service.py`, `tts_service.py`):**
  - Preloads `silero_vad.load_silero_vad()` offline first before `torch.hub.load(..., skip_validation=True)`.
  - Streams `16 kHz` audio into Deepgram Flux v2 with `language_hint=["en"]` and `eot_threshold=0.8`.
  - Streams ElevenLabs `pcm_16000` audio with `align_pcm_chunks()`, persistent `httpx.AsyncClient`, and automatic failover to Deepgram `aura-orion-en` on `401/402/403`.
- **LangGraph Execution & Tool Governance (`backend/llm/graph.py`, `backend/tools/registry.py`, `executor.py`):**
  - Filters registered tools via `TOOL_GROUPS` and `CORE_TOOLS_ONLY=True` (`16` active core tools), dynamically pruning unconfigured `google` or `workspace` groups (`effective_tool_groups()`).
  - Caps tool outputs at `5,000` characters and counts failed/rejected calls toward `max_tool_calls`, switching `_respond()` to the unbound model once reached so it never hits `GraphRecursionError`.
- **External Integrations (`web_tools.py`, `google_tools.py`, `workspace_tools.py`, `safe_tools.py`):**
  - Web search chain (`Serper` → `Google Custom Search` → `Brave` → `HTMLParser` DuckDuckGo) + `web_fetch` (`4,000`-char clean text) + zero-key Open-Meteo `get_weather`.
  - Google Workspace OAuth + Gmail CRLF MIME builder + Google Meet event creation (`conferenceDataVersion=1`) + fuzzy `SequenceMatcher` and list-all `google_contacts_search`.
- **Frontend UI (`frontend/index.html`, `frontend/static/app_modular.js`, `audio-client.js`, `playback-queue.js`, `protocol.js`, `telemetry.js`):**
  - Displays live state orb, scrollable `#transcript-log`, live `TOOLS & LIVE SOURCES`, citation cards, hybrid text input + quick demo prompt chips, **Stop Speaking**, RAG uploader/manager, and Google Workspace connect/disconnect controls.

### 4.3 End-to-End Execution Flow
1. Browser loads `/` → initializes `VoiceProtocol`, fetches `/api/v1/capabilities` and `/api/v1/oauth/google/status`.
2. User clicks **Start Session** (or sends a text prompt) → WebSocket connects to `/api/v1/ws/audio`, receives `ready` with `session_id` and initial `generation_id`, and replies with `hello` + `audio_format`.
3. `AudioWorklet` streams `20 ms` `pcm_s16le` frames; `PipelineOrchestrator` runs Silero VAD and forwards audio while `state == "LISTENING"` to Deepgram STT.
4. On `EndOfTurn` (or `user_text`), `PipelineOrchestrator` checks daily quotas, runs RAG retrieval (`ui_card` citations), bounds conversation history (`4` messages), and streams tokens from LangGraph/Groq.
5. Safe tools run immediately with `ToolStatusEvent` badges; side-effect tools pause at `_interrupt_with_config`, trigger the UI confirmation modal, and on approval execute and stream a spoken summary via `TTSService`.

### 4.4 Database / Storage Schema or API Design

#### REST API Endpoints
- `GET /`, `/privacy`, `/support`, `/app.js`, `/health`, `/livez`, `/readyz`
- `GET /api/v1/capabilities` — runtime LLM, TTS, Web Search mode, active tool groups, and active tool list
- `GET /api/v1/oauth/google/{status|start|callback|revoke}` — Google OAuth lifecycle
- `POST /api/v1/rag/documents`, `POST /api/v1/rag/query`, `DELETE /api/v1/rag/documents/{source_id}` — RAG knowledge base
- `GET /api/v1/memory`, `GET|DELETE /api/v1/memory/{session_id}`, `POST /api/v1/memory/{session_id}/forget` — privacy/memory controls
- `GET /api/v1/metrics`, `GET /api/v1/metrics/costs`, `GET /api/v1/metrics/session/{session_id}/cost` — observability

#### WebSocket Protocol Events (`backend/protocol/messages.py`, `protocol_version="1.0"`)
- **Client → Server:** `hello`, `audio_format`, `audio_frame` + binary PCM, `user_text`, `tool_confirmation_response`, `cancel`, `flush`, `ping`, `client_metrics`
- **Server → Client:** `ready`, `state`, `transcript`, `response_text_delta`, `audio_start`, `audio_end`, `audio_flush`, `tool_status`, `tool_confirmation`, `ui_card`, `telemetry`, `error`, `pong` + binary PCM

### 4.5 Challenges Encountered and Resolutions
1. **Python 3.10 LangGraph Compatibility & Tool Loops:** `get_stream_writer()` and `interrupt()` caused Python 3.10 context errors, and failed tools did not increment `tool_call_count`—leading to `GraphRecursionError`. **Resolution:** Replaced with explicit `asyncio.Queue` via `RunnableConfig` and `_interrupt_with_config`, counted failed calls toward `max_tool_calls`, and fell back to the unbound model at limit.
2. **Groq Free-Tier 7k–8k TPM Overflows & Model Speed:** `qwen/qwen3.8-27b` and `openai/gpt-oss-120b` triggered `429 rate_limit_exceeded` on multi-turn tool calls. **Resolution:** Standardized on `openai/gpt-oss-20b` (~1,000 tok/s), capped `web_fetch` (`4,000` chars), tool outputs (`5,000` chars), and history (`4` messages), enabled `CORE_TOOLS_ONLY=true`, and added a `429` retry in `llm_service.py`.
3. **Speech-to-Text Typos & List-All Queries on Contacts:** Deepgram Flux produced phonetic variants (`"Aadharva Nagar"`, `"AdharvaNagar"`, `"alebbe nagar"`), while empty queries (`""`, `"*"`) threw validation errors. **Resolution:** Added `_contact_match_score()` (`SequenceMatcher` + token scoring), `list_all` support across `contacts.json` and Google People `connections`, and Gmail header fallback.
4. **Stale IDE-Injected Environment Variables:** VS Code terminal sessions cached older `backend/.env` values (`TOOL_GROUPS`, exhausted `ELEVENLABS_API_KEY`, `DEBUG=True`) in `os.environ`, overriding root `.env`. **Resolution:** Updated `scripts/start_demo.ps1` to purge conflicting `Env:` keys loaded from `backend/.env` and `.env` before launching Uvicorn.
5. **Confirmations, Stop Speaking, and Odd-Byte PCM Glitches:** Confirmation resumes previously returned silently, `audio_flush` could lag generation changes, and odd-length PCM buffers threw Web Audio `Int16Array` errors. **Resolution:** Added `_speak_text()` resume with TTS, processed `audio_flush` before `protocol.accepts()`, aligned PCM chunks server- and client-side, and superseded stalled `PROCESSING` turns cleanly.
6. **Twilio Trial SMS Template Block (`572006`):** Although Twilio inline TwiML calling and structured `HTTPStatusError` reporting (`21608`/`572006`) were implemented, Twilio trial accounts reject custom SMS bodies (`572006`). **Resolution:** Disabled `"telephony"` cleanly in `TOOL_GROUPS` while preserving `backend/tools/telephony_tools.py` for post-upgrade activation.

---

## 5. RESULTS, TESTING & EVALUATION

### 5.1 Testing Strategy and Test Cases
Verification spans unit tests, mocked external-API contract tests, WebSocket generation/cancellation tests, frontend syntax checks, and end-to-end server smoke checks across 32 test files in `tests/`:

| Test Suite Area | Verification Scope |
|---|---|
| `test_configuration.py`, `test_health.py`, `test_static_routes.py` | Typed settings, `/readyz`, `/api/v1/capabilities`, static route serving |
| `test_protocol.py`, `test_websocket_contract.py`, `test_tool_confirmation_protocol.py` | Strict JSON schema validation, `generation_id` cancellation, confirmation pause/resume |
| `test_google_oauth_and_writes.py`, `test_google_tools.py` | OAuth callback handling, Gmail MIME CRLF, Meet creation, fuzzy & list-all contact search |
| `test_web_tools.py`, `test_web_search_brave.py`, `test_workspace_tools.py`, `test_workspace_mutations.py` | Serper/Brave/DuckDuckGo fallbacks, redirects, path sandboxing, file patch previews |
| `test_rag.py`, `test_memory.py`, `test_vad_preload.py`, `test_provider_fallbacks.py` | ChromaDB RAG retrieval, bounded memory, offline Silero VAD preload, `429` retry, circuit breakers |
| `test_telephony_tools.py`, `test_demo_smoke.py` | Inline TwiML escaping, Twilio error parsing, HTTP RAG + WS demo roundtrip |

**Latest Executed Verification Commands & Observed Results:**
- `.\venv\Scripts\python.exe -m pytest -q` (with `start_demo.ps1` env clearing) → **`145 passed, 2 warnings in 26.86s`** *(warnings are PyTorch `FutureWarning: torch.jit.load is deprecated` from Silero VAD)*.
- `node --check frontend/static/app_modular.js` → exited `0` (verified in earlier release check across `frontend/static/*.js` as `0 errors`).

### 5.2 System Outputs and Demonstrations
- **Live Capabilities Endpoint (`GET /api/v1/capabilities`):** Verified returning `llm_provider: groq`, `llm_model: openai/gpt-oss-20b`, `stt_provider: deepgram`, `tts_provider: elevenlabs`, `web_search_mode: serper_google`, `google_oauth_configured: true`, `rag_available: true`, `tool_groups: ['safe', 'web', 'workspace', 'google']`, and `16` active tools.
- **Verified Live Workflows (recorded in session tests & smoke checks):**
  - Calculator (`calculate`), real-time weather (`get_weather`), and cited web search (`web_search` returning `[S1]..[Sn]` clickable cards).
  - RAG document upload & query returning 5 retrieved chunks (`4.38 ms` RAG retrieval observed in UI telemetry).
  - Google Workspace OAuth 5-scope popup connection (`gmail.readonly`, `gmail.send`, `contacts.readonly`, `calendar.events`, `calendar.readonly`), Google Meet scheduling, and email/workspace confirmation modals.
  - ElevenLabs `.env` TTS streaming verified at HTTP `200` (`16,346` PCM bytes) with automatic Deepgram Aura fallback when quota is exhausted.

### 5.3 Performance Metrics and Analysis

| Metric / Parameter | Observed / Configured Value | Notes |
|---|---|---|
| **Audio Capture Frame Size** | `20 ms` (`320` samples @ `16 kHz`, `640` bytes) | Low WebSocket chunking latency |
| **RAG Retrieval Latency (UI telemetry)** | `4.38 ms` (`5` results) | Observed live on uploaded project documentation |
| **Groq Inference Model** | `openai/gpt-oss-20b` (~`1,000 tok/s` rated) | Replaced `qwen/qwen3.8-27b` (~`450 tok/s`) & `120b` (`8k` TPM cap) |
| **TTS Audio Format & Connection** | `16 kHz` linear16 PCM, persistent `httpx.AsyncClient` | Eliminates per-sentence TLS handshakes; 2-byte aligned chunks |
| **VAD Onset / Hangover Tuning** | `VAD_SPEECH_ONSET_FRAMES=7`, `eot_threshold=0.8` | Curbs background noise & premature turn splits |
| **Automated Test Execution** | `145 passed in 26.86s` (`pytest -q`) | Executed after final backend/config changes |

### 5.4 Limitations and Edge Cases
1. **Free-Tier API Quotas:** Groq free keys still enforce per-minute/per-day limits across an organization (`429` retry mitigates transient spikes, not prolonged daily exhaustion), and ElevenLabs free accounts cap at `10,000` credits (mitigated via Deepgram Aura fallback).
2. **Acoustic Echo on Built-in Laptop Speakers:** Without browser/OS headphone isolation, `BARGE_IN_ENABLED=false` is recommended so speaker output does not false-trigger voice barge-in; users use the **Stop Speaking** button instead.
3. **Host Environment Variables & Twilio Trial Caps:** Windows `os.environ` variables take precedence over `.env` unless cleared via `scripts/start_demo.ps1`, and Twilio trial accounts block arbitrary custom SMS (`572006`) until upgraded.
4. **Windows Timer Jitter in Sleep-Based Unit Tests:** Under system load, sub-100ms sleep assertions (`test_half_open_probe_failure_returns_to_open`) occasionally exhibited minor Windows timer jitter in isolated runs before passing on re-run.

---

## 6. CONCLUSION AND FUTURE SCOPE

### 6.1 Key Learnings from the Internship
- Engineering low-latency **async streaming pipelines** (`asyncio`, WebSockets, chunk-aligned PCM audio, persistent HTTP clients) rather than synchronous request/response APIs.
- Designing **safe AI agents** using LangGraph interrupts, capability-scoped tool registries, path sandboxing, circuit breakers, and explicit token/output budgets.
- Debugging complex full-stack interactions systematically across browser Web Audio, OAuth 2.0 popups, STT phonetics, provider quotas, and OS environment precedence.

### 6.2 Conclusion
The Real-Time Multimodal Cascade Voice Agent achieves a complete, stable, localhost-deployable conversational AI system combining live speech recognition, RAG document grounding, external web and Google Workspace tool automation, human-in-the-loop safety confirmations, and streaming voice synthesis—validated by `145` passing automated tests and live browser demonstrations.

### 6.3 Future Scope and Enhancements
1. **Telephony Reactivation (`telephony` Group):** Upgrade Twilio account (or integrate an Android ADB/WhatsApp bridge) and add `"telephony"` back into `TOOL_GROUPS` to enable live custom SMS and inline-TwiML voice calling.
2. **Cloud Deployment & Managed Persistence:** Deploy using the provided `infra/` Docker/Nginx stack behind HTTPS/WSS with managed Redis, PostgreSQL (`asyncpg`), and hardware AEC/WebRTC for full-duplex hands-free barge-in.
3. **Zero-Cost LLM Failover:** Wire automatic Groq (`429`) → Google Gemini (`LLM_PROVIDER=gemini`) or local Ollama (`LLM_PROVIDER=local`) runtime fallback in `backend/llm/providers.py`.

---

## REFERENCES
1. FastAPI Documentation — WebSockets, Lifespan Events & Dependency Architecture (`fastapi.tiangolo.com`)
2. LangGraph & LangChain Documentation — `StateGraph`, `ToolNode`, Checkpointers & Human-in-the-Loop `Command(resume=...)` (`langchain-ai.github.io/langgraph`)
3. Silero VAD Open-Source Voice Activity Detector (`github.com/snakers4/silero-vad`)
4. Deepgram API Documentation — Flux Live Streaming STT & Aura Linear16 TTS (`developers.deepgram.com`)
5. Groq API Documentation — Models, Rate Limits & `openai/gpt-oss-20b` Inference (`console.groq.com/docs`)
6. ElevenLabs Streaming Text-to-Speech API (`elevenlabs.io/docs`)
7. Google Workspace REST APIs & OAuth 2.0 — Gmail, Calendar (`conferenceDataVersion=1`), and People API (`developers.google.com/workspace`)
8. ChromaDB Documentation & Open-Meteo Forecast API (`docs.trychroma.com`, `open-meteo.com/en/docs`)

---

## APPENDIX A: SAMPLE CONFIGURATIONS, SCHEMAS, OR CODE

### A.1 Sample Environment Configuration (`.env.example` Excerpt, Non-Secret)
```env
HOST=0.0.0.0
PORT=8000
LLM_PROVIDER=groq
GROQ_MODEL=openai/gpt-oss-20b
TTS_PROVIDER=elevenlabs
TOOLS_ENABLED=true
TOOL_GROUPS=["safe", "web", "workspace", "google"]
CORE_TOOLS_ONLY=true
WORKSPACE_ROOTS=["demo_workspace"]
BARGE_IN_ENABLED=false
VAD_SPEECH_ONSET_FRAMES=7
AUDIO_SAMPLE_RATE=16000
WS_MAX_MESSAGE_BYTES=65536
```

### A.2 WebSocket Event Envelope (`backend/protocol/messages.py`)
```python
class EventEnvelope(ProtocolModel):
    type: str
    protocol_version: str = PROTOCOL_VERSION
    session_id: str = Field(min_length=1)
    turn_id: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)
    timestamp_ms: int = Field(default_factory=lambda: int(datetime.now(timezone.utc).timestamp() * 1000), ge=0)
    response_id: str | None = Field(default=None, min_length=1)
    generation_id: str | None = Field(default=None, min_length=1)
```

### A.3 Google Meet Event & Fuzzy Contact Match (`backend/tools/google_tools.py` Excerpt)
```python
if add_google_meet:
    params["conferenceDataVersion"] = "1"
    body["conferenceData"] = {
        "createRequest": {
            "requestId": f"meet-{uuid4().hex}",
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }
    }
```

---

## APPENDIX B: ADDITIONAL SCREENSHOTS OR LOGS

### B.1 Demo Server Startup & Google OAuth Flow Log
```text
Starting Real-Time Voice Agent Demo Server at http://127.0.0.1:8000 ...
INFO:     Started server process [1860]
INFO:     Silero VAD model preloaded successfully.
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
INFO:     127.0.0.1 - "GET /api/v1/capabilities HTTP/1.1" 200 OK
INFO:     127.0.0.1 - "GET /api/v1/oauth/google/callback?...&scope=...contacts.readonly..." 200 OK
INFO:     Connected to Deepgram Live STT (flux-general-multi) successfully.
INFO:     Pipeline Orchestrator started.
```

### B.2 Live Capabilities Snapshot & Final Test Verification
```text
TOOL_GROUPS= ['safe', 'web', 'workspace', 'google']
ACTIVE_COUNT= 16
TOOLS= ['calculate', 'get_current_time', 'workspace_list_files', 'workspace_search',
        'workspace_read_file', 'workspace_create_file', 'workspace_apply_patch',
        'web_search', 'web_fetch', 'get_weather', 'google_gmail_search',
        'google_gmail_read', 'google_calendar_list', 'google_contacts_search',
        'google_gmail_send', 'google_calendar_create']

> .\venv\Scripts\python.exe -m pytest -q
145 passed, 2 warnings in 26.86s
```

### B.3 Screenshot Insertion Checklist (For Final Print / Word Submission)
- `[Insert Figure 5.1: Main Web UI showing Connected State, 18/16 Active Tools Badge & Capabilities Strip]`
- `[Insert Figure 5.2: Live Web Search Citation Cards ([S1]..[Sn]) & Workspace Tool Status Panel]`
- `[Insert Figure 5.3: Accessible Tool Confirmation Modal for Gmail Send / Calendar Meeting]`
- `[Insert Figure 5.4: RAG Document Upload & Grounded Retrieval Telemetry]`
