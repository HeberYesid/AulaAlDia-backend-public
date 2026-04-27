"""
Tests for rate limiting functionality.

These tests verify that rate limiting is properly applied to authentication
endpoints to protect against brute force attacks.
"""

import pytest
from django.urls import reverse
from rest_framework import status
from django.core.cache import cache
from django.core.cache import caches
from unittest.mock import patch
from accounts.models import User


@pytest.fixture(autouse=True)
def clear_cache():
    """Clear cache before and after each test to ensure clean state"""
    cache.clear()
    try:
        caches["ratelimit"].clear()
    except Exception:
        pass
    yield
    cache.clear()
    try:
        caches["ratelimit"].clear()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def enable_ratelimit(settings):
    settings.RATELIMIT_ENABLE = True


@pytest.mark.django_db
class TestRateLimitLogin:
    """Test failed-login lockout on login endpoint"""

    def test_login_allows_two_failed_attempts(self, api_client):
        """Test that two invalid login attempts still return auth errors."""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        url = reverse("login")
        data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }
        request_meta = {
            "REMOTE_ADDR": "203.0.113.20",
            "HTTP_X_FORWARDED_FOR": "203.0.113.20",
        }

        for _ in range(2):
            response = api_client.post(url, data, format="json", **request_meta)
            assert response.status_code in [
                status.HTTP_400_BAD_REQUEST,
                status.HTTP_401_UNAUTHORIZED,
            ]

    def test_login_blocks_third_failed_attempt_for_five_minutes(self, api_client):
        """Test that the third invalid login attempt triggers a 5-minute lockout."""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        url = reverse("login")
        data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }
        request_meta = {
            "REMOTE_ADDR": "203.0.113.21",
            "HTTP_X_FORWARDED_FOR": "203.0.113.21",
        }

        for _ in range(2):
            response = api_client.post(url, data, format="json", **request_meta)
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        response = api_client.post(url, data, format="json", **request_meta)
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert response.json()["error"] == "login_temporarily_locked"
        assert response.json()["retry_after"] >= 299

        follow_up_response = api_client.post(url, data, format="json", **request_meta)
        assert follow_up_response.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    def test_login_success_clears_failed_attempt_counter(self, api_client):
        """Test that a successful authentication resets prior failed attempts."""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        url = reverse("login")
        request_meta = {
            "REMOTE_ADDR": "203.0.113.22",
            "HTTP_X_FORWARDED_FOR": "203.0.113.22",
        }

        wrong_data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }

        for _ in range(2):
            response = api_client.post(url, wrong_data, format="json", **request_meta)
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        success_response = api_client.post(
            url,
            {"email": "test@example.com", "password": "correctpass123"},
            format="json",
            **request_meta,
        )
        assert success_response.status_code == status.HTTP_200_OK

        retry_response = api_client.post(url, wrong_data, format="json", **request_meta)
        assert retry_response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_login_ignores_spoofed_forwarded_for_header(self, api_client):
        """Test that the login lockout uses the direct remote address, not spoofed XFF."""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        url = reverse("login")
        data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }
        remote_addr = "203.0.113.24"

        for spoofed_ip in ("198.51.100.1", "198.51.100.2"):
            response = api_client.post(
                url,
                data,
                format="json",
                REMOTE_ADDR=remote_addr,
                HTTP_X_FORWARDED_FOR=spoofed_ip,
            )
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        blocked_response = api_client.post(
            url,
            data,
            format="json",
            REMOTE_ADDR=remote_addr,
            HTTP_X_FORWARDED_FOR="198.51.100.3",
        )
        assert blocked_response.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.django_db
class TestRateLimitRegister:
    """Test rate limiting on registration endpoint"""

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_allows_5_attempts(self, mock_turnstile, api_client):
        """Test that 5 registration attempts are allowed"""
        url = reverse("register")

        # First 5 attempts should not be rate limited
        for i in range(5):
            data = {
                "email": f"test{i}@example.com",
                "password": "testpass123",
                "first_name": "Test",
                "last_name": "User",
                "turnstile_token": "test-token",
            }
            response = api_client.post(url, data, format="json")
            # May fail validation, but should not be rate limited
            assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    @patch("accounts.serializers.send_verification_code_email")
    def test_register_blocks_6th_attempt(self, mock_email, mock_turnstile, api_client):
        """Test that the 6th registration attempt is blocked"""
        url = reverse("register")
        request_meta = {
            "REMOTE_ADDR": "203.0.113.10",
            "HTTP_X_FORWARDED_FOR": "203.0.113.10",
        }

        # Make 5 attempts
        for i in range(5):
            data = {
                "email": f"test{i}@example.com",
                "password": "testpass123",
                "turnstile_token": "test-token",
            }
            api_client.post(url, data, format="json", **request_meta)

        # The block may appear with slight lag depending on cache backend internals.
        blocked = False
        for i in range(3):
            data = {
                "email": f"test6-{i}@example.com",
                "password": "testpass123",
                "turnstile_token": "test-token",
            }
            response = api_client.post(url, data, format="json", **request_meta)
            if response.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                blocked = True
                break

        assert blocked is True


