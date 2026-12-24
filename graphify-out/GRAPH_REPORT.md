# Graph Report - Real-Time-Voice-Agent  (2026-12-14)

## Corpus Check
- 206 files · ~93,004 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 11 file(s) not represented in the graph (top: .xml 3, (none) 2, .properties 2)

## Summary
- 2615 nodes · 5124 edges · 139 communities (61 shown, 78 thin omitted)
- Extraction: 77% EXTRACTED · 23% INFERRED · 0% AMBIGUOUS · INFERRED: 1185 edges (avg confidence: 0.89)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- RAG System (Memory, Retrieval, Citations)
- LangGraph Agent (VoiceAgentGraph, Nodes, Routing)
- Memory System (Redis Window, Summarizer)
- Audio & Session Management
- Security & Authentication (JWT, WebSocket)
- Protocol & E2E Testing
- Configuration & LLM Providers
- Web Tools (Search, Fetch, Brave)
- Workspace Tools (CRUD, Git, Search)
- Electron Desktop App
- Google Workspace Tools (Calendar, Gmail, Drive)
- Tool Registry & Schemas
- Telephony Tools (Twilio, SMS, Calls)
- Observability Tracing (TurnTracer)
- Google Tools (Calendar, Gmail, Drive Functions)
- Frontend Modular App Components
- Android Protocol Models
- Integration Tools (Device, MERN, Sensor)
- Pipeline Orchestrator & Protocol
- Tool Foundation (Executor, Registry, Policies)
- Desktop Protocol (TypeScript)
- Cost Tracking
- Microsoft Graph Tools
- Protocol Messages & Client Contract
- LLM Graph & Tool Confirmation
- Main App & Health Endpoints
- Rate Limiting & WebSocket Protocol
- Configuration & OAuth (Google, Microsoft)
- Observability Events & Turn Event Bus
- STT Service (Deepgram)
- Android Voice Session ViewModel
- Demo Smoke Tests & LLM Service
- TTS Service (Deepgram, ElevenLabs)
- Microsoft Graph Service
- Observability Metrics (Counter, Histogram)
- Circuit Breaker
- Provider Fallbacks & Confirmation Tests
- Metrics Collector & Load Benchmarks
- Durable OAuth (Postgres, SQLite)
- LLM Graph & RAG Nodes
- Redis OAuth State Store
- Android MainActivity
- AGENTS.md & Requirements Sections
- Quota Manager
- Android Audio Engine
- VAD Service (Silero)
- Google OAuth Writes (Phase 8/9)
- Current State Handoff
- Desktop TSConfig
- First Release Decisions
- Android Audio Engine (Detailed)
- Audit & Executor
- Strategy Alignment Audit
- WebSocket Contract Tests
- Tool Policies & Schemas
- Docker Compose Volumes
- Docker Compose Voice API Service
- Docker Compose Deploy Resources
- Lifecycle & Quota Manager
- Microsoft OAuth Router
- Runtime Capabilities & LLM Service
- Internship Report Agent Context
- Static Routes Tests
- Docker Compose Health Checks
- Docker Compose Dependencies
- Docker Compose Postgres
- Workspace Mutations (Phase 5)
- Android ViewModel WebSocket
- Protocol Pipeline (Steps 2-4)
- Frontend Product Experience (Step 12)
- Project Context & README
- Workspace Search & Read (Phase 4)
- Frontend App Modular Connection
- Docker Compose Services
- Docker Compose ChromaDB
- Docker Compose Redis
- Phase 7 Google Workspace Read
- Phase 6 Web Tools
- Backend Requirements (ChromaDB, LangGraph)
- Frontend Session State
- Frontend Telemetry
- Docker Compose Postgres/Redis Depends
- Android Gradle Wrapper
- Frontend App Modular Rendering
- Frontend Audio Worklet
- Android Settings Gradle
- Backend Audio Init
- Circuit Breaker Reset
- Community 138

## God Nodes (most connected - your core abstractions)
1. `GoogleWorkspaceService` - 55 edges
2. `WorkspaceService` - 48 edges
3. `PipelineOrchestrator` - 47 edges
4. `ToolRegistry` - 38 edges
5. `OAuthError` - 37 edges
6. `audio_websocket_endpoint()` - 35 edges
7. `ToolExecutor` - 34 edges
8. `VoiceAgentGraph` - 32 edges
9. `WebService` - 31 edges
10. `WorkspaceToolError` - 31 edges

