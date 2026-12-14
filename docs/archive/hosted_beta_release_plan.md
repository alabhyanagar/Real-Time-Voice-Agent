# Hosted Private Beta Release Plan: Real-Time Voice Agent

**Role:** Principal Software Architect & Release Manager  
**Target:** Browser-only hosted private beta at a public HTTPS URL  
**Budget Policy:** Zero paid subscriptions; open-source infrastructure and free tiers only, with strict fail-closed usage caps and **no automatic paid fallbacks**  
**Repository Baseline:** `alabhyanagar/real-time-voice-agent` (latest commit `97cd126`, plus uncommitted stabilization changes documented in `docs/current_state_handoff.md`)

---

## 1. Current Repository Baseline: Implemented vs. To-Be-Built

Before designing the release phases, the table below separates what already exists in the codebase from what must be stabilized, replaced, or built for a multi-user hosted beta.

| Capability / Component | Already Implemented in Repo | Needs Stabilization, Replacement, or New Build |
| --- | --- | --- |
| **FastAPI & WebSocket Gateway** | `backend/main.py`, `backend/routers/websocket_router.py`, `/health`, `/livez`, `/readyz`, CORS via `ALLOWED_ORIGINS` | Uncommitted 20 ms PCM framing, `WS_RATE_LIMIT_PER_MINUTE=12000`, generation init before `ready`, barge-in VAD preservation, and `frontend/static/` routing are **untested and uncommitted**. `infra/Dockerfile` runs `--workers 2`, which splits in-memory state across processes. |
| **Browser Audio & UI** | `frontend/index.html`, `frontend/static/audio-worklet.js`, `audio-client.js`, `playback-queue.js`, `protocol.js`, `session-state.js`, `telemetry.js`, `app_modular.js` | `app_modular.js` uses blocking `window.confirm()` for tool approval. Missing: login/signup UI, Google Connect/Disconnect buttons, memory export/delete UI, privacy policy & support links, and quota-status banner. |
| **Auth & User Isolation** | `backend/core/security.py` validates symmetric HS256 `JWT_SECRET` (falls back to `anonymous:*` when unset in non-production) | No Supabase Auth integration (JWKS / asymmetric JWT verification), no beta allow-list enforcement, and no per-user quota middleware. |
| **LLM & LangGraph Agent** | `backend/providers/llm/groq_provider.py` (`qwen/qwen3.8-27b`), `backend/agent/`, `backend/llm/graph.py` with native LangGraph approval interrupts/resume | Needs per-user/global daily token & turn quota enforcement and clean 429/quota-exhaustion messaging without paid fallback. |
| **Speech (STT & TTS)** | `backend/services/stt_service.py` (Deepgram only), `backend/services/tts_service.py` (ElevenLabs + Deepgram), `backend/services/vad_service.py` (Silero VAD) | `config.py` restricts `STT_PROVIDER` to `"deepgram"`. No hosted `faster-whisper` STT adapter or maintained Piper-compatible TTS adapter exists yet. |
| **Live Web Search & Fetch** | `backend/tools/web_tools.py` (`web_search`, SSRF-safe `web_fetch`) | `web_search` currently sends `Authorization: Bearer {WEB_SEARCH_API_KEY}` and expects generic JSON (`format=json`); must be adapted for Brave Search (`X-Subscription-Token` header and Brave JSON schema) plus daily/monthly search caps. |
| **Google OAuth & Tools** | `backend/integrations/google_oauth.py` (PKCE, Fernet encryption, `SQLiteTokenStore`), `backend/routers/google_oauth_router.py` (`/start`, `/callback`, `/revoke`), `backend/tools/google_tools.py` | `OAuthStateStore` is process-local in-memory (breaks across Cloud Run instances/workers). `SQLiteTokenStore` writes to local `data/google_tokens.sqlite3` (ephemeral on Cloud Run). Must migrate to Postgres (`oauth_tokens` in `infra/migrations/001_initial_schema.sql`) and Redis-backed OAuth state. |
| **Memory & RAG** | `backend/memory/redis_window.py`, `backend/routers/memory_router.py` (`GET`, `DELETE`, `POST /forget`), `backend/memory/rag/` (ChromaDB + JSON fallback) | `ConnectionRateLimiter` (`backend/core/rate_limit.py`) is in-memory only. `CHROMA_PATH=data/chroma` is ephemeral on Cloud Run; RAG documents/embeddings must move to Supabase Storage + Postgres/pgvector (or ephemeral-disabled if RAG is deferred). |
| **Observability & Resilience** | `backend/observability/` (`TurnEventBus`, `TurnTracer`, `MetricsCollector`, `CostTracker`), `backend/routers/metrics_router.py`, `backend/core/circuit_breaker.py` | Needs `/api/v1/metrics*` protected behind admin auth, plus GCP Cloud Monitoring alerts and hard quota-cutoff hooks. |
| **Out-of-Scope Modules** | `desktop/`, `android/`, `microsoft_oauth_router.py`, `telephony_tools.py`, `integration_tools.py` (ESP32/MERN), `workspace_tools.py`, Drive write tools | Must be **explicitly disabled/unmounted** in beta production config (`TOOLS_ENABLED` scoped allow-list; out-of-scope routers unmounted or gated off). |

---

## 2. Recommended Hosted-Beta Architecture

End users interact exclusively via a standard web browser over HTTPS/WSS. All AI inference, speech processing, VAD, session memory, and tool execution run on project-hosted infrastructure.