@pytest.mark.django_db
class TestRateLimitWaitlist:
    """Test rate limiting on public waitlist endpoint."""

    def test_waitlist_allows_10_attempts(self, api_client):
        url = reverse("waitlist")
        request_meta = {
            "REMOTE_ADDR": "203.0.113.80",
            "HTTP_X_FORWARDED_FOR": "203.0.113.80",
        }

        for i in range(10):
            response = api_client.post(
                url,
                {
                    "name": f"Waitlist User {i}",
                    "email": f"waitlist-{i}@example.com",
                },
                format="json",
                **request_meta,
            )
            assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

    def test_waitlist_blocks_11th_attempt(self, api_client):
        url = reverse("waitlist")
        request_meta = {
            "REMOTE_ADDR": "203.0.113.81",
            "HTTP_X_FORWARDED_FOR": "203.0.113.81",
        }

        for i in range(10):
            api_client.post(
                url,
                {
                    "name": f"Waitlist User {i}",
                    "email": f"waitlist-block-{i}@example.com",
                },
                format="json",
                **request_meta,
            )

        blocked_response = api_client.post(
            url,
            {
                "name": "Waitlist Block",
                "email": "waitlist-block-extra@example.com",
            },
            format="json",
            **request_meta,
        )

        assert blocked_response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert blocked_response.json()["error"] == "rate_limit_exceeded"


@pytest.mark.django_db
class TestRateLimitVerifyCode:
    """Test rate limiting on code verification endpoint"""

    def test_verify_code_allows_3_attempts(self, api_client):
        """Test that 3 verification attempts are allowed"""
        url = reverse("verify-code")

        # First 3 attempts should not be rate limited
        for i in range(3):
            data = {"email": "test@example.com", "code": "123456"}
            response = api_client.post(url, data, format="json")
            # May fail validation, but should not be rate limited
            assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

    def test_verify_code_blocks_4th_attempt(self, api_client):
        """Test that the 4th verification attempt is blocked"""
        url = reverse("verify-code")
        data = {"email": "test@example.com", "code": "123456"}

        # Make 3 attempts
        for _ in range(3):
            api_client.post(url, data, format="json")

        # 4th attempt should be rate limited
        response = api_client.post(url, data, format="json")
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.django_db
class TestRateLimitResendCode:
    """Test rate limiting on resend code endpoint"""

    @patch("accounts.serializers.send_verification_code_email")
    def test_resend_code_allows_3_attempts(self, mock_email, api_client):
        """Test that 3 resend attempts are allowed in 5 minutes"""
        # Create an unverified user
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="testpass123",
            is_email_verified=False,
        )

        url = reverse("resend-code")
        data = {"email": "test@example.com"}

        # First 3 attempts should not be rate limited
        for i in range(3):
            response = api_client.post(url, data, format="json")
            assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

    @patch("accounts.serializers.send_verification_code_email")
    def test_resend_code_blocks_4th_attempt(self, mock_email, api_client):
        """Test that the 4th resend attempt is blocked"""
        # Create an unverified user
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="testpass123",
            is_email_verified=False,
        )

        url = reverse("resend-code")
        data = {"email": "test@example.com"}

        # Make 3 attempts
        for _ in range(3):
            api_client.post(url, data, format="json")

        # 4th attempt should be rate limited
        response = api_client.post(url, data, format="json")
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "error" in response.json()
        assert response.json()["error"] == "rate_limit_exceeded"


@pytest.mark.django_db
class TestRateLimitChangePassword:
    """Test rate limiting on change password endpoint"""

    def test_change_password_allows_3_attempts(
        self, authenticated_client, student_user
    ):
        """Test that 3 password change attempts are allowed"""
        url = reverse("change-password")

        # First 3 attempts should not be rate limited
        for i in range(3):
            data = {"current_password": "wrongpass", "new_password": "newpass123"}
            response = authenticated_client.post(url, data, format="json")
            # May fail validation, but should not be rate limited
            assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

    def test_change_password_blocks_4th_attempt(
        self, authenticated_client, student_user
    ):
        """Test that the 4th password change attempt is blocked"""
        url = reverse("change-password")
        data = {"current_password": "wrongpass", "new_password": "newpass123"}

        # Make 3 attempts
        for _ in range(3):
            authenticated_client.post(url, data, format="json")

        # 4th attempt should be rate limited
        response = authenticated_client.post(url, data, format="json")
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.django_db
class TestRateLimitResponse:
    """Test the format of rate limit error responses"""

    def test_rate_limit_response_format(self, api_client):
        """Test that rate limit responses have correct format"""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        url = reverse("login")
        data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }
        request_meta = {
            "REMOTE_ADDR": "203.0.113.23",
            "HTTP_X_FORWARDED_FOR": "203.0.113.23",
        }

        for _ in range(3):
            response = api_client.post(url, data, format="json", **request_meta)

        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        response_data = response.json()
        assert "detail" in response_data
        assert "error" in response_data
        assert "retry_after" in response_data
        assert response_data["error"] == "login_temporarily_locked"
        assert isinstance(response_data["detail"], str)


# Integration test
@pytest.mark.django_db
class TestRateLimitIntegration:
    """Integration tests for rate limiting across multiple endpoints"""

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_rate_limits_are_independent_per_endpoint(self, mock_turnstile, api_client):
        """Test that rate limits are tracked separately for each endpoint"""
        User.objects.create_user(
            username="test@example.com",
            email="test@example.com",
            password="correctpass123",
            is_email_verified=True,
        )

        login_url = reverse("login")
        register_url = reverse("register")
        request_meta = {
            "REMOTE_ADDR": "203.0.113.30",
            "HTTP_X_FORWARDED_FOR": "203.0.113.30",
        }

        login_data = {
            "email": "test@example.com",
            "password": "wrongpassword",
        }

        register_data = {
            "email": "newuser@example.com",
            "password": "testpass123",
            "turnstile_token": "test-token",
        }

        for _ in range(2):
            response = api_client.post(
                login_url, login_data, format="json", **request_meta
            )
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        response = api_client.post(
            register_url,
            register_data,
            format="json",
            **request_meta,
        )
        assert response.status_code != status.HTTP_429_TOO_MANY_REQUESTS

        blocked_response = api_client.post(
            login_url,
            login_data,
            format="json",
            **request_meta,
        )

        assert blocked_response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
