"""WebSocket authentication helpers."""

from typing import Any

from fastapi import Request, WebSocket

from backend.core.config import settings


def authenticate_websocket(websocket: WebSocket) -> dict[str, Any] | None:
    """Return JWT claims, or a development identity when auth is not configured."""
    token = None
    authorization = websocket.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        token = getattr(websocket, "query_params", {}).get("token")

    if not settings.JWT_SECRET:
        if settings.ENVIRONMENT == "production":
            return None
        client = getattr(websocket, "client", None)
        return {"sub": f"anonymous:{getattr(client, 'host', 'local')}"}
    if not token:
        return None

    try:
        import jwt

        kwargs: dict[str, Any] = {
            "algorithms": [settings.JWT_ALGORITHM],
            "options": {"verify_exp": True},
        }
        if settings.JWT_ISSUER:
            kwargs["issuer"] = settings.JWT_ISSUER
        if settings.JWT_AUDIENCE:
            kwargs["audience"] = settings.JWT_AUDIENCE
        claims = jwt.decode(token, settings.JWT_SECRET, **kwargs)
        if not claims.get("sub"):
            return None
        return claims
    except Exception:
        return None


def authenticate_http(request: Request) -> dict[str, Any] | None:
    """Authenticate an HTTP request using the same JWT policy as WebSockets."""
    authorization = request.headers.get("authorization", "")
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else None
    if not token:
        if settings.ENVIRONMENT == "production":
            return None
        return {"sub": "anonymous:http"}
    if not settings.JWT_SECRET:
        return None
    try:
        import jwt

        kwargs: dict[str, Any] = {
            "algorithms": [settings.JWT_ALGORITHM],
            "options": {"verify_exp": True},
        }
        if settings.JWT_ISSUER:
            kwargs["issuer"] = settings.JWT_ISSUER
        if settings.JWT_AUDIENCE:
            kwargs["audience"] = settings.JWT_AUDIENCE
        claims = jwt.decode(token, settings.JWT_SECRET, **kwargs)
        return claims if claims.get("sub") else None
    except Exception:
        return None