### Topology Summary

1. **Browser Client (Public HTTPS):** Serves static modular JS/HTML from FastAPI (`frontend/static/`), authenticates users via Supabase Auth, captures 16 kHz mono PCM in 20 ms frames via `AudioWorklet`, and streams over `WSS /api/v1/ws/audio`.
2. **Primary Application Service (Google Cloud Run — `voice-api`):** Runs FastAPI + Silero VAD + LangGraph + `web_fetch` + Google Workspace API clients + quota/rate-limit middleware. Configured with `workers=1`, session affinity, 3600 s request timeout, and `max-instances` capped to stay within free-tier compute.
3. **Hosted Open-Source Speech Services (Cloud Run internal or sidecar/dedicated services):**
   - **STT Service (`faster-whisper`):** MIT-licensed CTranslate2 INT8 (`small` or `base.en` model) running on CPU, exposed over private/authenticated HTTP or gRPC to `voice-api`.
   - **TTS Service (Piper-compatible):** Maintained `OHF-Voice/piper1-gpl` (GPL-3.0-or-later — isolated as a separate microservice container so GPL copyleft does not infect the main FastAPI codebase) streaming synthesized PCM chunks back to `voice-api`.
4. **Managed Free-Tier Data & External APIs:**
   - **Supabase:** Auth (JWT/JWKS), Postgres (users, encrypted `oauth_tokens`, audit logs, quota counters, RAG metadata), and Storage (user-uploaded documents).
   - **Upstash Redis:** TLS Redis for bounded conversation windows, turn cancellation signals, distributed WebSocket/API rate limits, and OAuth PKCE state.
   - **Groq Cloud:** Free-tier LLM (`qwen/qwen3.8-27b`) with Zero Data Retention (ZDR) enabled in Data Controls.
   - **Brave Search API:** Live public web search via `X-Subscription-Token`, strictly capped below the $5/month free credit (~1,000 queries/month).
   - **Google OAuth & Gmail/Calendar APIs:** Per-user delegated OAuth2 with least-privilege scopes (`calendar.readonly`, `calendar.events`, `gmail.readonly`, `gmail.send` / `gmail.compose`), all writes confirmation-gated.

### Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["End-User Browser (HTTPS / WSS Only)"]
        UI["Modular Web UI\n(Auth, Mic, Captions, Confirm Modal, Privacy/Data Controls)"]
        AW["AudioWorklet\n16kHz Mono PCM (20ms frames)"]
        PQ["Playback Queue\n(Barge-in Flush)"]
    end

    subgraph GCP["Google Cloud Run (Hosted Backend)"]
        API["voice-api (FastAPI + Uvicorn, 1 worker)\nSilero VAD | SessionMgr | Quota Guard | LangGraph"]
        STT["stt-service (Private Cloud Run)\nfaster-whisper (CTranslate2 INT8 CPU, MIT)"]
        TTS["tts-service (Private Cloud Run)\nOHF-Voice/piper1-gpl (CPU, GPL-3.0 isolated)"]
    end

    subgraph Data["Managed Free-Tier State & Auth"]
        SUPA_AUTH["Supabase Auth\n(JWKS / User Identity)"]
        SUPA_DB["Supabase Postgres\n(Users, Encrypted OAuth Tokens, Audit, Quotas)"]
        SUPA_ST["Supabase Storage\n(User RAG Docs)"]
        REDIS["Upstash Redis (TLS)\n(Session Window, Cancel, Rate Limits, PKCE State)"]
    end

    subgraph External["External APIs (Server-Side Only)"]
        GROQ["Groq API (Free Tier, ZDR)\nqwen/qwen3.8-27b"]
        BRAVE["Brave Search API\n(X-Subscription-Token, $5/mo credit)"]
        WEB["Public Web\n(SSRF-safe web_fetch)"]
        GOOG["Google OAuth2 +\nGmail & Calendar APIs"]
    end

    UI <-->|"WSS /api/v1/ws/audio\nHTTPS /api/v1/*"| API
    AW -->|"20ms PCM"| UI
    UI -->|"PCM Out"| PQ

    API <-->|"Internal HTTP/IAM"| STT
    API <-->|"Internal HTTP/IAM"| TTS

    UI <-->|"Sign-in / JWT"| SUPA_AUTH
    API -->|"Verify JWT (JWKS)"| SUPA_AUTH
    API <-->|"asyncpg / RLS"| SUPA_DB
    API <-->|"Signed URLs / Objects"| SUPA_ST
    API <-->|"rediss://"| REDIS

    API <-->|"HTTPS (Bearer)"| GROQ
    API <-->|"HTTPS (X-Subscription-Token)"| BRAVE
    API -->|"HTTPS (Public Only)"| WEB
    API <-->|"OAuth2 + REST"| GOOG
