from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from accounts.models import User


@pytest.mark.django_db
class TestSecurityHardening:
    def test_create_admin_uses_environment_credentials(self, monkeypatch):
        monkeypatch.setenv("DJANGO_SUPERUSER_EMAIL", "environment-admin@test.com")
        monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", "StrongPass1!")

        call_command("create_admin", stdout=StringIO())

        user = User.objects.get(email="environment-admin@test.com")
        assert user.is_superuser
        assert user.check_password("StrongPass1!")

    def test_create_admin_rejects_missing_environment_credentials(self, monkeypatch):
        monkeypatch.delenv("DJANGO_SUPERUSER_EMAIL", raising=False)
        monkeypatch.delenv("DJANGO_SUPERUSER_PASSWORD", raising=False)

        with pytest.raises(CommandError, match="DJANGO_SUPERUSER_EMAIL"):
            call_command("create_admin", stdout=StringIO())

    def test_refresh_rotation_rejects_replay(self, api_client, student_user):
        login_response = api_client.post(
            reverse("login"),
            {"email": student_user.email, "password": "testpass123"},
            format="json",
        )
        original_refresh = login_response.data["refresh"]

        refresh_response = api_client.post(
            reverse("token_refresh"), {"refresh": original_refresh}, format="json"
        )

        assert refresh_response.status_code == 200
        assert refresh_response.data["refresh"] != original_refresh

        replay_response = api_client.post(
            reverse("token_refresh"), {"refresh": original_refresh}, format="json"
        )

        assert replay_response.status_code == 401

    def test_login_has_ip_rate_limit(self, api_client, settings):
        settings.RATELIMIT_ENABLE = True
        url = reverse("login")
        request_meta = {"REMOTE_ADDR": "203.0.113.99"}

        for attempt in range(5):
            response = api_client.post(
                url,
                {"email": f"unknown-{attempt}@example.com", "password": "wrongpassword"},
                format="json",
                **request_meta,
            )
            assert response.status_code != 429

        response = api_client.post(
            url,
            {"email": "unknown-final@example.com", "password": "wrongpassword"},
            format="json",
            **request_meta,
        )

        assert response.status_code == 429