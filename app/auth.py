from __future__ import annotations

import hashlib
import secrets
from typing import Any

import bcrypt
from fastapi import Depends, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import get_settings

# Process-local fallback secret when SESSION_SECRET is unset (e.g. local dev/tests).
# In production, set SESSION_SECRET in environment variables so sessions survive restarts.
_FALLBACK_SESSION_SECRET = secrets.token_urlsafe(32)


def _get_serializer() -> URLSafeTimedSerializer:
    settings = get_settings()
    secret = settings.session_secret or _FALLBACK_SESSION_SECRET
    return URLSafeTimedSerializer(secret_key=secret, salt="twiggy-genie-session-v1")


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def generate_api_token() -> tuple[str, str, str]:
    """Return (plaintext_token, sha256_hex_hash, display_prefix)."""
    raw = f"tg_{secrets.token_urlsafe(32)}"
    digest = hash_api_token(raw)
    prefix = raw[:10]
    return raw, digest, prefix


def hash_api_token(token: str) -> str:
    """Hash an API/MCP bearer token with SHA-256."""
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def sign_session_cookie(user_id: str) -> str:
    return _get_serializer().dumps({"uid": user_id})


def verify_session_cookie(cookie_value: str) -> str | None:
    settings = get_settings()
    try:
        payload = _get_serializer().loads(cookie_value, max_age=settings.session_max_age_seconds)
        uid = payload.get("uid")
        return str(uid) if uid else None
    except (BadSignature, SignatureExpired):
        return None


def set_session_cookie(response: Response, user_id: str) -> None:
    settings = get_settings()
    token = sign_session_cookie(user_id)
    is_https = settings.app_url.startswith("https://")
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(key=settings.session_cookie_name, path="/")


def extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if not auth_header:
        return None
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def get_current_user(request: Request) -> dict[str, Any]:
    """Authenticate via HTTP-only session cookie OR Authorization: Bearer token."""
    from app import services

    # Prefer explicit Bearer token if supplied (useful for API clients and automated tests).
    bearer = extract_bearer_token(request)
    if bearer:
        user = services.get_user_by_api_token(bearer)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_TOKEN", "reason": "Invalid or revoked API token."},
            )
        return user

    settings = get_settings()
    cookie = request.cookies.get(settings.session_cookie_name)
    if not cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "reason": "Please log in or provide a Bearer token."},
        )
    user_id = verify_session_cookie(cookie)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "SESSION_EXPIRED", "reason": "Your session expired. Please log in again."},
        )
    user = services.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "reason": "Account not found."},
        )
    return user


def get_session_user_id(request: Request) -> str | None:
    settings = get_settings()
    cookie = request.cookies.get(settings.session_cookie_name)
    if not cookie:
        return None
    return verify_session_cookie(cookie)
