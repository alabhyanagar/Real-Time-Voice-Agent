# First Release — Hosted Free-Tier Provider Decision

**Status:** Proposed implementation decision, 2026-11-16.

## Decision

Run the browser application as a limited private beta on hosted infrastructure.
Users access it through HTTPS; they never need to run the application, AI model,
or speech models on their own computer.

| Capability | Selected first-release approach | Why |
| --- | --- | --- |
| Application host | Google Cloud Run | Runs the existing containerized FastAPI service, provides HTTPS, supports WebSockets, and has a monthly free allowance. |
| Primary LLM | Groq free tier, existing `qwen/qwen3.8-27b` integration | Existing provider support and published free-tier rate limits make it suitable for a small beta. |
| Speech-to-text | Add a `faster-whisper` service hosted with the application stack | Removes dependency on a time-limited STT trial and keeps user audio within the deployment. |
| Text-to-speech | Add a maintained, licence-reviewed Piper-compatible hosted service | Avoids relying on a personal/non-commercial third-party TTS free tier. |
| Live web search | Brave Search API free monthly credit | Structured live web results, predictable quota, and a simple API key. |
| Web-page retrieval | Existing safe `web_fetch` | It fetches cited public pages after search; no provider key needed. |
| User accounts and durable data | Supabase Auth + Postgres free tier | Provides hosted authentication and Postgres for a small beta. |
| Session/cancellation state | Upstash Redis free tier, subject to final account-limit check | Replaces a persistent in-container Redis requirement. |
| User document retrieval | Supabase Storage plus the existing retrieval layer | Keeps uploaded documents outside disposable containers. |
| Google tools | Google OAuth + Gmail/Calendar APIs | Uses each user's Google authorization; the APIs do not require a paid API key for the intended beta usage. |

## Why this is a hosted release

Cloud Run exposes an HTTPS endpoint and supports WebSockets. WebSocket sessions
are billed as active instance time and are limited by request timeouts, so the
browser reconnect logic remains required. Cloud Run includes a free monthly
allowance, but using any hosted free tier requires billing-account setup and
strict beta limits to prevent charges. [Cloud Run WebSocket behavior](https://docs.cloud.google.com/run/docs/triggering/websockets), [Cloud Run free-tier limits](https://docs.cloud.google.com/free/docs/free-cloud-features)

The selected architecture uses open-source STT/TTS models in cloud containers.
They run on project infrastructure, not on a visitor's device. This preserves
the no-paid-API objective while avoiding a short-lived trial credit as the core
speech dependency.

## Provider constraints that define the beta

- Groq rate limits apply at the organization level. The published limits for
  the current Qwen model are enough for controlled testing but are not a
  capacity commitment. The application must rate-limit users and return a clear
  retry message when the provider returns 429. [Groq rate limits](https://console.groq.com/docs/rate-limits)
- Brave provides recurring free monthly credits, currently described as about
  1,000 Search-plan queries, but requires a payment-method verification even
  when its prepay amount is set to zero. The beta must enforce a lower project
  search quota and attribute Brave as required by its plan. [Brave Search API
  credit policy](https://api-dashboard.search.brave.com/documentation/resources/help-feedback), [Brave pricing](https://api-dashboard.search.brave.com/documentation/pricing)
- Supabase's free plan includes hosted Postgres, authentication, and storage,
  but a project may pause after inactivity and has no automatic backups. It is
  appropriate for a private beta, not a final durable production operation.
  [Supabase free-plan limits](https://supabase.com/pricing)
- Deepgram's current $200 credit is a sign-up credit, not the long-term speech
  service for the no-cost release. [Deepgram getting started](https://developers.deepgram.com/guides/fundamentals/make-your-first-api-request)
- ElevenLabs offers a free API plan, but the free plan is personal,
  non-commercial, requires attribution, and provides roughly 10 minutes of
  audio monthly. It is useful as a development fallback, not the selected
  product TTS service. [ElevenLabs free-plan terms](https://elevenlabs.io/text-to-speech)
- Gemini has a free tier, but its documentation says free-tier prompts and
  responses may be used to improve Google products. It is not selected for
  conversations that might include email or calendar content. [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing)

## Exact accounts, IDs, URLs, and keys to create

Create these after the implementation work is ready to receive them. Never put
their values in Git or paste them into chat.

| Account/configuration | Collect | Project setting or location |
| --- | --- | --- |
| Google Cloud project | Project ID, billing account, Cloud Run service URL, deployment service account | Deployment configuration; `ALLOWED_ORIGINS` and Google OAuth registration |
| Cloud Run | HTTPS service URL such as `https://voice-agent-<id>.run.app` | Browser API and WebSocket base URL |
| Groq project | Project-specific API key | `GROQ_API_KEY` |
| Brave Search | API key and selected Search plan usage cap | `WEB_SEARCH_API_KEY`; adapter change needed because Brave uses `X-Subscription-Token`, not the existing bearer header |
| Supabase project | Project URL, database connection string, anon key, service-role key | `POSTGRES_DSN`; auth/storage integration settings to be added; service-role key stays server-only |
| Upstash Redis | TLS Redis URL and token if the selected client needs it | `REDIS_URL` or an adapter-specific server-only setting |
| Google OAuth consent configuration | Google Cloud project ID, OAuth client ID, client secret, support email, privacy-policy URL | `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` |
| Google OAuth web-client registration | Authorized origin: `https://<app-host>`; redirect: `https://<app-host>/api/v1/oauth/google/callback` | `GOOGLE_OAUTH_REDIRECT_URI` |
| Application security | Random JWT signing secret; Fernet encryption key | `JWT_SECRET`, `GOOGLE_OAUTH_ENCRYPTION_KEY` |
| Persistent retrieval storage | Chosen Supabase Storage bucket name and RAG metadata schema | New RAG storage settings; replaces disposable local path in hosted mode |

## Required implementation work before any account connection

1. Stabilize and verify the uncommitted WebSocket/audio changes.
2. Add application-level daily and monthly quotas for voice minutes, LLM turns,
   web searches, document storage, and concurrent sessions. Provider quotas
   alone are not a cost-control mechanism.
3. Add a hosted `faster-whisper` STT service with streaming-compatible turn
   output, cancellation, and a CPU benchmark.
4. Select a maintained Piper-compatible TTS implementation after licence review,
   then add its streaming audio adapter and benchmark it.
5. Extend the web-search adapter with a provider-specific request-header
   strategy or a small server-side proxy so Brave can be used without exposing
   its key to the browser.
6. Add Supabase authentication to the browser and validate its JWTs in FastAPI.
7. Replace the production SQLite Google-token store with a protected Postgres
   table before enabling OAuth for beta users.
8. Add a public privacy policy and a minimal support/contact page before
   registering the production Google consent screen.
9. Deploy the app in staging, then validate voice, web search, OAuth, tool
   confirmation, reconnects, and quota exhaustion against real accounts.

## Release guardrails

- Keep `TOOLS_ENABLED=false` until each live tool has passed staging tests.
- Enable Google write scopes only after read flows and confirmation UI pass.
- Enforce a beta allow-list of users until Cloud Run, Groq, Brave, and storage
  usage is observed for at least one full quota cycle.
- When a quota is reached, stop the affected action cleanly; never fall back to
  a paid plan or chargeable API configuration automatically.