## Surprising Connections (you probably didn't know these)
- `ProviderFallbackTests` --uses--> `CircuitState`  [INFERRED]
  tests/test_provider_fallbacks.py → backend/core/circuit_breaker.py
- `DurableOAuthTests` --uses--> `OAuthError`  [INFERRED]
  tests/test_durable_oauth.py → backend/integrations/google_oauth.py
- `DurableOAuthTests` --uses--> `PostgresTokenStore`  [INFERRED]
  tests/test_durable_oauth.py → backend/integrations/google_oauth.py
- `_make_event()` --uses--> `TurnEventType`  [INFERRED]
  tests/test_observability.py → backend/observability/events.py
- `test_turn_event_bus_publish_delivers_to_subscriber()` --uses--> `TurnEventType`  [INFERRED]
  tests/test_observability.py → backend/observability/events.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **hyperedge:cascade_pipeline** — section:overview_active_stack@PROJECT_CONTEXT.md, section:system_architecture@docs/INTERNSHIP_REPORT.md, section:system_architecture_context@docs/INTERNSHIP_REPORT_AGENT_CONTEXT.txt [INFERRED 0.90]
- **hyperedge:state_machine** — section:state_management@AGENTS.md, section:data_flow_control@docs/INTERNSHIP_REPORT.md, section:system_architecture_context@docs/INTERNSHIP_REPORT_AGENT_CONTEXT.txt [INFERRED 0.90]
- **hyperedge:tool_phases** — phase:phase1_tool_foundation@docs/agreed_implementation_phases.md, phase:phase2_existing_safe_tools@docs/agreed_implementation_phases.md, phase:phase3_workspace_read@docs/agreed_implementation_phases.md, phase:phase4_workspace_mutation@docs/agreed_implementation_phases.md, phase:phase5_web_research@docs/agreed_implementation_phases.md, phase:phase6_google_calendar@docs/agreed_implementation_phases.md, phase:phase7_gmail_drive@docs/agreed_implementation_phases.md, phase:phase8_microsoft_graph@docs/agreed_implementation_phases.md, phase:phase9_iot_mern@docs/agreed_implementation_phases.md, phase:phase10_sms_phone@docs/agreed_implementation_phases.md [INFERRED 0.90]
- **hyperedge:active_tools** — section:tools_contracts@docs/INTERNSHIP_REPORT_AGENT_CONTEXT.txt, section:latest_state@docs/current_state_handoff.md [INFERRED 0.90]
- **hyperedge:requirements_py315** — file:requirements-python315.txt@backend/requirements-python315.txt, dependency:fastapi@backend/requirements-python315.txt, dependency:uvicorn@backend/requirements-python315.txt, dependency:websockets@backend/requirements-python315.txt, dependency:pydantic@backend/requirements-python315.txt, dependency:pydantic_settings@backend/requirements-python315.txt, dependency:python_dotenv@backend/requirements-python315.txt, dependency:httpx@backend/requirements-python315.txt, dependency:aiofiles@backend/requirements-python315.txt, dependency:numpy@backend/requirements-python315.txt, dependency:silero_vad@backend/requirements-python315.txt, dependency:torch@backend/requirements-python315.txt, dependency:groq@backend/requirements-python315.txt, dependency:deepgram_sdk@backend/requirements-python315.txt, dependency:langchain@backend/requirements-python315.txt, dependency:langchain_core@backend/requirements-python315.txt, dependency:langgraph@backend/requirements-python315.txt, dependency:langchain_groq@backend/requirements-python315.txt, dependency:langchain_anthropic@backend/requirements-python315.txt, dependency:langchain_google_genai@backend/requirements-python315.txt, dependency:langchain_openai@backend/requirements-python315.txt, dependency:redis@backend/requirements-python315.txt, dependency:sqlalchemy@backend/requirements-python315.txt, dependency:asyncpg@backend/requirements-python315.txt, dependency:langchain_text_splitters@backend/requirements-python315.txt, dependency:opentelemetry_api@backend/requirements-python315.txt, dependency:opentelemetry_sdk@backend/requirements-python315.txt, dependency:langsmith@backend/requirements-python315.txt, dependency:pyjwt@backend/requirements-python315.txt, dependency:pytest@backend/requirements-python315.txt, dependency:pytest_asyncio@backend/requirements-python315.txt, dependency:ruff@backend/requirements-python315.txt [INFERRED 0.90]
- **hyperedge:requirements_main** — file:requirements.txt@backend/requirements.txt, dependency:langgraph_pinned@backend/requirements.txt, dependency:chromadb@backend/requirements.txt, dependency:langchain_chroma@backend/requirements.txt, dependency:pytest_pinned@backend/requirements.txt, dependency:pytest_asyncio_pinned@backend/requirements.txt [INFERRED 0.90]
- **hyperedge:verification_evidence** — section:testing_strategy@docs/INTERNSHIP_REPORT.md, section:verification_metrics@docs/INTERNSHIP_REPORT_AGENT_CONTEXT.txt, section:verification_baseline@docs/current_state_handoff.md [INFERRED 0.90]
- **hyperedge:first_release_stack** — section:provider_decision@docs/first_release_provider_hosting_decision.md, section:cost_deployment_policy@docs/first_release_step1_product_contract.md, section:config_inventory@docs/first_release_step1_product_contract.md [INFERRED 0.90]
- **hyperedge:phase4_tools** — concept:Phase 4@docs/phase4_workspace_search_read.md, component:workspace_search@docs/phase4_workspace_search_read.md, component:workspace_read_file@docs/phase4_workspace_search_read.md [INFERRED]
- **hyperedge:phase5_tools** — concept:Phase 5@docs/phase5_workspace_mutations.md, component:workspace_preview_patch@docs/phase5_workspace_mutations.md, component:workspace_apply_patch@docs/phase5_workspace_mutations.md, component:workspace_create_file@docs/phase5_workspace_mutations.md, component:workspace_rename_file@docs/phase5_workspace_mutations.md, component:workspace_delete_file@docs/phase5_workspace_mutations.md [INFERRED]
- **hyperedge:phase6_tools** — concept:Phase 6@docs/phase6_web_tools.md, component:web_search@docs/phase6_web_tools.md, component:web_fetch@docs/phase6_web_tools.md [INFERRED]
- **hyperedge:phase7_tools** — concept:Phase 7@docs/phase7_google_workspace_read.md, component:google_gmail_search@docs/phase7_google_workspace_read.md, component:google_gmail_read@docs/phase7_google_workspace_read.md, component:google_calendar_list@docs/phase7_google_workspace_read.md, component:google_calendar_freebusy@docs/phase7_google_workspace_read.md [INFERRED]
- **hyperedge:phase8_tools** — concept:Phase 8@docs/phase8_google_oauth_writes.md, component:google_gmail_draft@docs/phase8_google_oauth_writes.md, component:google_gmail_send@docs/phase8_google_oauth_writes.md, component:google_calendar_create@docs/phase8_google_oauth_writes.md, component:google_calendar_update@docs/phase8_google_oauth_writes.md, component:google_calendar_cancel@docs/phase8_google_oauth_writes.md [INFERRED]
- **hyperedge:phase9_routes** — concept:Phase 9@docs/phase9_oauth_gateway_scope_context.md, endpoint:GET /api/v1/oauth/google/start@docs/phase9_oauth_gateway_scope_context.md, endpoint:GET /api/v1/oauth/google/callback@docs/phase9_oauth_gateway_scope_context.md, endpoint:POST /api/v1/oauth/google/revoke@docs/phase9_oauth_gateway_scope_context.md [INFERRED]
- **hyperedge:step10_components** — concept:Step 10@docs/step10_redis_memory.md, backend_memory_redis_window, backend_memory_summarizer, backend_memory_memory_policy [INFERRED]
- **hyperedge:step11_components** — concept:Step 11@docs/step11_rag.md, backend_memory_rag_ingestion, backend_memory_rag_retriever, backend_memory_rag_query_rewriter, backend_memory_rag_citations [INFERRED]
- **hyperedge:step12_modules** — concept:Step 12@docs/step12_frontend_product_experience.md, file:frontend/protocol.js@docs/step12_frontend_product_experience.md, file:frontend/session-state.js@docs/step12_frontend_product_experience.md, file:frontend/audio-client.js@docs/step12_frontend_product_experience.md, file:frontend/telemetry.js@docs/step12_frontend_product_experience.md, file:frontend/app_modular.js@docs/step12_frontend_product_experience.md [INFERRED]
- **hyperedge:step14_observability** — concept:Step 14@docs/step14_observability.md, backend_observability_events, backend_observability_tracing, backend_observability_metrics, backend_observability_cost_tracking, class:TurnEventBus@docs/step14_observability.md, class:TurnTracer@docs/step14_observability.md, class:MetricsCollector@docs/step14_observability.md, class:CostTracker@docs/step14_observability.md [INFERRED]
- **hyperedge:step15_services** — concept:Step 15@docs/step15_deployment.md, service:voice-api@docs/step15_deployment.md, service:redis@docs/step15_deployment.md, service:postgres@docs/step15_deployment.md, service:chromadb@docs/step15_deployment.md, service:nginx@docs/step15_deployment.md [INFERRED]
- **hyperedge:step16_tests** — concept:Step 16@docs/step16_testing_evaluation.md, tests_test_end_to_end, tests_test_load_benchmarks, tests_test_provider_fallbacks [INFERRED]
- **hedge:step8_graph_nodes** — backend_agent_state, backend_agent_nodes, backend_agent_routing, backend_agent_prompts, backend_agent_policies, backend_agent_graph [INFERRED 0.90]
- **hedge:beta_architecture_components** — component:voice_api@hosted_beta_release_plan.md, component:stt_service_faster_whisper@hosted_beta_release_plan.md, component:tts_service_piper@hosted_beta_release_plan.md, component:supabase_auth@hosted_beta_release_plan.md, component:supabase_db@hosted_beta_release_plan.md, component:supabase_storage@hosted_beta_release_plan.md, component:upstash_redis@hosted_beta_release_plan.md, component:groq_api@hosted_beta_release_plan.md, component:brave_search_api@hosted_beta_release_plan.md, component:google_oauth_apis@hosted_beta_release_plan.md [INFERRED 0.90]
- **hedge:frontend_ui_components** — component:agent_state_display@frontend/index.html, component:transcript_log@frontend/index.html, component:text_prompt_form@frontend/index.html, component:tool_log@frontend/index.html, component:citation_log@frontend/index.html, component:rag_file_input@frontend/index.html, component:device_select@frontend/index.html, component:google_connect_btn@frontend/index.html, component:confirmation_modal@frontend/index.html [INFERRED 0.90]
- **hedge:implementation_steps** — concept:step0_baseline@voice_agent_implementation_plan.md, concept:step1_config@voice_agent_implementation_plan.md, concept:step2_protocol@voice_agent_implementation_plan.md, concept:step3_gateway@voice_agent_implementation_plan.md, concept:step4_session@voice_agent_implementation_plan.md, concept:step5_audio@voice_agent_implementation_plan.md, concept:step6_providers@voice_agent_implementation_plan.md, concept:step7_stt_tts@voice_agent_implementation_plan.md, concept:step8_langgraph@voice_agent_implementation_plan.md, concept:step9_tools@voice_agent_implementation_plan.md, concept:step10_redis_memory@voice_agent_implementation_plan.md, concept:step11_rag@voice_agent_implementation_plan.md, concept:step12_frontend@voice_agent_implementation_plan.md, concept:step13_desktop_mobile@voice_agent_implementation_plan.md, concept:step14_observability@voice_agent_implementation_plan.md, concept:step15_deployment@voice_agent_implementation_plan.md, concept:step16_testing@voice_agent_implementation_plan.md [INFERRED 0.90]

