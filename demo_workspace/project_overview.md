# Real-Time Voice Agent — Demo Overview

Project: Cascade Multimodal Voice Assistant
Architecture: Silero VAD -> Deepgram Flux STT -> Groq (qwen/qwen3.8-27b) + LangGraph Tools -> ElevenLabs / Deepgram TTS
Key Capabilities:
- Sub-second voice barge-in interruption and audio queue flush
- Hybrid Voice + Text input with streaming live captions
- Policy-gated tool execution (Safe tools, Web Search with citations, Local Workspace, RAG Knowledge Base, Google Workspace)
- Human-in-the-loop confirmation modal for state-changing actions
