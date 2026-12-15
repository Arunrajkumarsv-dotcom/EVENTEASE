"""Session CSRF protection and database-backed rate-limiting utilities."""

import hmac
import secrets
from flask import current_app, has_app_context, request, session

from utils.data_store import check_and_increment_rate_limit


def get_csrf_token() -> str:
    """Return or generate a per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_request() -> bool:
    """Validate CSRF token from form body, JSON payload, or X-CSRF-Token header."""
    if has_app_context() and current_app.config.get("WTF_CSRF_ENABLED") is False:
        return True

    expected = session.get("_csrf_token")
    if not expected:
        return False

    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not provided and request.is_json:
        data = request.get_json(silent=True) or {}
        provided = data.get("csrf_token")

    if not provided or not isinstance(provided, str):
        return False

    return hmac.compare_digest(expected, provided)


def get_client_ip() -> str:
    """Extract client IP cleanly behind Vercel/reverse proxies."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def enforce_rate_limit(scope: str, subject: str, max_hits: int, window_seconds: int) -> tuple[bool, int]:
    """Enforce serverless-safe database-backed rate limit per scope and subject."""
    clean_subject = (subject or "anon").strip().lower()
    bucket_key = f"rl:{scope}:{clean_subject}"
    return check_and_increment_rate_limit(bucket_key, max_hits=max_hits, window_seconds=window_seconds)