## Communities (139 total, 78 thin omitted)

### Community 1 - "RAG System (Memory, Retrieval, Citations)"
Cohesion: 0.06
Nodes (27): build_citations(), build_cited_context(), chunk_text(), DocumentIngestor, _extract(), IngestionError, normalize_text(), _TextExtractor (+19 more)

### Community 2 - "LangGraph Agent (VoiceAgentGraph, Nodes, Routing)"
Cohesion: 0.05
Nodes (18): VoiceAgentGraph, finalize_turn(), load_context(), model_result_update(), to_langchain_messages(), validate_state_messages(), build_system_prompt(), next_after_context() (+10 more)

### Community 3 - "Memory System (Redis Window, Summarizer)"
Cohesion: 0.06
Nodes (13): MemoryPolicy, _digest(), _InMemoryRedis, MemorySnapshot, RedisMemoryWindow, ConversationSummarizer, estimate_tokens(), test_memory_isolated_by_user_and_supports_state_cancellation_and_delete() (+5 more)

### Community 4 - "Audio & Session Management"
Cohesion: 0.06
Nodes (14): AudioFormatConfig, TurnDetector, TurnEvent, GenerationController, SessionController, SessionManager, SessionState, StrEnum (+6 more)

### Community 5 - "Security & Authentication (JWT, WebSocket)"
Cohesion: 0.06
Nodes (10): authenticate_http(), authenticate_websocket(), get_default_memory(), delete_session_memory(), export_memory(), export_session_memory(), forget_session_memory(), _session_id() (+2 more)

