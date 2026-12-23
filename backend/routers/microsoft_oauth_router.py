"""Authenticated delegated Microsoft Graph OAuth endpoints."""

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from backend.core.config import settings
from backend.core.security import authenticate_http
from backend.integrations.google_oauth import OAuthError
from backend.integrations.microsoft_oauth import get_default_microsoft_oauth_service
from backend.routers.oauth_pages import oauth_connected_page, oauth_error_page


router = APIRouter(prefix="/oauth/microsoft", tags=["microsoft-oauth"])


def _user_id(request: Request) -> str:
    claims = authenticate_http(request)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(claims["sub"])


@router.get("/status")
async def microsoft_oauth_status(request: Request):
    """Parity with Google: configured/connected/scopes for the caller."""
    user_id = _user_id(request)
    configured = bool(settings.MICROSOFT_OAUTH_CLIENT_ID and settings.MICROSOFT_OAUTH_CLIENT_SECRET)
    oauth = get_default_microsoft_oauth_service()

    def _read_status():
        try:
            scopes = sorted(oauth.scopes_for_user(user_id))
            stored = oauth.tokens.get(user_id)
            connected = bool(stored and stored.get("access_token")) or bool(settings.GRAPH_ACCESS_TOKEN)
            return {"configured": configured, "connected": connected, "scopes": scopes}
        except OAuthError:
            return {"configured": configured, "connected": bool(settings.GRAPH_ACCESS_TOKEN), "scopes": []}

    return await asyncio.to_thread(_read_status)


@router.get("/start")
async def microsoft_oauth_start(request: Request, scopes: str, redirect: bool = False):
    requested = [scope.strip() for scope in scopes.split() if scope.strip()]
    try:
        payload = await asyncio.to_thread(
            get_default_microsoft_oauth_service().authorization_url,
            _user_id(request),
            requested,
        )
    except OAuthError as exc:
        if redirect:
            return oauth_error_page(
                "Microsoft",
                "Microsoft sign-in is not set up on this server yet. "
                "Add MICROSOFT_OAUTH_CLIENT_ID and MICROSOFT_OAUTH_CLIENT_SECRET to .env and restart.",
            )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if redirect:
        return RedirectResponse(url=payload["authorization_url"], status_code=302)
    return payload


@router.get("/callback")
async def microsoft_oauth_callback(state: str, code: str | None = None, error: str | None = None):
    if error or not code:
        return oauth_error_page(
            "Microsoft",
            "Microsoft sign-in was cancelled or did not complete. Please try connecting again.",
        )
    oauth = get_default_microsoft_oauth_service()
    pending = await asyncio.to_thread(oauth.states.peek, state)
    if pending is None:
        return oauth_error_page(
            "Microsoft",
            "This sign-in link has expired. Please start the connection again from the Voice Agent.",
        )
    try:
        await asyncio.to_thread(oauth.exchange_code, user_id=pending.user_id, state=state, code=code)
    except OAuthError:
        return oauth_error_page(
            "Microsoft",
            "Microsoft sign-in could not be completed. Please try connecting again.",
        )
    return oauth_connected_page("Microsoft", "microsoft_oauth_connected")


@router.post("/revoke")
async def microsoft_oauth_revoke(request: Request):
    return get_default_microsoft_oauth_service().revoke(_user_id(request))
