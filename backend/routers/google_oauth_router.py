"""Authenticated Google OAuth lifecycle endpoints."""

import asyncio
import html

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from backend.core.config import settings
from backend.core.security import authenticate_http
from backend.integrations.google_oauth import OAuthError, get_default_google_oauth_service

router = APIRouter(prefix="/oauth/google", tags=["google-oauth"])


def _user_id(request: Request) -> str:
    claims = authenticate_http(request)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(claims["sub"])


@router.get("/status")
async def google_oauth_status(request: Request):
    user_id = _user_id(request)
    configured = bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)
    oauth = get_default_google_oauth_service()

    def _read_status():
        try:
            scopes = sorted(oauth.scopes_for_user(user_id))
            stored = oauth.tokens.get(user_id)
            connected = bool(stored and stored.get("access_token")) or bool(settings.GOOGLE_ACCESS_TOKEN)
            return {"configured": configured, "connected": connected, "scopes": scopes}
        except OAuthError:
            return {"configured": configured, "connected": bool(settings.GOOGLE_ACCESS_TOKEN), "scopes": []}

    return await asyncio.to_thread(_read_status)


@router.get("/start")
async def google_oauth_start(request: Request, scopes: str, redirect: bool = False):
    user_id = _user_id(request)
    oauth = get_default_google_oauth_service()
    requested = [scope.strip() for scope in scopes.split() if scope.strip()]
    try:
        payload = await asyncio.to_thread(oauth.authorization_url, user_id, requested)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if redirect:
        return RedirectResponse(url=payload["authorization_url"], status_code=302)
    return payload


@router.get("/callback")
async def google_oauth_callback(
    request: Request,
    state: str,
    code: str | None = None,
    error: str | None = None,
):
    if error or not code:
        safe_error = html.escape(error or "missing_code")
        return HTMLResponse(
            status_code=400,
            content=f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Google Workspace Authorization Failed</title></head>
<body style="font-family:system-ui,sans-serif;background:#020617;color:#e2e8f0;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;">
  <div style="text-align:center;padding:24px;border:1px solid #7f1d1d;border-radius:12px;background:#0f172a;">
    <h2 style="margin:0 0 8px;color:#fda4af;">Authorization Cancelled or Failed</h2>
    <p style="margin:0;font-size:14px;color:#94a3b8;">Google returned: {safe_error}</p>
  </div>
</body></html>""",
        )
    oauth = get_default_google_oauth_service()
    pending = await asyncio.to_thread(oauth.states.peek, state)
    if pending is None:
        raise HTTPException(status_code=400, detail="OAuth state is missing or expired")
    try:
        await asyncio.to_thread(oauth.exchange_code, user_id=pending.user_id, state=state, code=code)
    except OAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return HTMLResponse(content="""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Google Workspace Connected</title></head>
<body style="font-family:system-ui,sans-serif;background:#020617;color:#e2e8f0;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;">
  <div style="text-align:center;padding:24px;border:1px solid #334155;border-radius:12px;background:#0f172a;">
    <h2 style="margin:0 0 8px;color:#22d3ee;">Google Workspace Connected</h2>
    <p style="margin:0;font-size:14px;color:#94a3b8;">You can close this tab and return to the Voice Agent.</p>
  </div>
  <script>
    if (window.opener) {
      window.opener.postMessage({ type: "google_oauth_connected" }, window.location.origin);
      setTimeout(() => window.close(), 1200);
    }
  </script>
</body>
</html>""")


@router.post("/revoke")
async def google_oauth_revoke(request: Request):
    user_id = _user_id(request)
    oauth = get_default_google_oauth_service()
    try:
        return await asyncio.to_thread(oauth.revoke, user_id)
    except OAuthError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