### Community 6 - "Protocol & E2E Testing"
Cohesion: 0.07
Nodes (10): parse_event(), serialize_event(), AudioFormat, generate_mock_pcm16_frame(), test_barge_in_during_tts(), test_multiple_concurrent_sessions(), test_network_disconnect_and_recovery(), test_prerecorded_pcm_input() (+2 more)

### Community 7 - "Configuration & LLM Providers"
Cohesion: 0.07
Nodes (10): Settings, build_chat_model(), _common_kwargs(), create(), build_provider(), ProviderError, create(), create() (+2 more)

### Community 8 - "Web Tools (Search, Fetch, Brave)"
Cohesion: 0.09
Nodes (13): WebService, WebToolError, test_web_source_tools_preserve_source_metadata(), BraveSearchWebToolTests, run(), public_dns(), test_fetch_bounds_extracted_text_for_llm_context(), test_fetch_enforces_response_limit() (+5 more)

### Community 9 - "Workspace Tools (CRUD, Git, Search)"
Cohesion: 0.14
Nodes (13): WorkspaceService, WorkspaceToolError, service(), test_create_and_rename_never_overwrite_destination(), test_mutations_reject_traversal_and_delete_is_reversible(), test_preview_and_apply_patch_are_bounded_and_hash_checked(), test_workspace_listing_enforces_root_boundaries_and_result_limits(), test_workspace_listing_requires_an_explicit_configured_root() (+5 more)

