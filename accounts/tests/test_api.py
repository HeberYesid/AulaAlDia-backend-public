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
    SupportTicket,
    ContactMessage,
    GlobalSupportAccessAudit,
    TenantCommercialAudit,
    TutorInvitationCode,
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
        tenant = Tenant.objects.create(name="Colegio Registro", slug="colegio-registro")
        url = reverse("register")
        data = {
            "email": "newstudent@example.com",
            "password": "testpass123",
            "first_name": "New",
            "last_name": "Student",
            "role": "STUDENT",
            "legal_acceptance": True,
            "turnstile_token": "fake_token",
        }
        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        assert User.objects.filter(email="newstudent@example.com").exists()
        user = User.objects.get(email="newstudent@example.com")
        assert user.role == User.Roles.STUDENT
        assert not user.is_email_verified
        assert user.tenant == tenant
        assert user.active_tenant == tenant

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_student_requires_active_tenant(self, mock_turnstile, api_client):
        url = reverse("register")
        data = {
            "email": "newstudent@example.com",
            "password": "testpass123",
            "first_name": "New",
            "last_name": "Student",
            "role": "STUDENT",
            "legal_acceptance": True,
            "turnstile_token": "fake_token",
        }

        response = api_client.post(url, data, format="json")

        assert response.status_code == 400
        assert not User.objects.filter(email="newstudent@example.com").exists()
        assert "tenant" in response.data

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_public_rejects_teacher_role(self, mock_turnstile, api_client):
        tenant = Tenant.objects.create(name="Colegio Publico", slug="colegio-publico")

        response = api_client.post(
            reverse("register"),
            {
                "email": "teacher-public@example.com",
                "password": "testpass123",
                "first_name": "Teacher",
                "last_name": "Public",
                "role": "TEACHER",
                "legal_acceptance": True,
                "turnstile_token": "fake_token",
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400
        assert not User.objects.filter(email="teacher-public@example.com").exists()
        assert "role" in response.data

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_public_rejects_tutor_role(self, mock_turnstile, api_client):
        tenant = Tenant.objects.create(
            name="Colegio Publico Dos", slug="colegio-publico-dos"
        )

        response = api_client.post(
            reverse("register"),
            {
                "email": "tutor-public@example.com",
                "password": "testpass123",
                "first_name": "Tutor",
                "last_name": "Public",
                "role": "TUTOR",
                "legal_acceptance": True,
                "turnstile_token": "fake_token",
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400
        assert not User.objects.filter(email="tutor-public@example.com").exists()
        assert "role" in response.data

    @patch("accounts.views.auth.id_token.verify_oauth2_token")
    def test_google_login_new_user_requires_active_tenant(
        self, mock_verify_google, api_client, settings
    ):
        settings.GOOGLE_CLIENT_ID = "test-client-id"
        mock_verify_google.return_value = {
            "email": "google-new@example.com",
            "given_name": "Google",
            "family_name": "User",
        }

        response = api_client.post(
            reverse("google-login"),
            {"id_token": "valid-google-token"},
            format="json",
        )

        assert response.status_code == 400
        assert not User.objects.filter(email="google-new@example.com").exists()

    @patch("accounts.views.auth.id_token.verify_oauth2_token")
    def test_google_login_new_user_assigns_request_tenant(
        self, mock_verify_google, api_client, settings
    ):
        settings.GOOGLE_CLIENT_ID = "test-client-id"
        tenant = Tenant.objects.create(
            name="Colegio Google Login", slug="colegio-google-login"
        )
        mock_verify_google.return_value = {
            "email": "google-tenant@example.com",
            "given_name": "Google",
            "family_name": "Tenant",
        }

        response = api_client.post(
            reverse("google-login"),
            {"id_token": "valid-google-token"},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        user = User.objects.get(email="google-tenant@example.com")
        assert user.tenant == tenant
        assert user.active_tenant == tenant

    @patch("accounts.serializers.verify_turnstile_token", return_value=False)
    def test_register_without_captcha(self, mock_turnstile, api_client):
        """Test registration without captcha fails"""
        url = reverse("register")
        data = {
            "email": "test@example.com",
            "password": "testpass123",
            "first_name": "Test",
            "last_name": "User",
            "legal_acceptance": True,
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
            "legal_acceptance": True,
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
    """Tests for invitation-only teacher and caregiver registration."""

    @patch("accounts.serializers.send_verification_code_email")
    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_success(
        self,
        mock_turnstile,
        mock_email,
        api_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Registro", slug="colegio-registro")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="newteacher@example.com",
            code="TEACH123456",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
        )

        url = reverse("register-teacher")
        data = {
            "email": "newteacher@example.com",
            "password": "testpass123",
            "first_name": "New",
            "last_name": "Teacher",
            "invitation_code": invitation.code,
            "legal_acceptance": True,
            "turnstile_token": "fake_token",
        }
        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        assert User.objects.filter(email="newteacher@example.com").exists()
        user = User.objects.get(email="newteacher@example.com")
        assert user.role == User.Roles.TEACHER
        assert user.tenant == tenant
        assert user.active_tenant == tenant

        invitation.refresh_from_db()
        assert invitation.used is True
        assert invitation.used_by == user
    @patch("accounts.serializers.send_verification_code_email")
    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_tutor_success(
        self,
        mock_turnstile,
        mock_email,
        api_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Tutor", slug="colegio-tutor")
        assign_user_to_tenant(student_user, tenant)
        invitation = TutorInvitationCode.objects.create(
            email="newtutor@example.com",
            code="TUTOR123456",
            created_by=student_user,
            tenant=tenant,
            student=student_user,
            expires_at=timezone.now() + timedelta(days=7),
        )

        response = api_client.post(
            reverse("register-tutor"),
            {
                "email": "newtutor@example.com",
                "password": "testpass123",
                "first_name": "New",
                "last_name": "Tutor",
                "invitation_code": invitation.code,
                "legal_acceptance": True,
                "turnstile_token": "fake_token",
            },
            format="json",
        )

        assert response.status_code == 201
        user = User.objects.get(email="newtutor@example.com")
        assert user.role == User.Roles.TUTOR
        assert user.tenant == tenant
        assert user.active_tenant == tenant

        student_user.refresh_from_db()
        invitation.refresh_from_db()
        assert student_user.tutor == user
        assert invitation.used is True
        assert invitation.used_by == user

    @patch("accounts.serializers.verify_turnstile_token", return_value=True)
    def test_register_teacher_requires_valid_invitation(
        self, mock_turnstile, api_client
    ):
        response = api_client.post(
            reverse("register-teacher"),
            {
                "email": "teacher@example.com",
                "password": "testpass123",
                "first_name": "Test",
                "last_name": "Teacher",
                "invitation_code": "INVALID123",
                "legal_acceptance": True,
                "turnstile_token": "fake_token",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "invitation_code" in response.data

    def test_complete_google_registration_requires_invitation_code(
        self, api_client, student_user
    ):
        api_client.force_authenticate(user=student_user)
        response = api_client.post(
            reverse("complete-google-registration"),
            {},
            format="json",
        )

        assert response.status_code == 400
        assert "invitation_code" in response.data

    def test_complete_google_registration_accepts_tutor_invitation(
        self,
        api_client,
        create_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Google", slug="colegio-google")
        google_user = create_user(
            email="google-tutor@example.com",
            username="google-tutor@example.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(google_user, tenant)
        invitation = TutorInvitationCode.objects.create(
            email=google_user.email,
            code="GOOGLETUTOR1",
            created_by=student_user,
            tenant=tenant,
            student=student_user,
            expires_at=timezone.now() + timedelta(days=7),
        )

        api_client.force_authenticate(user=google_user)
        response = api_client.post(
            reverse("complete-google-registration"),
            {
                "invitation_code": invitation.code,
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        google_user.refresh_from_db()
        student_user.refresh_from_db()
        invitation.refresh_from_db()

        assert google_user.role == User.Roles.TUTOR
        assert google_user.tenant == tenant
        assert student_user.tutor == google_user
        assert invitation.used is True

    @patch("accounts.views.invitations.send_tutor_invitation_email")
    def test_student_can_create_tutor_invitation(
        self,
        mock_send_tutor_invitation_email,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Invitacion", slug="colegio-invitacion"
        )
        assign_user_to_tenant(student_user, tenant)

        response = authenticated_client.post(
            reverse("student-tutor-invitation"),
            {"email": "caregiver@example.com"},
            format="json",
        )

        assert response.status_code == 201
        invitation = TutorInvitationCode.objects.get(email="caregiver@example.com")
        assert invitation.student == student_user
        assert invitation.tenant == tenant
        mock_send_tutor_invitation_email.assert_called_once_with(invitation)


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
    def test_login_emits_tenant_claim(
        self, api_client, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Tenant JWT A", slug="tenant-jwt-a")
        assign_user_to_tenant(student_user, tenant)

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
        self, authenticated_client, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Tenant A", slug="tenant-a-jwt")
        assign_user_to_tenant(student_user, tenant)

        response = authenticated_client.post(
            reverse("select-tenant"),
            {"tenant_id": str(tenant.public_id)},
            format="json",
        )

        assert response.status_code == 200
        assert response.data["active_tenant_id"] == str(tenant.public_id)
        assert "access" in response.data
        assert "refresh" in response.data

        refresh = RefreshToken(response.data["refresh"])
        assert refresh["tenant_id"] == str(tenant.public_id)

    @pytest.mark.integration
    def test_two_consecutive_refreshes_keep_the_session_in_its_institution(
        self, api_client, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Renovación", slug="colegio-renovacion")
        assign_user_to_tenant(student_user, tenant)
        tenant_id = str(tenant.public_id)
        login = api_client.post(
            reverse("login"),
            {"email": student_user.email, "password": "testpass123"},
            format="json",
        )
        assert login.status_code == 200
        assert login.data["active_tenant_id"] == tenant_id
        refresh_token = login.data["refresh"]

        for _ in range(2):
            renewed = api_client.post(
                reverse("token_refresh"), {"refresh": refresh_token}, format="json"
            )
            assert renewed.status_code == 200
            assert renewed.data["active_tenant_id"] == tenant_id
            assert renewed.data["refresh"] != refresh_token

            profile = api_client.get(
                reverse("me"),
                HTTP_AUTHORIZATION=f"Bearer {renewed.data['access']}",
                HTTP_X_TENANT_ID=tenant_id,
            )
            assert profile.status_code == 200
            assert profile.data["email"] == student_user.email
            assert profile.data["active_tenant_id"] == tenant_id
            refresh_token = renewed.data["refresh"]

    def test_refresh_rejects_tenant_mismatch(self, api_client, student_user):
        tenant_a = Tenant.objects.create(name="Tenant RA", slug="tenant-ra")
        tenant_b = Tenant.objects.create(name="Tenant RB", slug="tenant-rb")
        student_user.is_global_admin = True
        student_user.support_access_expires_at = timezone.now() + timedelta(minutes=20)
        student_user.tenant = tenant_a
        student_user.active_tenant = tenant_a
        student_user.save(
            update_fields=[
                "is_global_admin",
                "support_access_expires_at",
                "tenant",
                "active_tenant",
            ]
        )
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
            HTTP_X_TENANT_ID=str(tenant_b.public_id),
        )
        assert refresh_res.status_code == 401

    def test_cors_preflight_allows_tenant_header(self, api_client):
        response = api_client.options(
            reverse("me"),
            HTTP_ORIGIN="http://localhost:5173",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,x-tenant-id",
        )

        assert response.status_code == 200
        allow_headers = response.headers.get("access-control-allow-headers", "")
        normalized_headers = {h.strip().lower() for h in allow_headers.split(",") if h}

        assert "authorization" in normalized_headers
        assert "x-tenant-id" in normalized_headers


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


@pytest.mark.django_db
class TestTenantCommercialConfigAPI:
    def test_global_admin_with_active_support_can_update_plan_and_quotas(
        self, api_client, admin_user
    ):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=30)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Commercial API",
            slug="tenant-commercial-api",
            plan=Tenant.Plan.SCHOOL,
            max_subjects=80,
            max_students=2000,
            max_teachers=120,
            max_members=2300,
        )

        response = api_client.patch(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id}),
            {
                "plan": Tenant.Plan.SCHOOL,
                "reset_to_plan_defaults": True,
                "max_teachers": 150,
                "reason": "Upgrade comercial para crecimiento del colegio en Q2.",
            },
            format="json",
        )

        assert response.status_code == 200
        tenant.refresh_from_db()
        assert tenant.plan == Tenant.Plan.SCHOOL
        assert tenant.max_subjects == 80
        assert tenant.max_students == 2000
        assert tenant.max_teachers == 150
        assert tenant.max_members == 2300

        audit = TenantCommercialAudit.objects.filter(tenant=tenant).latest("id")
        assert audit.actor == admin_user
        assert audit.action == TenantCommercialAudit.Action.UPDATE
        assert audit.previous_data["plan"] == Tenant.Plan.SCHOOL
        assert audit.new_data["plan"] == Tenant.Plan.SCHOOL

    def test_requires_active_support_session(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() - timedelta(minutes=1)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Blocked", slug="tenant-blocked")
        response = api_client.patch(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id}),
            {
                "plan": Tenant.Plan.SCHOOL,
                "reason": "Intento sin sesión activa de soporte global.",
            },
            format="json",
        )

        assert response.status_code == 403

    def test_non_global_admin_cannot_update(self, authenticated_client):
        tenant = Tenant.objects.create(name="Tenant Denied", slug="tenant-denied")
        response = authenticated_client.patch(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id}),
            {
                "plan": Tenant.Plan.SCHOOL,
                "reason": "Intento sin privilegios globales.",
            },
            format="json",
        )
        assert response.status_code == 403

    def test_get_commercial_config(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=20)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Commercial GET",
            slug="tenant-commercial-get",
            plan=Tenant.Plan.SCHOOL,
            max_subjects=90,
            max_students=2100,
            max_teachers=130,
            max_members=2400,
        )

        response = api_client.get(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id})
        )
        assert response.status_code == 200
        assert response.data["plan"] == Tenant.Plan.SCHOOL
        assert response.data["max_teachers"] == 130
        assert response.data["max_members"] == 2400

    def test_rejects_max_teachers_below_current_usage(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=25)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Teacher Usage",
            slug="tenant-teacher-usage",
            max_teachers=5,
            max_members=20,
        )
        teacher = create_user(
            email="teacher-usage@test.com",
            username="teacher-usage@test.com",
            role=User.Roles.TEACHER,
        )
        teacher_2 = create_user(
            email="teacher-usage-2@test.com",
            username="teacher-usage-2@test.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher, tenant)
        assign_user_to_tenant(teacher_2, tenant)

        response = api_client.patch(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id}),
            {
                "max_teachers": 1,
                "reason": "Intento de reducir cupo por debajo del uso real de docentes.",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "max_teachers" in response.data

    def test_rejects_max_members_below_current_usage(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=25)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Member Usage",
            slug="tenant-member-usage",
            max_members=10,
        )
        owner = create_user(
            email="owner-usage@test.com",
            username="owner-usage@test.com",
            role=User.Roles.ADMIN,
        )
        student = create_user(
            email="student-usage@test.com",
            username="student-usage@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(owner, tenant)
        assign_user_to_tenant(student, tenant)

        response = api_client.patch(
            reverse("tenant-commercial-config", kwargs={"tenant_id": tenant.public_id}),
            {
                "max_members": 1,
                "reason": "Intento de reducir miembros por debajo del uso actual.",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "max_members" in response.data

    def test_lists_recent_commercial_audits(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=25)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Audits",
            slug="tenant-audits",
        )

        TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio A",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "SCHOOL"},
        )
        TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio B",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "ENTERPRISE"},
        )

        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"limit": 1},
        )

        assert response.status_code == 200
        assert response.data["count"] == 1
        assert len(response.data["results"]) == 1
        assert response.data["results"][0]["reason"] == "Cambio B"

    def test_commercial_audits_requires_active_support(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() - timedelta(minutes=1)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant No Support", slug="tenant-no-support"
        )
        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id})
        )

        assert response.status_code == 403

    def test_commercial_audits_rejects_invalid_limit(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Limit", slug="tenant-limit")
        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"limit": 999},
        )

        assert response.status_code == 400
        assert "limit" in response.data

    def test_commercial_audits_filter_by_actor_email(
        self, api_client, admin_user, create_user
    ):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Actor", slug="tenant-actor")
        other_actor = create_user(
            email="ops-audit@test.com",
            username="ops-audit@test.com",
            role=User.Roles.ADMIN,
        )

        TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio admin principal",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "SCHOOL"},
        )
        TenantCommercialAudit.objects.create(
            actor=other_actor,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio equipo ops",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "ENTERPRISE"},
        )

        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"actor_email": "ops-audit"},
        )

        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["results"][0]["actor_email"] == "ops-audit@test.com"

    def test_commercial_audits_filter_by_date_range(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Dates", slug="tenant-dates")
        old_audit = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio histórico",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "SCHOOL"},
        )
        recent_audit = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio reciente",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "ENTERPRISE"},
        )

        today = timezone.localdate()
        two_days_ago = today - timedelta(days=2)
        TenantCommercialAudit.objects.filter(pk=old_audit.pk).update(
            created_at=timezone.now() - timedelta(days=5)
        )

        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"date_from": two_days_ago.isoformat(), "date_to": today.isoformat()},
        )

        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["results"][0]["id"] == recent_audit.id

    def test_commercial_audits_rejects_invalid_date(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Bad Date", slug="tenant-bad-date")
        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"date_from": "2026-99-99"},
        )

        assert response.status_code == 400
        assert "date_from" in response.data

    def test_commercial_audits_supports_offset_pagination(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Pagination", slug="tenant-pagination"
        )
        first = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio 1",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "SCHOOL"},
        )
        second = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio 2",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "ENTERPRISE"},
        )
        third = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio 3",
            previous_data={"plan": "ENTERPRISE"},
            new_data={"plan": "SCHOOL"},
        )

        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"limit": 1, "offset": 1},
        )

        assert response.status_code == 200
        assert response.data["count"] == 1
        assert response.data["total_count"] == 3
        assert response.data["offset"] == 1
        assert response.data["previous_offset"] == 0
        assert response.data["next_offset"] == 2
        assert response.data["results"][0]["id"] == second.id
        assert response.data["results"][0]["id"] != first.id
        assert response.data["results"][0]["id"] != third.id

    def test_commercial_audits_rejects_invalid_offset(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Offset", slug="tenant-offset")
        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"offset": -1},
        )

        assert response.status_code == 400
        assert "offset" in response.data

    def test_commercial_audits_supports_ascending_order(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(name="Tenant Order", slug="tenant-order")
        older = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio antiguo",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "SCHOOL"},
        )
        newer = TenantCommercialAudit.objects.create(
            actor=admin_user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason="Cambio nuevo",
            previous_data={"plan": "SCHOOL"},
            new_data={"plan": "ENTERPRISE"},
        )
        TenantCommercialAudit.objects.filter(pk=older.pk).update(
            created_at=timezone.now() - timedelta(days=2)
        )

        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"order": "asc"},
        )

        assert response.status_code == 200
        assert response.data["results"][0]["id"] == older.id
        assert response.data["results"][1]["id"] == newer.id

    def test_commercial_audits_rejects_invalid_order(self, api_client, admin_user):
        admin_user.is_global_admin = True
        admin_user.support_access_expires_at = timezone.now() + timedelta(minutes=10)
        admin_user.save(update_fields=["is_global_admin", "support_access_expires_at"])
        api_client.force_authenticate(user=admin_user)

        tenant = Tenant.objects.create(
            name="Tenant Invalid Order", slug="tenant-invalid-order"
        )
        response = api_client.get(
            reverse("tenant-commercial-audits", kwargs={"tenant_id": tenant.public_id}),
            {"order": "latest"},
        )

        assert response.status_code == 400
        assert "order" in response.data