```

---

## 3. Provider Comparison & Final Recommendation

All figures below are verified against official provider documentation. **No automatic paid fallback is permitted**; when any free-tier limit is reached, the system must fail closed with a clear user-facing message.

| Layer | Candidate Options | Official Free-Tier Limits & Quotas | Payment Verification Required? | Privacy & Licensing Impact | Final Recommendation & Fail-Closed Fallback |
| --- | --- | --- | --- | --- | --- |
| **App & Speech Hosting** | **Google Cloud Run** (Request-based vs. Instance-based) | [Cloud Run Pricing](https://cloud.google.com/run/pricing): Request-based free tier: **180,000 vCPU-s**, **360,000 GiB-s**, **2M requests/mo**, and **1 GiB/mo** North America outbound transfer. WebSockets supported up to **60-min timeout** ([Cloud Run WebSockets](https://docs.cloud.google.com/run/docs/triggering/websockets)). | **Yes.** GCP requires an active billing account (card on file) to deploy Cloud Run, even when usage stays within the free tier. No automatic hard spend cap exists natively. | Data stays in chosen GCP region (e.g., `us-central1` Tier 1). Artifact Registry & Cloud Build have separate smaller free tiers—prune old images. | **Recommend Cloud Run (Request-based billing, `min-instances=0`, `max-instances=2`).** *Fallback:* Manual scale-down or disable billing via GCP Budget Alert webhook; never auto-scale past cap. |
| **Primary LLM** | **Groq Free Tier** (`qwen/qwen3.8-27b`) vs. Gemini Free Tier | [Groq Rate Limits](https://console.groq.com/docs/rate-limits): `qwen/qwen3.8-27b` = **30 RPM**, **1,000 RPD**, **8,000 TPM**, **200,000 TPD** (org-wide). Gemini free tier trains on prompts/responses per [Gemini Pricing](https://ai.google.dev/gemini-api/docs/pricing). | **No** credit card required for Groq free tier. | [Groq Data Controls](https://console.groq.com/docs/your-data): Inference inputs/outputs are **not retained by default** (up to 30 days only for abuse/reliability logs), and **Zero Data Retention (ZDR)** can be toggled on globally in Data Controls. | **Recommend Groq (`qwen/qwen3.8-27b`) with ZDR enabled.** *Fallback:* Return HTTP/WS 429 "Daily beta LLM capacity reached, try again later"; optional **local** LLM only for developer local testing, never auto-billed cloud. |
| **Speech-to-Text (STT)** | **Hosted `faster-whisper`** (`small-int8` CPU) vs. Deepgram vs. Groq Whisper | `faster-whisper` has **no API quota** (bounded only by Cloud Run vCPU/GiB-s). Deepgram's $200 is a one-time signup credit, not a recurring free tier. Groq `whisper-large-v3-turbo` allows 20 RPM / 7,200 audio-sec/hr / 28,800 audio-sec/day ([Groq Rate Limits](https://console.groq.com/docs/rate-limits)). | **No** for `faster-whisper` itself (uses GCP Cloud Run quota). | [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) is **MIT-licensed**. Audio never leaves project Cloud Run VPC/project. Needs ~2 GB RAM for `small-int8` on CPU. | **Recommend hosted `faster-whisper` (`small-int8` or `base.en`) on private Cloud Run.** *Fallback:* Disable voice input cleanly and offer text input if STT service is unavailable or Cloud Run CPU budget nears limit. |
| **Text-to-Speech (TTS)** | **Hosted `OHF-Voice/piper1-gpl`** vs. ElevenLabs vs. Deepgram | Piper has **no API quota** (runs on Cloud Run CPU, ~512 MB–1 GB RAM). ElevenLabs free tier is ~10 min/mo, non-commercial only, requires attribution. | **No** for Piper itself (uses GCP Cloud Run quota). | **Critical License Change:** Original `rhasspy/piper` (MIT) was archived Oct 6, 2025. Maintained successor [OHF-Voice/piper1-gpl](https://github.com/OHF-voice/piper1-gpl) is **GPL-3.0-or-later**. Must run as an **isolated container/microservice** (separate process over HTTP) so GPL does not affect `voice-api`. | **Recommend isolated `piper1-gpl` microservice on private Cloud Run.** *Fallback:* Text-only caption response in browser if TTS service is degraded or over quota (no paid ElevenLabs fallback). |
| **Live Web Search** | **Brave Search API** vs. Self-hosted SearXNG | [Brave Search API](https://brave.com/search/api/): **$5/month free credit** (~1,000 Search requests/mo at $5/1,000; 50 RPS). Prepaid model: service stops when credit hits $0 unless auto-reload is enabled ([Brave Quickstart](https://api-dashboard.search.brave.com/documentation/quickstart)). | **Yes.** Brave requires a credit card on file to activate a plan (for abuse prevention), even when using only the $5/mo free credit. | Search queries sent to Brave; results must not be stored/trained on without storage rights. Requires `X-Subscription-Token` header and Brave attribution in UI. | **Recommend Brave Search API** with auto-reload **OFF** and hard app cap of 800 queries/month (200-query safety buffer). *Fallback:* Self-hosted SearXNG (adds container RAM) or clean "Web search quota reached" message. |
| **Auth, DB & Storage** | **Supabase Free Plan** | [Supabase Pricing](https://supabase.com/pricing): **50,000 MAUs**, **500 MB** Postgres DB, **5 GB** egress, **1 GB** File Storage (50 MB max upload). **Pauses after 7 days of inactivity**; no automatic backups. | **No** credit card required for Supabase Free Plan. | Hosted Postgres with Row-Level Security (RLS) for strict per-user isolation. Fernet-encrypt Google OAuth tokens at app layer before storing. | **Recommend Supabase Free Plan.** *Fallback:* Keep-alive health check from staging/monitoring prevents 7-day pause during active beta; manual `pg_dump` weekly backup. |
| **Session & Rate-Limit Cache** | **Upstash Redis Free Tier** | [Upstash Billing](https://upstash.com/docs/redis/overall/billing): **500,000 commands/month**, **250 MB** data, **10 GB** bandwidth, **10,000 commands/s**, 1 database. **Do not add a payment method** (adding a card converts free DBs to paid PAYG). | **No** credit card required (and **must not** be added). | TLS (`rediss://`) in transit; store only hashed user/session keys, bounded 15-turn windows, and short-lived PKCE state (TTL 600 s). | **Recommend Upstash Redis Free Tier.** *Fallback:* If 500K commands/mo nears exhaustion, degrade non-essential caching and reject new sessions cleanly with 429. |