### Community 11 - "Electron Desktop App"
Cohesion: 0.05
Nodes (39): build, appId, files, linux, mac, productName, win, description (+31 more)

### Community 12 - "Google Workspace Tools (Calendar, Gmail, Drive)"
Cohesion: 0.12
Nodes (10): GoogleToolError, GoogleWorkspaceService, test_calendar_create_includes_google_meet_conference_data(), test_contacts_search_finds_local_and_people_api_contacts(), test_contacts_search_fuzzy_matches_voice_typos(), test_contacts_search_lists_all_contacts_when_query_empty_or_wildcard(), test_mime_message_uses_real_crlf_headers(), test_write_calls_are_structured_and_scope_checked() (+2 more)

### Community 13 - "Tool Registry & Schemas"
Cohesion: 0.08
Nodes (17): get_weather(), web_extract_facts(), web_fetch(), web_search(), web_summarize(), workspace_apply_patch(), workspace_create_file(), workspace_delete_file() (+9 more)

### Community 14 - "Telephony Tools (Twilio, SMS, Calls)"
Cohesion: 0.11
Nodes (14): call_draft(), call_hangup(), call_place(), call_status(), call_transcript(), sms_draft(), sms_send(), TelephonyToolError (+6 more)

### Community 17 - "Observability Tracing (TurnTracer)"
Cohesion: 0.09
Nodes (7): TurnEventType, get_tracer(), register_tracer(), StageRecord, TurnTracer, unregister_tracer(), test_turn_tracer()

### Community 18 - "Google Tools (Calendar, Gmail, Drive Functions)"
Cohesion: 0.09
Nodes (17): google_calendar_cancel(), google_calendar_create(), google_calendar_draft(), google_calendar_freebusy(), google_calendar_list(), google_calendar_update(), google_contacts_search(), google_drive_create() (+9 more)

### Community 19 - "Frontend Modular App Components"
Cohesion: 0.05
Nodes (37): activeToolsCount, agentState, audio, capabilitiesStrip, citationLog, confirmApproveBtn, confirmationModal, confirmationPrompt (+29 more)

