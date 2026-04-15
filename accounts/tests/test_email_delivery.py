from unittest.mock import patch

import pytest
from django.core import mail
from django.core.cache import cache

from accounts.email_delivery import (
    _month_bucket,
    _provider_cooldown_cache_key,
    _provider_usage_cache_key,
    send_transactional_email,
)


@pytest.mark.django_db
class TestTransactionalEmailDelivery:
    def test_failover_to_next_provider_on_error(self, settings):
        settings.EMAIL_PROVIDER_ORDER = "brevo,django"
        settings.BREVO_API_KEY = "brevo-key"
        settings.BREVO_MONTHLY_QUOTA = 100

        with patch("accounts.email_delivery.requests.post") as mock_post:
            mock_post.side_effect = TimeoutError("provider timeout")

            result = send_transactional_email(
                to_email="destinatario@example.com",
                subject="Asunto",
                plain_text="Texto",
                html_content="<p>Texto</p>",
            )

        assert result.provider == "django"
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == ["destinatario@example.com"]

    def test_skip_provider_when_quota_is_exhausted(self, settings):
        settings.EMAIL_PROVIDER_ORDER = "brevo,django"
        settings.BREVO_API_KEY = "brevo-key"
        settings.BREVO_MONTHLY_QUOTA = 1

        usage_key = _provider_usage_cache_key("brevo", _month_bucket())
        cache.set(usage_key, 1, timeout=3600)

        with patch("accounts.email_delivery.requests.post") as mock_post:
            result = send_transactional_email(
                to_email="destinatario@example.com",
                subject="Asunto",
                plain_text="Texto",
            )

        assert result.provider == "django"
        mock_post.assert_not_called()
        assert len(mail.outbox) == 1

    def test_fallback_to_django_when_no_api_provider_is_available(self, settings):
        settings.EMAIL_PROVIDER_ORDER = "brevo,resend,mailersend,mailtrap,django"
        settings.BREVO_API_KEY = ""
        settings.RESEND_API_KEY = ""
        settings.MAILERSEND_API_KEY = ""
        settings.MAILTRAP_API_TOKEN = ""

        with patch("accounts.email_delivery.requests.post") as mock_post:
            result = send_transactional_email(
                to_email="destinatario@example.com",
                subject="Asunto",
                plain_text="Texto",
            )

        assert result.provider == "django"
        mock_post.assert_not_called()
        assert len(mail.outbox) == 1

    def test_cooldown_prevents_retry_for_failed_provider(self, settings):
        settings.EMAIL_PROVIDER_ORDER = "brevo,django"
        settings.BREVO_API_KEY = "brevo-key"
        settings.BREVO_MONTHLY_QUOTA = 100

        cooldown_key = _provider_cooldown_cache_key("brevo")
        cache.set(cooldown_key, True, timeout=60)

        with patch("accounts.email_delivery.requests.post") as mock_post:
            result = send_transactional_email(
                to_email="destinatario@example.com",
                subject="Asunto",
                plain_text="Texto",
            )

        assert result.provider == "django"
        mock_post.assert_not_called()
        assert len(mail.outbox) == 1