@pytest.mark.django_db
class TestTenantUsersManagementAPI:
    def test_admin_can_list_only_users_in_own_tenant(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        tenant_a = Tenant.objects.create(name="Colegio A", slug="colegio-a")
        tenant_b = Tenant.objects.create(name="Colegio B", slug="colegio-b")

        assign_user_to_tenant(admin_user, tenant_a)
        teacher_a = create_user(
            email="teacher-a@example.com",
            username="teacher-a@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher_a, tenant_a)

        teacher_b = create_user(
            email="teacher-b@example.com",
            username="teacher-b@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher_b, tenant_b)

        api_client.force_authenticate(user=admin_user)
        response = api_client.get(
            reverse("tenant-users-list"),
            HTTP_X_TENANT_ID=str(tenant_a.public_id),
        )

        assert response.status_code == 200
        response_emails = {item["email"] for item in response.data}
        assert admin_user.email in response_emails
        assert teacher_a.email in response_emails
        assert teacher_b.email not in response_emails

    def test_admin_can_filter_users_by_role_status_and_search(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Filtros", slug="colegio-filtros")
        assign_user_to_tenant(admin_user, tenant)

        teacher = create_user(
            email="teacher-filter@example.com",
            username="teacher-filter@example.com",
            first_name="Carla",
            last_name="Docente",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher, tenant)

        student = create_user(
            email="student-filter@example.com",
            username="student-filter@example.com",
            first_name="Ana",
            last_name="Estudiante",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        student.is_active = False
        student.save(update_fields=["is_active"])

        api_client.force_authenticate(user=admin_user)
        response = api_client.get(
            reverse("tenant-users-list"),
            {
                "role": User.Roles.STUDENT,
                "status": "inactive",
                "search": "ana",
            },
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        response_emails = {item["email"] for item in response.data}
        assert student.email in response_emails
        assert teacher.email not in response_emails
        assert admin_user.email not in response_emails

    def test_admin_list_rejects_invalid_filter_values(
        self, api_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Colegio Filtros Invalidos",
            slug="colegio-filtros-invalidos",
        )
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        invalid_role_response = api_client.get(
            reverse("tenant-users-list"),
            {"role": "INVALID_ROLE"},
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert invalid_role_response.status_code == 400
        assert "detail" in invalid_role_response.data

        invalid_status_response = api_client.get(
            reverse("tenant-users-list"),
            {"status": "paused"},
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert invalid_status_response.status_code == 400
        assert "detail" in invalid_status_response.data

    @patch("accounts.serializers.send_verification_code_email")
    def test_admin_can_create_tenant_user(
        self, mock_send_verification, api_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Alta", slug="colegio-alta")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("tenant-users-list"),
            {
                "email": "new-teacher@example.com",
                "password": "SecurePass123!",
                "first_name": "New",
                "last_name": "Teacher",
                "role": User.Roles.TEACHER,
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        created = User.objects.get(email="new-teacher@example.com")
        assert created.tenant_id == tenant.id
        assert created.active_tenant_id == tenant.id
        assert created.role == User.Roles.TEACHER
        assert created.is_active is True
        mock_send_verification.assert_called_once_with(created)

    def test_admin_create_rejects_disallowed_role(
        self, api_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Roles", slug="colegio-roles")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("tenant-users-list"),
            {
                "email": "another-admin@example.com",
                "password": "SecurePass123!",
                "first_name": "Admin",
                "last_name": "Two",
                "role": User.Roles.ADMIN,
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400
        assert not User.objects.filter(email="another-admin@example.com").exists()

    def test_admin_create_rejects_when_member_limit_reached(
        self, api_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Colegio Lleno",
            slug="colegio-lleno",
            max_members=1,
            max_teachers=5,
        )
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("tenant-users-list"),
            {
                "email": "overflow@example.com",
                "password": "SecurePass123!",
                "first_name": "Overflow",
                "last_name": "Member",
                "role": User.Roles.STUDENT,
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400
        assert "detail" in response.data

    def test_admin_can_enable_disable_user(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Estado", slug="colegio-estado")
        assign_user_to_tenant(admin_user, tenant)
        target = create_user(
            email="toggle-user@example.com",
            username="toggle-user@example.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(target, tenant)
        target.is_active = False
        target.save(update_fields=["is_active"])
        api_client.force_authenticate(user=admin_user)

        enable_response = api_client.patch(
            reverse("tenant-users-detail", kwargs={"user_id": target.id}),
            {"is_active": True},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert enable_response.status_code == 200
        target.refresh_from_db()
        assert target.is_active is True

        disable_response = api_client.patch(
            reverse("tenant-users-detail", kwargs={"user_id": target.id}),
            {"is_active": False},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert disable_response.status_code == 200
        target.refresh_from_db()
        assert target.is_active is False

    def test_admin_cannot_toggle_user_from_another_tenant(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        tenant_a = Tenant.objects.create(name="Colegio Toggle A", slug="colegio-toggle-a")
        tenant_b = Tenant.objects.create(name="Colegio Toggle B", slug="colegio-toggle-b")

        assign_user_to_tenant(admin_user, tenant_a)
        target = create_user(
            email="outside-user@example.com",
            username="outside-user@example.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(target, tenant_b)
        api_client.force_authenticate(user=admin_user)

        response = api_client.patch(
            reverse("tenant-users-detail", kwargs={"user_id": target.id}),
            {"is_active": False},
            format="json",
            HTTP_X_TENANT_ID=str(tenant_a.public_id),
        )

        assert response.status_code == 404

    def test_admin_can_delete_user_in_own_tenant(
        self, api_client, admin_user, create_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Delete", slug="colegio-delete")
        assign_user_to_tenant(admin_user, tenant)
        target = create_user(
            email="delete-user@example.com",
            username="delete-user@example.com",
            role=User.Roles.TUTOR,
        )
        assign_user_to_tenant(target, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.delete(
            reverse("tenant-users-detail", kwargs={"user_id": target.id}),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 204
        assert not User.objects.filter(id=target.id).exists()

    def test_admin_cannot_delete_own_user(
        self, api_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Self", slug="colegio-self")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.delete(
            reverse("tenant-users-detail", kwargs={"user_id": admin_user.id}),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400

    def test_non_admin_cannot_manage_users(
        self, api_client, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Permisos", slug="colegio-permisos")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)

        response = api_client.get(
            reverse("tenant-users-list"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 403


@pytest.mark.django_db
class TestTenantSupportTicketsAPI:
    @patch("accounts.views.support.send_support_ticket_email")
    def test_admin_can_create_support_ticket_in_own_tenant(
        self,
        mock_send_support_email,
        api_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Soporte", slug="colegio-soporte")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("tenant-support-tickets"),
            {
                "subject": "Error al generar boletines",
                "message": "No puedo generar boletines del periodo actual y necesito ayuda.",
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        created_ticket = SupportTicket.objects.get(id=response.data["id"])
        assert created_ticket.tenant_id == tenant.id
        assert created_ticket.created_by_id == admin_user.id
        assert created_ticket.created_by_email == admin_user.email
        assert created_ticket.status == SupportTicket.Status.OPEN
        mock_send_support_email.assert_called_once_with(created_ticket)

    def test_support_tickets_are_shared_between_admins_same_tenant(
        self,
        api_client,
        admin_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Soporte Compartido",
            slug="colegio-soporte-compartido",
        )
        assign_user_to_tenant(admin_user, tenant)

        second_admin = create_user(
            email="admin-second@example.com",
            username="admin-second@example.com",
            role=User.Roles.ADMIN,
            is_staff=True,
            is_superuser=False,
        )
        assign_user_to_tenant(second_admin, tenant)

        first_ticket = SupportTicket.objects.create(
            tenant=tenant,
            created_by=admin_user,
            created_by_email=admin_user.email,
            subject="Incidente uno",
            message="Primer incidente de soporte.",
        )
        second_ticket = SupportTicket.objects.create(
            tenant=tenant,
            created_by=second_admin,
            created_by_email=second_admin.email,
            subject="Incidente dos",
            message="Segundo incidente de soporte.",
        )

        api_client.force_authenticate(user=admin_user)
        response = api_client.get(
            reverse("tenant-support-tickets"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        returned_ids = {item["id"] for item in response.data}
        assert first_ticket.id in returned_ids
        assert second_ticket.id in returned_ids

    def test_admin_cannot_read_support_tickets_from_other_tenant(
        self,
        api_client,
        admin_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Colegio A", slug="soporte-colegio-a")
        tenant_b = Tenant.objects.create(name="Colegio B", slug="soporte-colegio-b")

        assign_user_to_tenant(admin_user, tenant_a)

        admin_b = create_user(
            email="admin-b@example.com",
            username="admin-b@example.com",
            role=User.Roles.ADMIN,
            is_staff=True,
            is_superuser=False,
        )
        assign_user_to_tenant(admin_b, tenant_b)

        SupportTicket.objects.create(
            tenant=tenant_a,
            created_by=admin_user,
            created_by_email=admin_user.email,
            subject="Ticket A",
            message="Mensaje A de soporte.",
        )
        ticket_b = SupportTicket.objects.create(
            tenant=tenant_b,
            created_by=admin_b,
            created_by_email=admin_b.email,
            subject="Ticket B",
            message="Mensaje B de soporte.",
        )

        api_client.force_authenticate(user=admin_user)
        response = api_client.get(
            reverse("tenant-support-tickets"),
            HTTP_X_TENANT_ID=str(tenant_a.public_id),
        )

        assert response.status_code == 200
        returned_ids = {item["id"] for item in response.data}
        assert ticket_b.id not in returned_ids

    def test_non_admin_cannot_access_support_tickets(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Rol", slug="colegio-rol")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)

        response = api_client.get(
            reverse("tenant-support-tickets"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 403

    def test_support_ticket_create_requires_valid_fields(
        self,
        api_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Validacion", slug="colegio-validacion")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)

        response = api_client.post(
            reverse("tenant-support-tickets"),
            {
                "subject": "A",
                "message": "corto",
            },
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 400
        assert "subject" in response.data
        assert "message" in response.data


@pytest.mark.django_db
class TestContactMessageAPI:
    @patch("accounts.views.profile.verify_turnstile_token", return_value=True)
    def test_contact_message_accepts_habeas_data_subject(self, mock_turnstile, api_client):
        response = api_client.post(
            reverse("contact"),
            {
                "name": "Ana Pérez",
                "email": "ana@example.com",
                "subject": ContactMessage.Subject.HABEAS_DATA,
                "message": "Solicito la supresión y revocatoria de mis datos personales.",
                "legal_acceptance": True,
                "turnstile_token": "fake-token",
            },
            format="json",
        )

        assert response.status_code == 201, response.data
        assert ContactMessage.objects.filter(
            email="ana@example.com",
            subject=ContactMessage.Subject.HABEAS_DATA,
        ).exists()
