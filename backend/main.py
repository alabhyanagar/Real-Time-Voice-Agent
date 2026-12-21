from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from backend.routers import (
    websocket_router,
    google_oauth_router,
    microsoft_oauth_router,
    memory_router,
    rag_router,
    metrics_router,
)
from backend.core.config import settings
from backend.core.lifecycle import runtime_resources
from backend.observability.metrics import get_metrics


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await runtime_resources.startup()
    # Start observability metrics subscriber inside the running event loop
    get_metrics().start()
    try:
        yield
    finally:
        get_metrics().stop()
        await runtime_resources.shutdown()


app = FastAPI(
    title="Real-Time Voice Agent Backend",
    version="1.0.0",
    description="Enterprise-grade cascade voice agent backend with async WebSocket streaming.",
    lifespan=lifespan,
)

@app.middleware("http")
async def content_security_policy(request, call_next):
    """CSP for the web UI and Swagger docs.

    Tailwind Play CDN compiles utilities in-browser, hence
    'unsafe-eval'/'unsafe-inline' for scripts/styles; everything else
    is same-origin. Swagger UI assets come from jsDelivr.
    """
    response = await call_next(request)
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' https://cdn.tailwindcss.com https://cdn.jsdelivr.net 'unsafe-inline' 'unsafe-eval'; "
        "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
        "img-src 'self' data: https://fastapi.tiangolo.com; "
        "connect-src 'self' ws: wss:; "
        "font-src 'self' data:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


# Configure strict CORS settings
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(websocket_router.router, prefix="/api/v1")
app.include_router(google_oauth_router.router, prefix="/api/v1")
app.include_router(microsoft_oauth_router.router, prefix="/api/v1")
app.include_router(memory_router.router, prefix="/api/v1")
app.include_router(rag_router.router, prefix="/api/v1")
app.include_router(metrics_router.router, prefix="/api/v1")

# Mount frontend files
frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
static_dir = frontend_dir / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
elif frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

if frontend_dir.exists():
    @app.get("/")
    async def index():
        return FileResponse(str(frontend_dir / "index.html"))

    @app.get("/privacy")
    async def privacy():
        privacy_path = frontend_dir / "privacy.html"
        if privacy_path.exists():
            return FileResponse(str(privacy_path))
        return FileResponse(str(frontend_dir / "index.html"))

    @app.get("/support")
    async def support():
        support_path = frontend_dir / "support.html"
        if support_path.exists():
            return FileResponse(str(support_path))
        return FileResponse(str(frontend_dir / "index.html"))

    @app.get("/app.js")
    async def get_app_js():
        app_js_path = static_dir / "app_modular.js" if (static_dir / "app_modular.js").exists() else frontend_dir / "app.js"
        return FileResponse(str(app_js_path), media_type="text/javascript")


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "voice-agent-backend"}


@app.get("/livez")
async def liveness_check():
    return {"status": "alive", "service": "voice-agent-backend"}


@app.get("/readyz")
async def readiness_check():
    if not runtime_resources.ready:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "dependencies": runtime_resources.dependencies},
        )
    if runtime_resources.dependencies.get("vad_model") in {"unavailable", "failed"}:
        # Voice input cannot work without VAD; do not claim readiness.
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "dependencies": runtime_resources.dependencies},
        )
    voice_ready = (
        runtime_resources.dependencies.get("vad_model") == "ready"
        and runtime_resources.dependencies.get("stt") == "configured"
        and runtime_resources.dependencies.get("tts") == "configured"
        and runtime_resources.dependencies.get("llm") == "configured"
    )
    return {
        "status": "ready",
        "voice_ready": voice_ready,
        "dependencies": runtime_resources.dependencies,
    }


@app.get("/api/v1/capabilities")
async def runtime_capabilities():
    from backend.services.llm_service import effective_tool_groups
    from backend.tools.registry import ToolRegistry

    active_groups = effective_tool_groups(settings)
    active_tools = (
        [d.tool.name for d in ToolRegistry(groups=active_groups, core_only=getattr(settings, "CORE_TOOLS_ONLY", True)).definitions]
        if settings.TOOLS_ENABLED
        else []
    )
    if settings.SERPER_API_KEY:
        web_search_mode = "serper_google"
    elif settings.GOOGLE_SEARCH_API_KEY and settings.GOOGLE_SEARCH_CX:
        web_search_mode = "google_cse"
    elif settings.WEB_SEARCH_API_KEY:
        web_search_mode = "brave"
    else:
        web_search_mode = "duckduckgo_fallback"
    llm_key = {
        "groq": getattr(settings, "GROQ_API_KEY", ""),
        "gemini": getattr(settings, "GEMINI_API_KEY", ""),
        "anthropic": getattr(settings, "ANTHROPIC_API_KEY", ""),
    }.get(settings.LLM_PROVIDER, "")
    try:
        from backend.memory.rag import get_default_retriever

        store = get_default_retriever().store
        rag_available = store.collection is not None or store.path.exists()
    except Exception:
        rag_available = False
    return {
        "environment": settings.ENVIRONMENT,
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": settings.active_llm_model,
        "llm_configured": bool(settings.LLM_PROVIDER == "local" or llm_key),
        "stt_provider": settings.STT_PROVIDER,
        "stt_configured": bool(getattr(settings, "DEEPGRAM_API_KEY", "")),
        "tts_provider": settings.TTS_PROVIDER,
        "tts_configured": bool(getattr(settings, "ELEVENLABS_API_KEY", "") or getattr(settings, "DEEPGRAM_API_KEY", "")),
        "vad_available": runtime_resources.dependencies.get("vad_model") == "ready",
        "tools_enabled": settings.TOOLS_ENABLED,
        "tool_groups": active_groups,
        "active_tools": active_tools,
        "web_search_mode": web_search_mode,
        "google_oauth_configured": bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET),
        "microsoft_oauth_configured": bool(settings.MICROSOFT_OAUTH_CLIENT_ID and settings.MICROSOFT_OAUTH_CLIENT_SECRET),
        "workspace_roots_count": len(settings.WORKSPACE_ROOTS),
        "rag_available": rag_available,
        "telemetry_enabled": settings.TELEMETRY_ENABLED,
        "metrics_recording": True,
        "quota_enabled": settings.QUOTA_ENABLED,
        "memory_persistence": runtime_resources.dependencies.get("memory", "unknown"),
    }