### Community 20 - "Android Protocol Models"
Cohesion: 0.13
Nodes (20): AudioFormat, ClientAudioFormatEvent, ClientAudioFrameMetadata, ClientCancelEvent, ClientFlushEvent, ClientHelloEvent, ClientPingEvent, ClientToolConfirmationResponseEvent (+12 more)

### Community 21 - "Integration Tools (Device, MERN, Sensor)"
Cohesion: 0.09
Nodes (12): device_command_execute(), device_command_preview(), device_status(), IntegrationService, IntegrationToolError, mern_create(), mern_delete(), mern_search() (+4 more)

### Community 23 - "Pipeline Orchestrator & Protocol"
Cohesion: 0.15
Nodes (5): AudioEndEvent, AudioStartEvent, ErrorEvent, PipelineOrchestrator, token_collector()

### Community 24 - "Tool Foundation (Executor, Registry, Policies)"
Cohesion: 0.19
Nodes (24): ToolExecutor, ToolRegistry, ToolCallRequest, ToolContext, context(), test_declined_confirmation_is_audited_and_never_executes_tool(), irreversible_change(), run() (+16 more)

### Community 25 - "Desktop Protocol (TypeScript)"
Cohesion: 0.09
Nodes (32): AssistantState, AudioEndEvent, AudioFlushEvent, AudioFormat, AudioFormatEvent, AudioFrameMetadata, AudioStartEvent, CancelEvent (+24 more)

### Community 26 - "Cost Tracking"
Cohesion: 0.07
Nodes (4): CostTracker, SessionCost, UsageSample, test_cost_tracker()

### Community 27 - "Microsoft Graph Tools"
Cohesion: 0.10
Nodes (13): graph_calendar_cancel(), graph_calendar_create(), graph_calendar_find_time(), graph_calendar_list(), graph_calendar_update(), graph_files_read(), graph_files_search(), graph_files_update() (+5 more)

### Community 28 - "Protocol Messages & Client Contract"
Cohesion: 0.19
Nodes (22): AudioFlushEvent, AudioFormatEvent, CancelEvent, ClientMetricsEvent, EventEnvelope, FlushAckEvent, FlushEvent, HelloEvent (+14 more)

### Community 29 - "LLM Graph & Tool Confirmation"
Cohesion: 0.10
Nodes (9): _interrupt_with_config(), VoiceAgentGraph, VoiceAgentState, test_confirmation_uses_a_langgraph_interrupt_and_resumes_once(), run(), write_note(), test_model_selected_starter_tool_runs_through_executor(), run() (+1 more)

### Community 30 - "Main App & Health Endpoints"
Cohesion: 0.10
Nodes (14): get_app_js(), health_check(), index(), lifespan(), liveness_check(), privacy(), readiness_check(), support() (+6 more)

### Community 32 - "Rate Limiting & WebSocket Protocol"
Cohesion: 0.14
Nodes (11): ConnectionRateLimiter, validate_audio_frame(), AudioFrameMetadata, UserTextEvent, audio_websocket_endpoint(), _claim_tenant(), _event_metadata(), _next_sequence() (+3 more)

### Community 34 - "Observability Events & Turn Event Bus"
Cohesion: 0.14
Nodes (7): TurnEvent, TurnEventBus, _make_event(), test_turn_event_bus_multiple_subscribers(), test_turn_event_bus_publish_delivers_to_subscriber(), handler(), test_turn_event_bus_unsubscribe_stops_delivery()

### Community 35 - "STT Service (Deepgram)"
Cohesion: 0.09
Nodes (3): _get_attr(), STTService, on_message()

### Community 37 - "Android Voice Session ViewModel"
Cohesion: 0.10
Nodes (4): VoiceSessionViewModel, VoiceUiEffect, LaunchDialer, VoiceUiState

### Community 38 - "Demo Smoke Tests & LLM Service"
Cohesion: 0.10
Nodes (10): LLMService, ToolResult, test_confirmation_uses_recorded_turn_and_recovers_if_tts_fails(), run(), fake_resolve(), test_demo_websocket_user_text_and_confirmation_spoken_resume(), test_quota_exceeded_emits_valid_error_event_and_keeps_listening(), run() (+2 more)

