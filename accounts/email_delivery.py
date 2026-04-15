import logging
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)

SUPPORTED_EMAIL_PROVIDERS = {"brevo", "resend", "mailersend", "mailtrap", "django"}
_QUOTA_HINTS_RE = re.compile(r"quota|limit|too many|rate\s*limit|exceed", re.IGNORECASE)


class ProviderDeliveryError(Exception):
    """Raised when a provider fails to deliver due to transient/provider errors."""


class ProviderQuotaExceededError(ProviderDeliveryError):
    """Raised when a provider indicates monthly quota exhaustion."""


@dataclass(frozen=True)
class DeliveryResult:
    provider: str


def _normalize_provider_order(raw_order) -> list[str]:
    if not raw_order:
        raw_order = ["django"]

    if isinstance(raw_order, str):
        items = [item.strip().lower() for item in raw_order.split(",") if item.strip()]
    else:
        items = [str(item).strip().lower() for item in raw_order if str(item).strip()]

    deduped: list[str] = []
    for provider in items:
        if provider not in deduped:
            deduped.append(provider)

    if "django" not in deduped:
        deduped.append("django")

    return deduped or ["django"]


def _provider_usage_cache_key(provider: str, month_bucket: str) -> str:
    return f"email:provider_usage:{provider}:{month_bucket}"


def _provider_cooldown_cache_key(provider: str) -> str:
    return f"email:provider_cooldown:{provider}"


def _month_bucket() -> str:
    return timezone.now().strftime("%Y-%m")


def _seconds_until_next_month() -> int:
    now = timezone.now()
    if timezone.is_naive(now):
        now = timezone.make_aware(now)

    year = now.year + (1 if now.month == 12 else 0)
    month = 1 if now.month == 12 else now.month + 1
    next_month = datetime(year, month, 1, tzinfo=now.tzinfo)
    return max(60, int((next_month - now).total_seconds()) + 60)


def _safe_response_text(response: requests.Response) -> str:
    try:
        payload = response.json()
        return str(payload)
    except Exception:
        return (response.text or "").strip()


def _is_quota_response(response: requests.Response) -> bool:
    if response.status_code == 429:
        return True
    body_text = _safe_response_text(response)
    return bool(_QUOTA_HINTS_RE.search(body_text))


def _split_from_email() -> tuple[str, str]:
    from_name, from_email = parseaddr(getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@localhost"))
    from_email = from_email or "no-reply@localhost"
    from_name = from_name or "AulaAlDía"
    return from_name, from_email


def _get_provider_key(provider: str) -> str:
    mapping = {
        "brevo": getattr(settings, "BREVO_API_KEY", "").strip(),
        "resend": getattr(settings, "RESEND_API_KEY", "").strip(),
        "mailersend": getattr(settings, "MAILERSEND_API_KEY", "").strip(),
        "mailtrap": getattr(settings, "MAILTRAP_API_TOKEN", "").strip(),
    }
    return mapping.get(provider, "")


def _get_provider_quota(provider: str) -> int:
    return {
        "brevo": int(getattr(settings, "BREVO_MONTHLY_QUOTA", 0) or 0),
        "resend": int(getattr(settings, "RESEND_MONTHLY_QUOTA", 0) or 0),
        "mailersend": int(getattr(settings, "MAILERSEND_MONTHLY_QUOTA", 0) or 0),
        "mailtrap": int(getattr(settings, "MAILTRAP_MONTHLY_QUOTA", 0) or 0),
    }.get(provider, 0)


def _get_provider_usage_count(provider: str) -> int:
    key = _provider_usage_cache_key(provider, _month_bucket())
    return int(cache.get(key, 0) or 0)


def _set_provider_usage_count(provider: str, value: int) -> None:
    cache.set(
        _provider_usage_cache_key(provider, _month_bucket()),
        int(value),
        timeout=_seconds_until_next_month(),
    )


def _increment_provider_usage(provider: str) -> None:
    current = _get_provider_usage_count(provider)
    _set_provider_usage_count(provider, current + 1)


def _is_provider_in_cooldown(provider: str) -> bool:
    return bool(cache.get(_provider_cooldown_cache_key(provider), False))


def _set_provider_cooldown(provider: str) -> None:
    cooldown = int(getattr(settings, "EMAIL_PROVIDER_COOLDOWN_SECONDS", 300) or 300)
    cache.set(_provider_cooldown_cache_key(provider), True, timeout=cooldown)


def _raise_for_provider_response(provider: str, response: requests.Response) -> None:
    if 200 <= response.status_code < 300:
        return

    body = _safe_response_text(response)
    if _is_quota_response(response):
        raise ProviderQuotaExceededError(
            f"{provider} quota reached (status={response.status_code}): {body}"
        )

    raise ProviderDeliveryError(
        f"{provider} delivery failed (status={response.status_code}): {body}"
    )


def _send_via_brevo(to_email: str, subject: str, plain_text: str, html_content: str) -> None:
    from_name, from_email = _split_from_email()
    response = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        json={
            "sender": {"name": from_name, "email": from_email},
            "to": [{"email": to_email}],
            "subject": subject,
            "textContent": plain_text,
            "htmlContent": html_content,
        },
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "api-key": _get_provider_key("brevo"),
        },
        timeout=float(getattr(settings, "EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS", 8)),
    )
    _raise_for_provider_response("brevo", response)


