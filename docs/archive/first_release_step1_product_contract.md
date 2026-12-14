# First Release — Step 1 Product Contract

**Status:** Completed on 2026-11-16 as the active planning boundary.

## 1. Release definition

The first release is a hosted, browser-based voice assistant. Users visit a
public HTTPS URL; they do not install or run the application on their own
computer. A user can speak naturally, receive a spoken answer, ask questions
about current public information, view the sources used, and connect their own
Google account for explicitly approved actions.

### Included user journeys

1. A signed-in user opens the web app, permits microphone access, speaks, and
   receives streamed captions plus spoken responses.
2. A user asks a time-sensitive question. The assistant searches the public
   web, fetches approved public pages, and presents answer sources.
3. A user connects a Google account, asks to find calendar availability or
   search email, and receives the result only from that user's account.
4. A user asks the assistant to prepare or perform a write action. The app
   presents an exact preview and requires a separate confirmation before it
   creates a calendar event or sends an email.
5. A user can disconnect Google and delete their conversation data.

### Explicit first-release exclusions

- Android and desktop distribution.
- Microsoft, Twilio, ESP32, MERN, Drive write operations, arbitrary command
  execution, inbound calling, recordings, and proactive actions.
- Unattended or autonomous external actions.
- A public multi-region service with guaranteed uptime.

## 2. Cost and deployment policy

The release must stay within free tiers and use open-source components whenever
that is practical. It is hosted by the project on free-tier infrastructure;
users only need a browser and internet connection. A public domain, continuous
compute, bandwidth, and provider quotas are constrained by each service's free
tier, so the first launch is a limited private beta with explicit usage limits.
The deployment must be portable to paid infrastructure if a free tier changes
or the beta exceeds its limits.

The launch stack uses open-source services and free Google OAuth access:

| Function | Decision | Cost/credential policy |
| --- | --- | --- |
| API and web app | Existing FastAPI and static browser client | Open source; no key |
| LLM | Free-tier cloud model API, selected after quota/latency validation | Provider API key; no paid plan |
| Speech recognition | Free-tier streaming STT API, with local `faster-whisper` fallback adapter later | Provider API key; no paid plan |
| Speech synthesis | Free-tier streaming TTS API, with maintained local fallback adapter later | Provider API key; no paid plan |
| Voice activity detection | Existing Silero VAD | Local model; no key |
| Live web search | Free-tier search API or SearXNG hosted alongside the app | Provider/proxy credential only if required |
| Web-page retrieval | Existing safe `web_fetch` implementation | Public internet; no key |
| Conversation memory | Redis and PostgreSQL | Self-hosted; no key |
| Document retrieval | ChromaDB/JSON fallback | Self-hosted; no key |
| Google account tools | Google OAuth and Google Workspace APIs | Google client ID/secret; no paid API key |

The detailed selection, constraints, required accounts, and follow-up code work
are recorded in [`first_release_provider_hosting_decision.md`](first_release_provider_hosting_decision.md).

