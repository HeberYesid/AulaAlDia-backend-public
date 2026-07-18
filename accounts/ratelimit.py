"""
Rate limiting decorators and utilities for API endpoints.

This module provides reusable rate limiting configurations to protect
against brute force attacks, abuse, and excessive API usage.
"""

import logging
from datetime import timedelta
from functools import wraps
from hashlib import sha256
from django.conf import settings
from django.core.cache import caches
from django.http import JsonResponse
from django.utils import timezone

from .utils import get_remote_addr


audit_logger = logging.getLogger("aulaaldia.audit")
FAILED_LOGIN_ATTEMPT_LIMIT = 3
FAILED_LOGIN_LOCKOUT_SECONDS = 5 * 60


def _request_ip(request):
    return get_remote_addr(request)


def _ratelimit_cache():
    cache_alias = getattr(settings, "RATELIMIT_USE_CACHE", "default")

    try:
        return caches[cache_alias]
    except Exception:
        return caches["default"]


def _failed_login_cache_key(email, ip_address):
    normalized_email = (email or "").lower().strip()
    normalized_ip = (ip_address or "unknown").strip() or "unknown"
    fingerprint = sha256(
        f"{normalized_email}|{normalized_ip}".encode("utf-8")
    ).hexdigest()
    return f"auth:failed-login:{fingerprint}"


def get_failed_login_lockout_seconds(email, ip_address):
    if not email:
        return 0

    cache_backend = _ratelimit_cache()
    cache_key = _failed_login_cache_key(email, ip_address)
    entry = cache_backend.get(cache_key)
    if not entry:
        return 0

    blocked_until = entry.get("blocked_until")
    if not blocked_until:
        return 0

    remaining_seconds = int((blocked_until - timezone.now()).total_seconds())
    if remaining_seconds > 0:
        return remaining_seconds

    cache_backend.delete(cache_key)
    return 0


def register_failed_login_attempt(email, ip_address):
    if not email:
        return 0

    cache_backend = _ratelimit_cache()
    cache_key = _failed_login_cache_key(email, ip_address)
    now = timezone.now()
    entry = cache_backend.get(cache_key) or {}

    blocked_until = entry.get("blocked_until")
    if blocked_until and blocked_until > now:
        return int((blocked_until - now).total_seconds())

    expires_at = entry.get("expires_at")
    if expires_at and expires_at <= now:
        entry = {}

    failure_count = int(entry.get("count", 0)) + 1
    payload = {
        "count": failure_count,
        "expires_at": now + timedelta(seconds=FAILED_LOGIN_LOCKOUT_SECONDS),
        "blocked_until": None,
    }

    if failure_count >= FAILED_LOGIN_ATTEMPT_LIMIT:
        payload["blocked_until"] = now + timedelta(seconds=FAILED_LOGIN_LOCKOUT_SECONDS)

    cache_backend.set(cache_key, payload, timeout=FAILED_LOGIN_LOCKOUT_SECONDS)

    if payload["blocked_until"]:
        return FAILED_LOGIN_LOCKOUT_SECONDS

    return 0


def clear_failed_login_attempts(email, ip_address):
    if not email:
        return

    cache_backend = _ratelimit_cache()
    cache_backend.delete(_failed_login_cache_key(email, ip_address))


def ratelimit_handler(request, exception):
    """
    Custom handler for rate limit exceeded responses.
    Returns a JSON response with appropriate status code.
    """
    user = getattr(request, "user", None)
    audit_logger.warning(
        "ratelimit_blocked",
        extra={
            "event": "ratelimit_blocked",
            "path": getattr(request, "path", ""),
            "method": getattr(request, "method", ""),
            "ip": _request_ip(request),
            "user_id": getattr(user, "id", None)
            if getattr(user, "is_authenticated", False)
            else None,
        },
    )

    return JsonResponse(
        {
            "detail": "Demasiados intentos. Por favor, espera un momento antes de intentar nuevamente.",
            "error": "rate_limit_exceeded",
        },
        status=429,
    )


def apply_ratelimit(key="ip", rate="5/m", method="POST", block=True):
    """
    Wrapper decorator that applies rate limiting and handles exceptions.

    Args:
        key: What to rate limit on ('ip', 'user', or callable)
        rate: Rate limit string (e.g., '5/m' = 5 per minute, '10/h' = 10 per hour)
        method: HTTP methods to rate limit ('POST', 'GET', 'ALL')
        block: Whether to block requests that exceed the limit
    """
    from django_ratelimit.core import is_ratelimited

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if not getattr(settings, "RATELIMIT_ENABLE", True):
                return view_func(*args, **kwargs)

            # Find request object in args
            request = None
            for arg in args:
                if hasattr(arg, "META") and hasattr(arg, "method"):
                    request = arg
                    break

            # If we found a request, apply rate limiting manually
            if request:
                # Determine group name (default to path or func name)
                # We use a fixed group or None to let ratelimit decide based on key/view
                group_name = getattr(
                    view_func,
                    "__qualname__",
                    getattr(view_func, "__name__", str(view_func)),
                )
                if hasattr(view_func, "__module__"):
                    group_name = f"{view_func.__module__}.{group_name}"

                # Check limit
                # Note: is_ratelimited returns True if limited
                is_limited = is_ratelimited(
                    request,
                    group=group_name,
                    key=key,
                    rate=rate,
                    method=method,
                    increment=True,
                )

                if is_limited and block:
                    audit_logger.warning(
                        "ratelimit_threshold_reached",
                        extra={
                            "event": "ratelimit_threshold_reached",
                            "group": group_name,
                            "key": key,
                            "rate": rate,
                            "method": request.method,
                            "path": request.path,
                            "ip": _request_ip(request),
                        },
                    )
                    return ratelimit_handler(request, None)

            return view_func(*args, **kwargs)

        return wrapped_view

    return decorator


# Pre-configured decorators for common use cases


def ratelimit_auth(view_func):
    """
    Rate limit for authentication endpoints (login, register).
    5 attempts per minute per IP.
    """
    return apply_ratelimit(key="ip", rate="5/m", method="POST", block=True)(view_func)


def ratelimit_strict_auth(view_func):
    """
    Strict rate limit for sensitive auth operations.
    3 attempts per minute per IP.
    """
    return apply_ratelimit(key="ip", rate="3/m", method="POST", block=True)(view_func)


def ratelimit_email(view_func):
    """
    Rate limit for email-related operations (verification, resend).
    3 attempts per 5 minutes per IP.
    """
    return apply_ratelimit(key="ip", rate="3/5m", method="POST", block=True)(view_func)


def ratelimit_api_read(view_func):
    """
    Rate limit for read operations.
    100 requests per minute per user.
    """
    return apply_ratelimit(key="user_or_ip", rate="100/m", method="GET", block=True)(
        view_func
    )


def ratelimit_api_write(view_func):
    """
    Rate limit for write operations.
    30 requests per minute per user.
    """
    return apply_ratelimit(
        key="user_or_ip",
        rate="30/m",
        method=["POST", "PUT", "PATCH", "DELETE"],
        block=True,
    )(view_func)


def ratelimit_upload(view_func):
    """
    Rate limit for file upload operations.
    5 uploads per minute per user.
    """
    return apply_ratelimit(key="user_or_ip", rate="5/m", method="POST", block=True)(
        view_func
    )