def _send_via_resend(to_email: str, subject: str, plain_text: str, html_content: str) -> None:
    _, from_email = _split_from_email()
    response = requests.post(
        "https://api.resend.com/emails",
        json={
            "from": from_email,
            "to": [to_email],
            "subject": subject,
            "text": plain_text,
            "html": html_content,
        },
        headers={
            "Authorization": f"Bearer {_get_provider_key('resend')}",
            "Content-Type": "application/json",
        },
        timeout=float(getattr(settings, "EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS", 8)),
    )
    _raise_for_provider_response("resend", response)


def _send_via_mailersend(to_email: str, subject: str, plain_text: str, html_content: str) -> None:
    from_name, from_email = _split_from_email()
    response = requests.post(
        "https://api.mailersend.com/v1/email",
        json={
            "from": {"email": from_email, "name": from_name},
            "to": [{"email": to_email}],
            "subject": subject,
            "text": plain_text,
            "html": html_content,
        },
        headers={
            "Authorization": f"Bearer {_get_provider_key('mailersend')}",
            "Content-Type": "application/json",
        },
        timeout=float(getattr(settings, "EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS", 8)),
    )
    _raise_for_provider_response("mailersend", response)


def _send_via_mailtrap(to_email: str, subject: str, plain_text: str, html_content: str) -> None:
    from_name, from_email = _split_from_email()
    response = requests.post(
        "https://send.api.mailtrap.io/api/send",
        json={
            "from": {"email": from_email, "name": from_name},
            "to": [{"email": to_email}],
            "subject": subject,
            "text": plain_text,
            "html": html_content,
        },
        headers={
            "Api-Token": _get_provider_key("mailtrap"),
            "Content-Type": "application/json",
        },
        timeout=float(getattr(settings, "EMAIL_PROVIDER_REQUEST_TIMEOUT_SECONDS", 8)),
    )
    _raise_for_provider_response("mailtrap", response)


def _send_via_django(to_email: str, subject: str, plain_text: str, html_content: str) -> None:
    send_mail(
        subject=subject,
        message=plain_text,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@localhost"),
        recipient_list=[to_email],
        html_message=html_content,
        fail_silently=False,
    )


def _send_through_provider(
    provider: str,
    to_email: str,
    subject: str,
    plain_text: str,
    html_content: str,
) -> None:
    dispatch = {
        "brevo": _send_via_brevo,
        "resend": _send_via_resend,
        "mailersend": _send_via_mailersend,
        "mailtrap": _send_via_mailtrap,
        "django": _send_via_django,
    }
    dispatch[provider](to_email, subject, plain_text, html_content)


def send_transactional_email(
    to_email: str,
    subject: str,
    plain_text: str,
    html_content: str | None = None,
) -> DeliveryResult:
    providers = _normalize_provider_order(getattr(settings, "EMAIL_PROVIDER_ORDER", ["django"]))
    html_content = html_content or ""

    failures: list[str] = []

    for provider in providers:
        if provider not in SUPPORTED_EMAIL_PROVIDERS:
            logger.warning("Email provider skip provider=%s reason=unsupported", provider)
            continue

        if provider != "django":
            if _is_provider_in_cooldown(provider):
                logger.info("Email provider skip provider=%s reason=cooldown", provider)
                continue

            key = _get_provider_key(provider)
            if not key:
                logger.info("Email provider skip provider=%s reason=missing_api_key", provider)
                continue

            quota = _get_provider_quota(provider)
            usage = _get_provider_usage_count(provider)
            if quota > 0 and usage >= quota:
                logger.info(
                    "Email provider skip provider=%s reason=quota usage=%s quota=%s",
                    provider,
                    usage,
                    quota,
                )
                continue

        try:
            _send_through_provider(
                provider=provider,
                to_email=to_email,
                subject=subject,
                plain_text=plain_text,
                html_content=html_content,
            )
            if provider != "django":
                _increment_provider_usage(provider)

            logger.info("Email provider success provider=%s to=%s", provider, to_email)
            return DeliveryResult(provider=provider)
        except ProviderQuotaExceededError as exc:
            quota = _get_provider_quota(provider)
            if quota > 0:
                _set_provider_usage_count(provider, quota)

            logger.warning(
                "Email provider skip provider=%s reason=quota_reached detail=%s",
                provider,
                exc,
            )
            failures.append(str(exc))
        except (requests.RequestException, ProviderDeliveryError, Exception) as exc:
            _set_provider_cooldown(provider)
            logger.warning(
                "Email provider failure provider=%s reason=error detail=%s",
                provider,
                exc,
                exc_info=True,
            )
            failures.append(f"{provider}: {exc}")

    details = "; ".join(failures) if failures else "No available providers"
    raise RuntimeError(f"No se pudo enviar el email a {to_email}. {details}")
