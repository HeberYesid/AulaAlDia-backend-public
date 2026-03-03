import pytest
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta
from rest_framework_simplejwt.tokens import RefreshToken
from accounts.models import (
    EmailVerificationCode,
    TeacherInvitationCode,
    Tenant,
    Membership,
    GlobalSupportAccessAudit,
)
from unittest.mock import patch

User = get_user_model()


@pytest.mark.django_db
class TestRegistrationAPI:
    """Tests for user registration"""

    @patch("accounts.serializers.send_verification_code_email")
    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_student_success(self, mock_turnstile, mock_email, api_client):
        """Test successful student registration"""
        url = reverse("register")
        data = {
            "email": "newstudent@example.com",
            "password": "testpass123",
            "first_name": "New",
            "last_name": "Student",
            "role": "STUDENT",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")

        assert response.status_code == 201
        assert User.objects.filter(email="newstudent@example.com").exists()
        user = User.objects.get(email="newstudent@example.com")
        assert user.role == User.Roles.STUDENT
        assert not user.is_email_verified

    @patch("accounts.serializers.verify_turnstile_token", return_value=False)
    def test_register_without_captcha(self, mock_turnstile, api_client):
        """Test registration without captcha fails"""
        url = reverse("register")
        data = {
            "email": "test@example.com",
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "User",
            "turnstile_token": "invalid_token",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400

    @patch("accounts.serializers.send_verification_code_email")
    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_duplicate_email(
        self, mock_turnstile, mock_email, api_client, student_user
    ):
        """Test registration with duplicate email"""
        url = reverse("register")
        data = {
            "email": student_user.email,
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "User",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400


@pytest.mark.django_db
class TestLoginAPI:
    """Tests for user login"""

    def test_login_success(self, api_client, student_user):
        """Test successful login"""
        url = reverse("login")
        data = {
            "email": student_user.email,
            "password": "testpass123",
        }
        response = api_client.post(url, data, format="json")

        assert response.status_code == 200
        assert "access" in response.data
        assert "refresh" in response.data
        assert "user" in response.data

    def test_login_invalid_credentials(self, api_client, student_user):
        """Test login with invalid credentials"""
        url = reverse("login")
        data = {
            "email": student_user.email,
            "password": "wrongpassword",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 401

    def test_login_unverified_email(self, api_client, create_user):
        """Test login with unverified email"""
        user = create_user(
            email="unverified@example.com", username="unverified@example.com"
        )
        user.is_email_verified = False
        user.save()

        url = reverse("login")
        data = {
            "email": user.email,
            "password": "testpass123",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 401


@pytest.mark.django_db
class TestEmailVerificationAPI:
    """Tests for email verification"""

    def test_verify_code_success(self, api_client, student_user):
        """Test successful email verification"""
        student_user.is_email_verified = False
        student_user.save()

        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() + timedelta(minutes=15),
        )

        url = reverse("verify-code")
        data = {"email": student_user.email, "code": "123456"}
        response = api_client.post(url, data, format="json")

        assert response.status_code == 200
        student_user.refresh_from_db()
        assert student_user.is_email_verified
        code.refresh_from_db()
        assert code.is_used

    def test_verify_invalid_code(self, api_client, student_user):
        """Test verification with invalid code"""
        url = reverse("verify-code")
        data = {"email": student_user.email, "code": "999999"}
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400

    def test_verify_nonexistent_user_returns_generic_error(self, api_client):
        """Test verification does not reveal whether user exists"""
        url = reverse("verify-code")
        data = {"email": "missing@example.com", "code": "123456"}
        response = api_client.post(url, data, format="json")

        assert response.status_code == 400
        assert "Código inválido o expirado" in str(response.data)

    def test_verify_expired_code(self, api_client, student_user):
        """Test verification with expired code"""
        EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() - timedelta(minutes=1),
        )

        url = reverse("verify-code")
        data = {"email": student_user.email, "code": "123456"}
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400

    def test_resend_code_success(self, api_client, create_user):
        """Test resending verification code"""
        user = create_user(email="resend@example.com", username="resend@example.com")
        user.is_email_verified = False
        user.save()

        url = reverse("resend-code")
        data = {"email": user.email}
        response = api_client.post(url, data, format="json")

        assert response.status_code == 200
        assert EmailVerificationCode.objects.filter(user=user).exists()

    def test_resend_code_nonexistent_user_returns_generic_success(self, api_client):
        """Test resend code does not reveal whether user exists"""
        url = reverse("resend-code")
        data = {"email": "missing@example.com"}
        response = api_client.post(url, data, format="json")

        assert response.status_code == 200
        assert "Si el email existe" in response.data["message"]


@pytest.mark.django_db
class TestTeacherRegistrationAPI:
    """Tests for teacher registration with invitation code"""

    @patch("accounts.serializers.send_verification_code_email")
    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_success(
        self, mock_turnstile, mock_email, api_client, admin_user
    ):
        """Test successful teacher registration"""
        invitation = TeacherInvitationCode.objects.create(
            email="newteacher@example.com",
            code="ABC123DEF456",
            created_by=admin_user,
            expires_at=timezone.now() + timedelta(days=7),
        )

        url = reverse("register-teacher")
        data = {
            "email": "newteacher@example.com",
            "password": "testpass123",
            "first_name": "New",
            "last_name": "Teacher",
            "invitation_code": "ABC123DEF456",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")

        assert response.status_code == 201
        assert User.objects.filter(email="newteacher@example.com").exists()
        user = User.objects.get(email="newteacher@example.com")
        assert user.role == User.Roles.TEACHER

        invitation.refresh_from_db()
        assert invitation.used
        assert invitation.used_by == user

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_invalid_code(self, mock_turnstile, api_client):
        """Test teacher registration with invalid code"""
        url = reverse("register-teacher")
        data = {
            "email": "teacher@example.com",
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "Teacher",
            "invitation_code": "INVALID123",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_expired_code(
        self, mock_turnstile, api_client, admin_user
    ):
        """Test teacher registration with expired code"""
        TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="EXPIRED12345",
            created_by=admin_user,
            expires_at=timezone.now() - timedelta(days=1),
        )

        url = reverse("register-teacher")
        data = {
            "email": "teacher@example.com",
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "Teacher",
            "invitation_code": "EXPIRED12345",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_wrong_email(self, mock_turnstile, api_client, admin_user):
        """Test teacher registration with wrong email"""
        TeacherInvitationCode.objects.create(
            email="correct@example.com",
            code="TEST12345678",
            created_by=admin_user,
            expires_at=timezone.now() + timedelta(days=7),
        )

        url = reverse("register-teacher")
        data = {
            "email": "wrong@example.com",
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "Teacher",
            "invitation_code": "TEST12345678",
            "turnstile_token": "fake_token",
        }
        response = api_client.post(url, data, format="json")
        assert response.status_code == 400


@pytest.mark.django_db
class TestMeAPI:
    """Tests for current user endpoint"""

    def test_get_current_user(self, authenticated_client, student_user):
        """Test getting current user info"""
        url = reverse("me")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response.data["email"] == student_user.email
        assert response.data["role"] == student_user.role

    def test_get_current_user_unauthorized(self, api_client):
        """Test getting current user without authentication"""
        url = reverse("me")
        response = api_client.get(url)
        assert response.status_code == 401


@pytest.mark.django_db
class TestTenantJwtPolicyAPI:
    def test_login_emits_tenant_claim(self, api_client, student_user):
        tenant = Tenant.objects.create(name="Tenant JWT A", slug="tenant-jwt-a")
        Membership.objects.create(
            user=student_user,
            tenant=tenant,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )
        student_user.active_tenant = tenant
        student_user.save(update_fields=["active_tenant"])

        response = api_client.post(
            reverse("login"),
            {"email": student_user.email, "password": "testpass123"},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        assert response.data["active_tenant_id"] == str(tenant.public_id)

        refresh = RefreshToken(response.data["refresh"])
        assert refresh["tenant_id"] == str(tenant.public_id)

    def test_select_tenant_returns_new_scoped_tokens(
        self, authenticated_client, student_user
    ):
        tenant_a = Tenant.objects.create(name="Tenant A", slug="tenant-a-jwt")
        tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b-jwt")
        Membership.objects.create(
            user=student_user,
            tenant=tenant_a,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )
        Membership.objects.create(
            user=student_user,
            tenant=tenant_b,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )

        response = authenticated_client.post(
            reverse("select-tenant"),
            {"tenant_id": str(tenant_b.public_id)},
            format="json",
        )

        assert response.status_code == 200
        assert response.data["active_tenant_id"] == str(tenant_b.public_id)
        assert "access" in response.data
        assert "refresh" in response.data

        refresh = RefreshToken(response.data["refresh"])
        assert refresh["tenant_id"] == str(tenant_b.public_id)

    def test_refresh_rejects_tenant_mismatch(self, api_client, student_user):
        tenant_a = Tenant.objects.create(name="Tenant RA", slug="tenant-ra")
        tenant_b = Tenant.objects.create(name="Tenant RB", slug="tenant-rb")
        Membership.objects.create(
            user=student_user,
            tenant=tenant_a,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )
        Membership.objects.create(
            user=student_user,
            tenant=tenant_b,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )

        student_user.active_tenant = tenant_a
        student_user.save(update_fields=["active_tenant"])
        login_res = api_client.post(
            reverse("login"),
            {"email": student_user.email, "password": "testpass123"},
            format="json",
            HTTP_X_TENANT_ID=str(tenant_a.public_id),
        )
        assert login_res.status_code == 200

        student_user.active_tenant = tenant_b
        student_user.save(update_fields=["active_tenant"])

        refresh_res = api_client.post(
            reverse("token_refresh"),
            {"refresh": login_res.data["refresh"]},
            format="json",
        )
        assert refresh_res.status_code == 401


@pytest.mark.django_db
class TestSupportAccessSessionAPI:
    def test_global_admin_can_activate_support_access(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = None
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("support-access-session"),
            {
                "action": "ACTIVATE",
                "reason": "Investigación de incidente en tenant de producción.",
                "duration_minutes": 30,
            },
            format="json",
        )

        assert response.status_code == 200
        assert response.data["is_support_access_active"] is True
        admin_user.refresh_from_db()
        assert admin_user.support_access_expires_at is not None
        assert admin_user.has_active_support_access() is True

        audit = GlobalSupportAccessAudit.objects.filter(user=admin_user).latest("id")
        assert audit.action == GlobalSupportAccessAudit.Action.ACTIVATE
        assert "incidente" in audit.reason.lower()

    def test_non_global_admin_cannot_manage_support_access(self, authenticated_client):
        response = authenticated_client.post(
            reverse("support-access-session"),
            {
                "action": "ACTIVATE",
                "reason": "Intento inválido de acceso global sin permisos.",
                "duration_minutes": 15,
            },
            format="json",
        )

        assert response.status_code == 403

    def test_activate_support_access_requires_reason(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.save(update_fields=["is_global_admin"])
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("support-access-session"),
            {
                "action": "ACTIVATE",
                "reason": "corto",
                "duration_minutes": 20,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "reason" in response.data

    def test_activate_support_access_respects_max_duration(
        self, api_client, admin_user
    ):
        admin_user.is_global_admin = True
        admin_user.save(update_fields=["is_global_admin"])
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("support-access-session"),
            {
                "action": "ACTIVATE",
                "reason": "Investigación operativa autorizada para soporte global.",
                "duration_minutes": 999,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "duration_minutes" in response.data

    def test_global_admin_can_revoke_support_access(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=20)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("support-access-session"),
            {
                "action": "REVOKE",
                "reason": "Cierre de sesión de soporte al finalizar la intervención.",
            },
            format="json",
        )

        assert response.status_code == 200
        assert response.data["is_support_access_active"] is False

        admin_user.refresh_from_db()
        assert admin_user.support_access_expires_at is None
        assert admin_user.has_active_support_access() is False

        audit = GlobalSupportAccessAudit.objects.filter(user=admin_user).latest("id")
        assert audit.action == GlobalSupportAccessAudit.Action.REVOKE