---

## 4. Dependency-Ordered Release Plan

### Phase 0 — Baseline Stabilization & Scope Pruning

* **Tasks:**
  1. Audit and validate all uncommitted local changes (`20 ms` audio frames, `WS_RATE_LIMIT_PER_MINUTE=12000`, generation ID handling, barge-in VAD state preservation, `frontend/static/` routing).
  2. Run full `pytest` suite, `compileall`, and `node --check` on `frontend/static/*.js`; refresh `docs/current_state_handoff.md` and commit clean baseline.
  3. Gate off out-of-scope modules for beta builds: unmount or feature-flag `microsoft_oauth_router`, `telephony_tools`, `integration_tools` (ESP32/MERN), `workspace_tools`, and Drive write tools; keep `TOOLS_ENABLED=false` by default until Phase 5.
  4. Update `infra/Dockerfile` to `--workers 1` (preventing split-brain in-memory session/VAD state per container) and add a `requirements-beta.txt` excluding unused heavy/incompatible deps.
* **Expected Files / Components:** `backend/main.py`, `backend/core/config.py`, `infra/Dockerfile`, `frontend/static/*`, `docs/current_state_handoff.md`, `tests/test_websocket_contract.py`, `tests/test_session_audio.py`.
* **External Setup:** None.
* **Tests:** `pytest -q`, `node --check frontend/static/*.js`, local Docker build & `/livez` + `/readyz` smoke test.
* **Acceptance Criteria:** 100% of unit/contract tests pass on clean git working tree; single-worker container boots and serves modular UI at `/`.
* **Risks:** Uncommitted WebSocket/barge-in changes may regress existing `test_end_to_end.py` or `test_websocket_contract.py` tests.
* **Rollback:** `git stash` / `git revert` individual stabilization hunks while preserving `97cd126`.
* **Cost Controls:** Local execution only ($0).

### Phase 1 — Auth, Multi-Tenant Persistence & Data Lifecycle

* **Tasks:**
  1. Integrate Supabase Auth in the browser (`frontend/index.html`, `frontend/static/auth.js`) and validate Supabase JWTs (JWKS / `JWT_ISSUER` / `JWT_AUDIENCE`) in `backend/core/security.py`, removing anonymous fallback in `ENVIRONMENT=production`.
  2. Enforce a beta user allow-list (`BETA_ALLOWED_EMAILS` or `users.is_beta_approved` in Postgres) on WebSocket and HTTP endpoints.
  3. Replace `SQLiteTokenStore` and in-memory `OAuthStateStore` in `backend/integrations/google_oauth.py` with Postgres-backed `oauth_tokens` (using `infra/migrations/001_initial_schema.sql` + Fernet encryption) and Upstash Redis-backed PKCE state (`TTL=600s`).
  4. Migrate `ConnectionRateLimiter` (`backend/core/rate_limit.py`) to Upstash Redis and add user data export (`GET /api/v1/account/export`), full account/memory/token deletion (`DELETE /api/v1/account`), and UI controls.
  5. Move RAG document storage from local `CHROMA_PATH` to Supabase Storage + Postgres metadata (or feature-flag RAG off for initial beta if 500 MB DB / CPU budget is tight).