### Community 40 - "TTS Service (Deepgram, ElevenLabs)"
Cohesion: 0.13
Nodes (4): TTSService, test_tts_service_aligns_odd_byte_chunks_to_even_pcm_frames(), raw_odd_chunks(), run()

### Community 41 - "Microsoft Graph Service"
Cohesion: 0.14
Nodes (4): GraphService, GraphToolError, test_graph_tool_uses_context_bound_user_token(), test_graph_adapter_uses_scopes_and_normalizes_results()

### Community 43 - "Observability Metrics (Counter, Histogram)"
Cohesion: 0.11
Nodes (4): Counter, LatencyHistogram, test_counter(), test_latency_histogram()

### Community 45 - "Circuit Breaker"
Cohesion: 0.23
Nodes (8): CircuitBreaker, CircuitState, test_circuit_breaker_starts_closed_and_allows_requests(), test_exceeding_threshold_trips_to_open_and_blocks(), test_failures_below_threshold_remain_closed(), test_half_open_probe_failure_returns_to_open(), test_half_open_recovery_transition(), test_success_resets_consecutive_failures_in_closed_state()

### Community 46 - "Provider Fallbacks & Confirmation Tests"
Cohesion: 0.11
Nodes (8): ToolDefinition, test_voice_agent_graph_stops_cleanly_after_failed_tool_limit(), test_astream_skips_list_content_with_no_text_when_tool_calls_pending(), noop_tool(), run(), test_resume_confirmation_captures_resumed_llm_summary(), demo_action(), run()

### Community 48 - "Metrics Collector & Load Benchmarks"
Cohesion: 0.11
Nodes (3): MetricsCollector, LoadAndLatencyBenchmarkTests, test_metrics_collector()

### Community 50 - "LLM Graph & RAG Nodes"
Cohesion: 0.10
Nodes (3): test_client_confirmation_response_is_a_versioned_protocol_event(), test_user_text_event_is_a_versioned_client_protocol_event(), FakeToolCallingModel

### Community 51 - "Redis OAuth State Store"
Cohesion: 0.24
Nodes (4): OAuthState, RedisOAuthStateStore, _run_sync_coro(), DurableOAuthTests

### Community 54 - "AGENTS.md & Requirements Sections"
Cohesion: 0.16
Nodes (3): OAuthStateStore, MicrosoftOAuthService, test_microsoft_pkce_exchange_is_user_bound_and_scoped()

### Community 60 - "Google OAuth Writes (Phase 8/9)"
Cohesion: 0.24
Nodes (4): GoogleOAuthService, OAuthError, test_code_exchange_stores_scoped_token(), test_pkce_state_is_user_bound_and_token_store_is_encrypted()

### Community 64 - "Desktop TSConfig"
Cohesion: 0.20
Nodes (4): get_circuit_breaker(), reset_circuit_breakers(), test_circuit_breaker_registry(), ProviderFallbackTests

### Community 65 - "First Release Decisions"
Cohesion: 0.26
Nodes (3): test_calendar_list_and_freebusy_use_read_only_scope(), test_gmail_search_is_bounded_and_source_scoped(), handler()

### Community 66 - "Android Audio Engine (Detailed)"
Cohesion: 0.14
Nodes (13): compilerOptions, declaration, esModuleInterop, forceConsistentCasingInFileNames, lib, module, moduleResolution, outDir (+5 more)

### Community 70 - "Strategy Alignment Audit"
Cohesion: 0.37
Nodes (6): get_default_google_oauth_service(), google_oauth_callback(), google_oauth_revoke(), google_oauth_start(), google_oauth_status(), _user_id()

### Community 71 - "WebSocket Contract Tests"
Cohesion: 0.22
Nodes (4): AuditRecord, InMemoryAuditLog, redact_arguments(), redact()

### Community 75 - "Docker Compose Voice API Service"
Cohesion: 0.22
Nodes (3): decide(), ToolPolicyError, PolicyDecision

### Community 76 - "Docker Compose Deploy Resources"
Cohesion: 0.18
Nodes (11): name, name, name, name, name, volumes, app_trash, cert_data (+3 more)

### Community 77 - "Lifecycle & Quota Manager"
Cohesion: 0.18
Nodes (11): context, dockerfile, voice-api, build, container_name, environment, image, ports (+3 more)