SearXNG has documented container and script-based installation paths and can
provide the self-hosted search endpoint. Its server secret must be set even for
a minimal installation. [SearXNG installation documentation](https://docs.searxng.org/admin/installation)

`faster-whisper` supports local CPU INT8 and CUDA inference; Step 3 must
benchmark the chosen model and hardware against the voice latency target.
[faster-whisper reference](https://github.com/SYSTRAN/faster-whisper)

The original Rhasspy Piper repository is archived. Before implementation, use
a currently maintained compatible distribution only after documenting its
licence, maintained source, model licence, and Windows/Linux installation.
This avoids introducing an abandoned dependency as a release foundation.

## 3. Product behavior and safety rules

- The assistant states when it searched the web and displays the sources it
  used.
- A web result is untrusted information. It cannot change system instructions,
  access private data, or trigger a tool without the user's direct request.
- Gmail and Calendar reads require the user to connect Google and grant only
  the scopes needed for the selected capability.
- Sending an email and creating, changing, or cancelling an event always
  require a preview and user confirmation in the active session.
- The application records a redacted audit entry for every external tool call.
- Users can disconnect Google, export their stored memory, and delete their
  stored memory.
- The application does not record raw microphone audio for the first release.
  Captions and conversation history follow the configured retention period.

## 4. First-release configuration inventory

No real secret belongs in the repository. Store these values in the deployment
secret store and place only placeholders in `.env` for local development.

### Required for every hosted deployment

| Setting | Value to supply | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | `production` | Enables production configuration checks. |
| `DEBUG` | `false` | Prevents debug mode in production. |
| `ALLOWED_ORIGINS` | Exact browser origin list | Blocks cross-origin WebSocket/API use. |
| `JWT_SECRET` | High-entropy secret | Signs application access tokens. |
| `JWT_ISSUER` | Application identifier | Identifies issued tokens. |
| `JWT_AUDIENCE` | Browser-client audience identifier | Restricts token recipients. |
| `GOOGLE_OAUTH_ENCRYPTION_KEY` | Fernet key | Encrypts stored Google refresh tokens. |
| `REDIS_URL` | Private Redis URL | Conversation windows and cancellation state. |
| `POSTGRES_DSN` | Private PostgreSQL connection string | Durable user, audit, and application data. |
| `CHROMA_PATH` | Persistent local volume path | User document retrieval storage. |
| `MEMORY_REDIS_REQUIRED` | `true` | Requires durable session memory on startup. |
| `REQUIRE_EXTERNAL_SERVICES` | `true` after service health checks are ready | Prevents a partial launch. |
| `TOOLS_ENABLED` | `true` only after tool checks pass | Enables the approved first-release tools. |
| `WEB_USER_AGENT` | Product name/version/contact URL | Identifies outbound web requests. |

### Required AI and speech-provider settings

| Setting | First-release value | Secret? | Notes |
| --- | --- | --- | --- |
| `LLM_PROVIDER` | Selected supported free-tier provider | No | Current choices are `groq`, `gemini`, `anthropic`, or `local`. |
| LLM provider key | `GROQ_API_KEY`, `GEMINI_API_KEY`, or `ANTHROPIC_API_KEY` | Yes | Supply only the key for the chosen provider. |
| `LLM_MODEL` | Selected supported low-latency model | No | Lock after quota and latency validation. |
| `STT_PROVIDER` | `deepgram` initially | No | Existing streaming STT implementation. |
| `DEEPGRAM_API_KEY` | Free-tier provider key | Yes | Required for the existing STT implementation. |
| `TTS_PROVIDER` | `elevenlabs` or `deepgram` | No | Choose after free-tier validation. |
| `ELEVENLABS_API_KEY` or `DEEPGRAM_API_KEY` | Free-tier provider key | Yes | Required for the existing TTS implementation. |
| `ELEVENLABS_VOICE_ID` | Approved voice identifier | No | Needed only when ElevenLabs is selected. |
| `LLM_BASE_URL`, `LOCAL_LLM_API_KEY`, `LOCAL_STT_MODEL`, `LOCAL_TTS_MODEL_PATH` | Deferred fallback settings | As applicable | Used only if later local fallback work is approved. |

### Required for live web data

| Setting | Value to supply | Secret? | Notes |
| --- | --- | --- | --- |
| `WEB_SEARCH_ENDPOINT` | `https://search.<approved-host>/search` | No | Self-hosted SearXNG JSON endpoint. |
| `WEB_SEARCH_API_KEY` | Reverse-proxy bearer token, if search is not private-network only | Yes | The current client sends it as `Authorization: Bearer`. |
| `WEB_ALLOWED_DOMAINS` | Empty for general public search, or a reviewed allow-list | No | Use an allow-list if the deployment needs a curated search boundary. |
| `WEB_MAX_RESULTS` | `5` initially | No | Limits cost, latency, and prompt size. |
| `WEB_MAX_RESPONSE_BYTES` | `1000000` initially | No | Existing safety limit. |
| `WEB_FETCH_TIMEOUT_SECONDS` | `15` initially | No | Existing safety limit. |

### Required for Google Calendar and Gmail

| Setting or external registration | Value to supply | Secret? | Purpose |
| --- | --- | --- | --- |
| Google Cloud project | Project ID and enabled Gmail/Calendar APIs | No | Owns OAuth consent configuration. |
| OAuth consent screen | App name, support email, privacy-policy URL, authorized scopes | No | Tells users what the app requests. |
| OAuth web client | Client ID | No | Identifies the application to Google. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | OAuth web-client secret | Yes | Exchanges authorization codes and refreshes tokens. |
| `GOOGLE_OAUTH_REDIRECT_URI` | `https://<app-host>/api/v1/oauth/google/callback` | No | Must exactly match Google registration. |
| Authorized JavaScript origin | `https://<app-host>` | No | Required in Google OAuth configuration. |
| `GOOGLE_API_BASE_URL` | `https://www.googleapis.com` | No | Keep default. |
| `GOOGLE_TOKEN_DB_PATH` | Persistent protected database path | No | Local token-store path until PostgreSQL token storage is added. |

First release requests scopes only when needed: Gmail read, Gmail compose/send,
Calendar read/free-busy, and Calendar events. The Google consent screen must
describe each requested scope and the application must register its OAuth
client and redirect URI. [Google OAuth policies](https://developers.google.com/identity/protocols/oauth2/policies), [consent-screen guidance](https://developers.google.com/workspace/guides/configure-oauth-consent)

### Credentials deferred until the Step 2 provider decision

Create only the credentials for the provider combination selected in Step 2;
do not collect unused credentials:

- `GROQ_API_KEY`, `GEMINI_API_KEY`, or `ANTHROPIC_API_KEY` (one selected LLM).
- `DEEPGRAM_API_KEY` and/or `ELEVENLABS_API_KEY` plus
  `ELEVENLABS_VOICE_ID` (selected STT/TTS providers).

These are not required until a specific free-tier provider is selected. The
following are deferred because their features are out of scope:

- `MICROSOFT_OAUTH_CLIENT_ID`, `MICROSOFT_OAUTH_CLIENT_SECRET`, and Graph token
  settings.
- Twilio account ID, auth token, phone number, webhook URLs, and destination
  list.
- ESP32/MERN base URLs and API keys.
- LangSmith credentials/tracing configuration.

## 5. Work packages after Step 1

The product contract is complete. The following work is intentionally not
started during this Step 1 session:

1. Validate and commit the current audio/WebSocket stabilization changes.
2. Compare supported cloud providers' current free-tier quotas, latency, terms,
   and required payment verification; select one LLM, one STT, one TTS, one web
   search provider, and a free-tier host.
3. Provision only the selected free-tier accounts and store their credentials in
   the deployment secret store.
4. Add SearXNG only if the selected search API cannot meet the release needs;
   otherwise configure the selected search endpoint against the current web
   tool contract.
5. Build browser sign-in, Google connection settings, tool previews, and memory
   export/delete screens.
6. Move encrypted OAuth-token storage from a local SQLite file to production
   PostgreSQL before any shared-user deployment.
7. Deploy the hosted private beta stack, run real end-to-end tests, then enable
   Google and web tools one capability at a time.

## 6. Step 1 acceptance checklist

- [x] First-release audience and browser-only scope are defined.
- [x] Allowed and deferred tools are defined.
- [x] A hosted, free-tier/open-source architecture is selected.
- [x] Existing cloud-provider configuration requirements are recorded.
- [x] Required secrets, external IDs, URLs, and non-secret settings are listed.
- [x] Google OAuth registration and scope requirements are identified.
- [x] Live-web configuration and safety boundary are identified.
- [x] Next work starts at stabilization and free-tier provider selection; no
      provider credentials are created or stored in this repository during
      Step 1.
