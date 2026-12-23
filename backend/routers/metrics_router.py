"""backend/routers/metrics_router.py

Exposes observability data via REST endpoints.

Endpoints
---------
GET /api/v1/metrics           – full pipeline metrics snapshot
GET /api/v1/metrics/costs     – global cost and usage totals
GET /api/v1/metrics/session/{session_id}/cost – per-session cost summary

Access policy: open only in local development with no auth configured
(the dev UI does not use these). As soon as JWT auth is configured or
the environment is production, a valid token is required.
"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.core.config import settings
from backend.core.security import authenticate_http
from backend.observability.metrics import get_metrics
from backend.observability.cost_tracking import get_cost_tracker

router = APIRouter(tags=["observability"])


def _require_metrics_access(request: Request) -> None:
    if settings.ENVIRONMENT == "production" or settings.JWT_SECRET:
        claims = authenticate_http(request)
        if not claims or not claims.get("sub") or str(claims["sub"]).startswith("anonymous"):
            raise HTTPException(status_code=401, detail="Authentication required")


@router.get("/metrics")
async def metrics_snapshot(request: Request) -> JSONResponse:
    """Return a full runtime metrics snapshot including latency histograms,
    session counters, provider stats, and tool stats."""
    _require_metrics_access(request)
    return JSONResponse(content=get_metrics().snapshot())


@router.get("/metrics/costs")
async def cost_totals(request: Request) -> JSONResponse:
    """Return global cumulative cost and usage totals (estimates only)."""
    _require_metrics_access(request)
    return JSONResponse(content=get_cost_tracker().global_totals())


@router.get("/metrics/session/{session_id}/cost")
async def session_cost(request: Request, session_id: str) -> JSONResponse:
    """Return estimated cost and usage breakdown for one active session."""
    _require_metrics_access(request)
    summary = get_cost_tracker().session_summary(session_id)
    if "error" in summary:
        return JSONResponse(status_code=404, content=summary)
    return JSONResponse(content=summary)