### Community 78 - "Microsoft OAuth Router"
Cohesion: 0.18
Nodes (11): deploy, resources, cpus, memory, deploy, deploy, cpus, memory (+3 more)

### Community 80 - "Internship Report Agent Context"
Cohesion: 0.38
Nodes (5): get_default_microsoft_oauth_service(), microsoft_oauth_callback(), microsoft_oauth_revoke(), microsoft_oauth_start(), _user_id()

### Community 81 - "Static Routes Tests"
Cohesion: 0.20
Nodes (3): runtime_capabilities(), effective_tool_groups(), test_effective_tool_groups_prunes_unconfigured_providers()

### Community 85 - "Docker Compose Postgres"
Cohesion: 0.47
Nodes (10): healthcheck, interval, retries, start_period, test, timeout, healthcheck, healthcheck (+2 more)

### Community 86 - "Workspace Mutations (Phase 5)"
Cohesion: 0.20
Nodes (10): voice-api, container_name, depends_on, image, ports, restart, volumes, services (+2 more)

### Community 87 - "Android ViewModel WebSocket"
Cohesion: 0.20
Nodes (10): POSTGRES_DB, POSTGRES_PASSWORD, POSTGRES_USER, container_name, environment, image, ports, restart (+2 more)

### Community 96 - "Workspace Search & Read (Phase 4)"
Cohesion: 0.32
Nodes (8): handleServerMessage(), renderCitations(), renderToolStatus(), send(), sendAudioFrame(), setVisualState(), showConfirmation(), showError()

### Community 99 - "Docker Compose Services"
Cohesion: 0.38
Nodes (7): clearError(), connect(), disconnect(), populateDevices(), scheduleReconnect(), sendTextPrompt(), setStatus()

### Community 102 - "Phase 7 Google Workspace Read"
Cohesion: 0.29
Nodes (7): container_name, environment, image, ports, restart, volumes, chromadb

### Community 103 - "Phase 6 Web Tools"
Cohesion: 0.29
Nodes (7): command, container_name, image, ports, restart, volumes, redis

### Community 114 - "Frontend Audio Worklet"
Cohesion: 0.40
Nodes (5): postgres, redis, condition, condition, depends_on

### Community 117 - "Android Settings Gradle"
Cohesion: 0.67
Nodes (4): clearPlaceholder(), renderResponse(), renderTranscript(), scrollTranscriptToBottom()

## Knowledge Gaps
- **78 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `services` connect `Workspace Mutations (Phase 5)` to `Docker Compose Redis`, `Phase 7 Google Workspace Read`, `Phase 6 Web Tools`, `Lifecycle & Quota Manager`, `Android ViewModel WebSocket`?**
  _High betweenness centrality (0.043) - this node is a cross-community bridge._
- **Are the 78 inferred relationships involving `tool_catalog.md` (e.g. with `google_oauth.py` and `registry.py`) actually correct?**
  _`tool_catalog.md` has 78 INFERRED edges - model-reasoned connections that need verification._
- **Should `Tool Catalog & Definitions` be split into smaller, more focused modules?**
  _Cohesion score 0.02631578947368421 - nodes in this community are weakly interconnected._
- **Why does `ToolDefinition` connect `Provider Fallbacks & Confirmation Tests` to `Desktop TSConfig`, `Demo Smoke Tests & LLM Service`, `Tool Registry & Schemas`, `LLM Graph & RAG Nodes`, `Google Tools (Calendar, Gmail, Drive Functions)`, `Tool Foundation (Executor, Registry, Policies)`, `LLM Graph & Tool Confirmation`?**
  _High betweenness centrality (0.021) - this node is a cross-community bridge._
- **Are the 21 inferred relationships involving `PipelineOrchestrator` (e.g. with `AudioEndEvent` and `AudioFlushEvent`) actually correct?**
  _`PipelineOrchestrator` has 21 INFERRED edges - model-reasoned connections that need verification._
- **Should `RAG System (Memory, Retrieval, Citations)` be split into smaller, more focused modules?**
  _Cohesion score 0.05738615327656423 - nodes in this community are weakly interconnected._
- **Why does `WebService` connect `Web Tools (Search, Fetch, Brave)` to `First Release Decisions`, `Tool Registry & Schemas`?**
  _High betweenness centrality (0.020) - this node is a cross-community bridge._