* **Expected Files / Components:** `backend/core/security.py`, `backend/core/rate_limit.py`, `backend/integrations/google_oauth.py`, `backend/routers/memory_router.py`, new `backend/routers/account_router.py`, `infra/migrations/002_beta_quotas_and_rls.sql`, `frontend/static/auth.js`.
* **External Setup:** Create Supabase Free project, run SQL migrations, enable RLS policies, create private Storage bucket; create Upstash Redis Free database (no card).
* **Tests:** Multi-user isolation tests (User A cannot read/delete User B's memory, RAG docs, or OAuth tokens), JWT expiration/invalid-signature rejection, Redis rate-limit unit tests.
* **Acceptance Criteria:** Unauthenticated requests return 401 in production mode; non-allow-listed users return 403; export returns JSON of user data; delete purges Postgres rows, Redis keys, and Storage objects.
* **Risks:** Upstash 500K commands/month limit if heartbeats or per-frame audio checks hit Redis. *Mitigation:* Rate-limit per-frame audio in-process, and only hit Redis on WS connect/disconnect, turn start/end, and quota checks.
* **Rollback:** Keep `MEMORY_REDIS_REQUIRED=false` in staging until Upstash connectivity is verified; revert to local test DB in dev.
* **Cost Controls:** Stay on Supabase Free (500 MB DB, 1 GB Storage) and Upstash Free (no payment method attached).

### Phase 2 — Hosted Open-Source Speech Services (STT & TTS)

* **Tasks:**
  1. Build `stt-service` container wrapping `faster-whisper` (`small-int8` or `base.en` CPU) with a streaming-compatible `/transcribe` endpoint, healthcheck, and cancellation support.
  2. Build `tts-service` container wrapping `OHF-Voice/piper1-gpl` (isolated GPL-3.0-or-later microservice) with a streaming `/synthesize` endpoint returning 16 kHz PCM chunks.
  3. Add `FasterWhisperSTTProvider` (`backend/providers/stt/faster_whisper_provider.py`) and `PiperTTSProvider` (`backend/providers/tts/piper_provider.py`), and extend `STT_PROVIDER` / `TTS_PROVIDER` in `backend/core/config.py`.
  4. Benchmark CPU cold-start, memory footprint, and end-to-end TTFA (Time-to-First-Audio) on Cloud Run CPU tiers (`2 vCPU / 2–4 GiB`).
* **Expected Files / Components:** `services/stt_faster_whisper/` (`Dockerfile`, `app.py`), `services/tts_piper/` (`Dockerfile`, `app.py`), `backend/providers/stt/faster_whisper_provider.py`, `backend/providers/tts/piper_provider.py`, `backend/services/stt_service.py`, `backend/services/tts_service.py`, `backend/core/config.py`.
* **External Setup:** Deploy `stt-service` and `tts-service` to Cloud Run with `--no-allow-unauthenticated` (service-to-service IAM invoker only).
* **Tests:** Audio round-trip integration test, barge-in mid-TTS cancellation test, circuit-breaker trip test when STT/TTS times out.
* **Acceptance Criteria:** End-to-end voice turn completes on hosted Cloud Run CPU within acceptable beta latency (<2.5 s TTFA warm); Piper GPL code remains strictly isolated in its own container; no Deepgram/ElevenLabs keys required.
* **Risks:** Cloud Run cold starts (5–15 s for loading Whisper weights) and high GiB-seconds consumption if `stt-service` uses 4 GiB RAM continuously.
* **Rollback:** `STT_PROVIDER` / `TTS_PROVIDER` config switch; if CPU speech exceeds free-tier GiB-s, fall back to text-only mode in browser rather than paid APIs.
* **Cost Controls:** Set `min-instances=0`, `max-instances=1` on `stt-service` and `tts-service`; pre-bake model weights into container image (no runtime HuggingFace downloads); enforce max utterance duration (e.g., 30 s) and max TTS character length (e.g., 800 chars/turn).

### Phase 3 — Brave Search Adapter & Live Web Grounding

* **Tasks:**
  1. Refactor `backend/tools/web_tools.py` (`web_search`) to support `WEB_SEARCH_PROVIDER=brave`, sending `X-Subscription-Token: {WEB_SEARCH_API_KEY}` instead of `Authorization: Bearer`, mapping Brave's `web.results` response (`title`, `url`, `description`, `page_age`) into the existing normalized tool schema.
  2. Enforce Brave attribution and visible clickable source cards in `frontend/static/app_modular.js` (`citation-log`), plus prompt-injection boundary markers on `web_fetch` outputs.
  3. Add global monthly counter (cap: 800/month) and per-user daily counter (cap: 15/day) in Redis/Postgres before calling Brave.
* **Expected Files / Components:** `backend/tools/web_tools.py`, `backend/core/config.py`, `frontend/static/app_modular.js`, `tests/test_web_tools.py`.
* **External Setup:** Create Brave Search API account, subscribe to Search plan ($5/mo free credit), **disable auto-reload**, set dashboard usage limit to $5/mo, store `WEB_SEARCH_API_KEY` in GCP Secret Manager.
* **Tests:** Mocked Brave HTTP tests verifying `X-Subscription-Token` header, 429 handling, SSRF rejection on `web_fetch`, and quota-cap blocking at query 801.
* **Acceptance Criteria:** Spoken/text web queries return live results with clickable source URLs in UI; requests stop cleanly at the 800/month cap with zero overage charges.
* **Risks:** Brave requires a credit card for plan activation; accidental auto-reload or unthrottled loops could incur $5/1,000 queries.
* **Rollback:** Set `WEB_SEARCH_ENABLED=false` or `TOOLS_ENABLED=false` via Cloud Run env var update.
* **Cost Controls:** Global hard cap of 800 queries/month in app + Brave dashboard spend limit set to $5.00 + auto-reload OFF.

### Phase 4 — Google OAuth Production Hardening & Confirmation UX

* **Tasks:**
  1. Replace blocking `window.confirm()` in `frontend/static/app_modular.js` with a non-blocking, accessible in-app confirmation modal displaying exact action details (recipients, subject, body preview / event title, start/end time, attendees) with Approve / Reject buttons and keyboard/voice-safe handling.
  2. Add Google Account Connect, status badge (connected email + granted scopes), and Disconnect/Revoke UI calling `/api/v1/oauth/google/start` and `/api/v1/oauth/google/revoke`.
  3. Restrict registered Google tools in beta to: `gmail_search`, `gmail_read`, `gmail_send` (confirmation-gated), `calendar_list_events`, `calendar_free_busy`, `calendar_create_event` / `calendar_update_event` (confirmation-gated).
  4. Add static `/privacy` and `/support` pages hosted on the same Cloud Run origin.
* **Expected Files / Components:** `frontend/index.html`, `frontend/static/app_modular.js`, `frontend/privacy.html`, `frontend/support.html`, `backend/main.py`, `backend/tools/google_tools.py`, `backend/routers/google_oauth_router.py`.
* **External Setup:** Configure Google Cloud OAuth Consent Screen (Testing mode, <=100 test users for private beta), register exact `https://<app-host>` origin and `https://<app-host>/api/v1/oauth/google/callback` redirect URI.
* **Tests:** End-to-end OAuth PKCE flow in staging, token refresh-on-expiry test, confirmation reject/accept audit-log verification, disconnect/revoke verification.
* **Acceptance Criteria:** Write actions never execute without explicit UI confirmation; rejecting logs an audited rejection; disconnecting revokes Google token and deletes encrypted row in Postgres.
* **Risks:** Google OAuth Testing mode expires refresh tokens after 7 days ([Restricted Scope Verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification)); users will need to re-consent weekly unless full verification + CASA assessment is completed.
* **Rollback:** Disable Google write scopes first (read-only mode), or set `TOOLS_ENABLED=false`.
* **Cost Controls:** Gmail/Calendar APIs have generous free daily quotas; enforce per-user rate limit (e.g., 30 Google API calls/hour).

### Phase 5 — Staging Validation, Quota Enforcement & Private Beta Launch

* **Tasks:**
  1. Deploy `voice-api`, `stt-service`, and `tts-service` to a `staging` Cloud Run environment with `ENVIRONMENT=production`, `DEBUG=false`, `REQUIRE_EXTERNAL_SERVICES=true`, and `TOOLS_ENABLED=false`.
  2. Enable tools incrementally in staging: Web Search -> Calendar/Gmail Read -> Calendar/Gmail Confirmed Writes.
  3. Run full staging verification (voice turn, barge-in, 60-min WS reconnect, quota exhaustion, OAuth consent/revoke, account export/delete).
  4. Promote to `production` Cloud Run service with beta allow-list (10–25 invited testers) and monitor for one full monthly quota cycle.
* **Expected Files / Components:** `infra/cloudrun-voice-api.yaml`, `infra/cloudrun-stt.yaml`, `infra/cloudrun-tts.yaml`, `.github/workflows/deploy-beta.yml` (optional CI/CD).
* **External Setup:** GCP Secret Manager secrets, GCP Billing Budget alerts ($1, $3, $5 thresholds), Cloud Monitoring uptime check on `/livez`.
* **Tests:** Staging smoke suite, load test (5–10 concurrent beta sessions), quota-exhaustion simulation.
* **Acceptance Criteria:** All staging checks green; GCP Billing shows $0.00 actual spend; all beta guardrails active.
* **Risks:** Cloud Run egress (>1 GiB/mo) or Artifact Registry storage (>0.5 GB) creeping above free tier.
* **Rollback:** Route traffic 100% back to prior Cloud Run revision (`gcloud run services update-traffic --to-revisions=...=100`), or set `max-instances=0` / disable service ingress.
* **Cost Controls:** `max-instances=2` on `voice-api`, `max-instances=1` on `stt-service`/`tts-service`, GCP Billing Alerts, and app-level hard quotas.

---

## 5. Complete Configuration Inventory

All secrets must be stored in **Google Cloud Secret Manager** and injected as environment variables into Cloud Run. Never commit real values to Git.

| Category | Variable / Resource Name | Existing in Repo? | Secret? | Beta Value / Format |
| --- | --- | --- | --- | --- |
| **Runtime & CORS** | `ENVIRONMENT`, `DEBUG` | Yes | No | `production`, `false` |
| | `ALLOWED_ORIGINS` | Yes | No | `["https://<app-host>"]` (exact Cloud Run or custom HTTPS origin; no `*`) |
| | `TOOLS_ENABLED` | Yes | No | `false` initially; `true` only after staging tool checks pass |
| | `BETA_ALLOWED_EMAILS` | **New** | No | Comma-separated allow-list or Postgres-backed flag |
| **Hosting & Service Accounts** | `GCP_PROJECT_ID`, `GCP_REGION` | **New** | No | e.g., `voice-agent-beta`, `us-central1` (Tier 1 pricing) |
| | `CLOUD_RUN_SA_VOICE_API` | **New** | No | Dedicated least-privilege SA (`secretmanager.secretAccessor`, `run.invoker` for STT/TTS) |
| | `CLOUD_RUN_SA_SPEECH` | **New** | No | Dedicated SA with no external internet/DB secrets |
| | `STT_SERVICE_URL`, `TTS_SERVICE_URL` | **New** | No | Internal/private Cloud Run URLs for `faster-whisper` and `piper1-gpl` |
| **Auth & Security** | `SUPABASE_URL`, `SUPABASE_ANON_KEY` | **New** | No | Public Supabase project URL & anon key (safe for browser) |
| | `SUPABASE_JWKS_URL` / `JWT_ISSUER` / `JWT_AUDIENCE` | Partial (`JWT_*`) | No | `https://<project>.supabase.co/auth/v1/.well-known/jwks.json`, `authenticated` |
| | `SUPABASE_SERVICE_ROLE_KEY` | **New** | **Yes** | Server-only admin key (for Storage/account deletion) |
| | `JWT_SECRET` | Yes | **Yes** | High-entropy 64-byte random hex (if internal session tokens remain) |
| | `GOOGLE_OAUTH_ENCRYPTION_KEY` | Yes | **Yes** | 32-byte URL-safe base64 Fernet key |
| **Database & Storage** | `POSTGRES_DSN` | Yes | **Yes** | `postgresql+asyncpg://postgres.<ref>:<pw>@aws-0-<region>.pooler.supabase.com:6543/postgres` (use Transaction/Session Pooler) |
| | `SUPABASE_STORAGE_BUCKET` | **New** | No | e.g., `beta-rag-documents` (private bucket) |
| **Redis** | `REDIS_URL` | Yes | **Yes** | `rediss://default:<token>@<endpoint>.upstash.io:6379` |
| | `MEMORY_REDIS_REQUIRED` | Yes | No | `true` |
| **LLM (Groq)** | `LLM_PROVIDER`, `LLM_MODEL` | Yes | No | `groq`, `qwen/qwen3.8-27b` |
| | `GROQ_API_KEY` | Yes | **Yes** | Project-scoped Groq API key (ZDR enabled in console) |
| **Speech** | `STT_PROVIDER`, `TTS_PROVIDER` | Yes (needs enum update) | No | `faster_whisper`, `piper` (remove/leave empty `DEEPGRAM_API_KEY`, `ELEVENLABS_API_KEY`) |
| **Web Search** | `WEB_SEARCH_PROVIDER` | **New** | No | `brave` |
| | `WEB_SEARCH_ENDPOINT` | Yes | No | `https://api.search.brave.com/res/v1/web/search` |
| | `WEB_SEARCH_API_KEY` | Yes | **Yes** | Brave Search API subscription token (sent via `X-Subscription-Token`) |
| | `WEB_MAX_RESULTS`, `WEB_USER_AGENT` | Yes | No | `5`, `RealTimeVoiceAgent-Beta/1.0 (+https://<app-host>/support)` |
| **Google OAuth** | `GOOGLE_OAUTH_CLIENT_ID` | Yes | No | Google Cloud OAuth 2.0 Web Client ID |
| | `GOOGLE_OAUTH_CLIENT_SECRET` | Yes | **Yes** | Google Cloud OAuth 2.0 Web Client Secret |
| | `GOOGLE_OAUTH_REDIRECT_URI` | Yes | No | `https://<app-host>/api/v1/oauth/google/callback` |
| | Authorized JS Origin (GCP Console) | External | No | `https://<app-host>` |

---

## 6. User Quota & Abuse-Prevention Plan

Free-tier provider limits are **shared across the entire application** (especially Groq's org-level 1,000 RPD / 200K TPD and Brave's ~1,000 queries/month). Application-level quotas must enforce strict fail-closed ceilings well below provider caps.

| Resource / Dimension | Per-User Beta Cap | Global App Cap (Monthly / Daily) | Enforcement Mechanism | Behavior When Exceeded |
| --- | --- | --- | --- | --- |
| **Beta Access** | Invited allow-list only (10–25 users) | Max 25 active beta accounts | Supabase Auth + `BETA_ALLOWED_EMAILS` / DB flag check on handshake | HTTP 403 "Private beta access required" |
| **WebSocket Connections** | Max **2** concurrent sessions/user | Max **10** concurrent sessions total | Upstash Redis atomic counter + Cloud Run `max-instances=2` | WS close 4029 "Too many active sessions" |
| **Voice / Speech Minutes** | **15 min/day**, **120 min/month** | **600 min/month** (keeps Cloud Run CPU/RAM inside free tier) | Turn-level audio-seconds accumulator in Postgres + Redis cache | Stop STT/TTS cleanly; switch session to text-only or end turn with notice |
| **LLM Turns & Tokens** | **40 turns/day**, **30K tokens/day** | **600 turns/day**, **150K tokens/day** (75% of Groq 200K TPD) | Pre-call Redis token/turn budget check + `MAX_TOOL_CALLS_PER_TURN=4` | Return spoken/text notice: "Daily beta limit reached; resets at 00:00 UTC" |
| **Brave Web Searches** | **10 searches/day**, **60/month** | **30/day**, **800/month** (80% of 1,000 free credit) | Redis/Postgres counter incremented before outbound HTTP call | Tool returns structured `quota_exceeded` message; LLM answers without search |
| **Google API Calls** | **30 reads/day**, **5 confirmed writes/day** | **500/day** | Tool executor rate limiter (`backend/tools/executor.py`) | Return clean refusal; never retry in a loop |
| **Document Storage (RAG)** | **10 MB/user**, max 5 files | **250 MB total** (25% of Supabase 1 GB Storage) | Pre-upload size check in `/api/v1/rag/documents` | HTTP 413 / 429 "Storage quota reached" |

---

## 7. Google OAuth Consent-Screen & Privacy-Policy Requirements

Because the beta accesses Gmail and Calendar APIs, Google classifies these as **Restricted** (Gmail) and **Sensitive/Restricted** (Calendar) scopes ([Google Restricted Scope Verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification)):

1. **Private Beta Path (Testing Mode — $0 Cost):**
   - Keep the OAuth Consent Screen Publishing Status set to **Testing** in Google Cloud Console.
   - Add up to **100 explicit test user Google accounts** (no Google App Verification or paid CASA Tier 2/3 security assessment required in Testing mode).
   - **Operational Caveat:** Testers see an *"App isn't verified"* warning screen, and **refresh tokens expire after 7 days**, requiring users to reconnect Google weekly.
2. **If Moving Beyond 100 Users / Production Publishing (Future):**
   - Requires **Brand Verification** (2–3 business days), **Sensitive/Restricted Scope Review** (including an unlisted YouTube demo video showing the OAuth grant and each scope in action), and an **annual third-party CASA security assessment** (which carries external assessor costs and is therefore **out of scope for the $0 private beta**).
3. **Mandatory Consent-Screen & Domain Artifacts (Even for Beta Hygiene):**
   - **Verified Domain:** Verify ownership of the app domain in Google Search Console (note: default `*.run.app` domains may not be verifiable in Search Console for production publishing; use a custom domain if graduating past Testing mode).
   - **Public Home Page (`/`):** Must be publicly accessible without login, clearly describe what the voice assistant does, and link to the Privacy Policy and Support page.
   - **Public Privacy Policy (`/privacy`) on the Same Domain:** Must disclose:
     - Exact Google data accessed (Gmail read/search/send, Calendar read/free-busy/events), how it is used, and that **raw microphone audio is not recorded or stored**.
     - Compliance with the **Google API Services User Data Policy**, including **Limited Use** requirements (no selling data, no ads, no human reading except with consent/security, no training generalized AI/ML models on Workspace data).
     - Retention periods, third-party processors (Groq with ZDR, Supabase, Upstash, Brave), and how users export/delete data or disconnect Google.
   - **Least-Privilege Scopes:** Request only `calendar.readonly`, `calendar.events`, `gmail.readonly`, and `gmail.send` (or `gmail.compose`). Do **not** request `https://mail.google.com/` full-access scope or Drive scopes.

---

## 8. Staging, Private-Beta, Monitoring, Incident-Response & Rollback Checklist

### Pre-Beta Staging Gate
- [ ] Clean git commit with `pytest`, `compileall`, and `node --check` passing.
- [ ] `ENVIRONMENT=production`, `DEBUG=false`, `MEMORY_REDIS_REQUIRED=true`, `REQUIRE_EXTERNAL_SERVICES=true`.
- [ ] `voice-api` (`workers=1`), `stt-service`, and `tts-service` deployed to staging Cloud Run; `/readyz` returns `200`.
- [ ] Real end-to-end test: Supabase login -> mic capture -> `faster-whisper` STT -> Groq LLM -> `piper1-gpl` TTS -> playback -> barge-in flush.
- [ ] Real tool tests: Brave search with visible citation card; Gmail/Calendar read; Calendar/Gmail write blocked until modal confirmation; reject logs audit entry.
- [ ] Data lifecycle test: Export JSON works; Disconnect Google revokes token & deletes DB row; Delete Account purges all user records.

### Monitoring & Cost-Alert Setup
- [ ] **GCP Billing Budgets:** Alerts at **$0.50, $1.00, $3.00, $5.00** (email + Pub/Sub notification).
- [ ] **Cloud Monitoring:** Uptime check on `https://<app-host>/livez` (5-min interval; also prevents cold-start surprises during active windows), plus alerts on 5xx rate > 2% and Cloud Run instance count hitting `max-instances`.
- [ ] **App Telemetry:** Protect `/api/v1/metrics*` behind admin JWT claim; track `TurnTracer` TTFA p95, `CostTracker` daily totals, Groq 429 count, and Brave monthly counter.
- [ ] **Supabase Keep-Alive:** Ensure staging/beta activity or a weekly lightweight `/readyz` DB ping prevents the 7-day free-tier project pause.

### Incident Response & Rollback
- [ ] **Provider 429 / Outage:** `backend/core/circuit_breaker.py` trips OPEN after consecutive failures; return clean user message (no paid fallback).
- [ ] **Quota / Abuse Spike:** Revoke offending user in Supabase Auth / remove from beta allow-list; flush active sessions in Upstash Redis.
- [ ] **Bad Release Rollback:** `gcloud run services update-traffic voice-api --to-revisions=<PREVIOUS_REV>=100` (completes in <30 s).
- [ ] **Emergency Kill-Switch (Cost Protection):** Set `TOOLS_ENABLED=false` or `gcloud run services update voice-api --max-instances=0` / remove `allUsers` IAM invoker to halt all external traffic immediately.

---

## 9. Owner Decisions Needed Before Implementation Begins

1. **Custom Domain vs. Default `*.run.app` URL:** Will the private beta use the free `https://<service>-<hash>.run.app` URL (sufficient for OAuth Testing mode with <=100 testers) or a custom domain you already own (needed later for Search Console verification)?
2. **GCP Billing Account & Brave Credit Card:** Are you comfortable attaching a payment method to GCP (for Cloud Run free tier) and Brave Search (with auto-reload OFF and a $5 dashboard cap) while relying on app-level hard caps and billing alerts to keep actual spend at $0?
3. **Beta Tester Count & Allow-List:** Who are the initial 10–25 beta testers (Google email addresses needed for both the app allow-list and the Google OAuth Testing user list)?
4. **RAG Scope for Beta v1:** Should document upload/RAG be included in Beta v1 (using Supabase Storage + Postgres/pgvector within the 500 MB DB limit), or deferred to Beta v1.1 to keep initial Cloud Run CPU/memory and DB footprint minimal?
5. **Cloud Run Region:** Confirm `us-central1` (Iowa, Tier 1 pricing, lowest latency to Groq/Upstash/Supabase US-East) or an EU/Asia Tier 1 region (e.g., `asia-south1` Mumbai) based on where your beta testers are located.
