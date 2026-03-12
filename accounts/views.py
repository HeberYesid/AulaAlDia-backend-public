from django.utils import timezone
from django.utils.dateparse import parse_date
import logging
from django.db import transaction
from django.db.models import Q
from django.utils.decorators import method_decorator
from django.utils.text import slugify
from datetime import timedelta
from math import ceil
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions, serializers
from rest_framework.exceptions import AuthenticationFailed
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from django.conf import settings
from rest_framework_simplejwt.views import TokenRefreshView
from drf_spectacular.utils import (
    extend_schema,
    OpenApiParameter,
    OpenApiTypes,
    inline_serializer,
)

from django.contrib.auth import get_user_model

from .models import (
    EmailVerificationCode,
    ContactMessage,
    TeacherInvitationCode,
    Tenant,
    TenantAccessAudit,
    GlobalSupportAccessAudit,
    TenantCommercialAudit,
    TenantOperationAudit,
    TutorInvitationCode,
)
from .serializers import (
    RegisterSerializer,
    LoginSerializer,
    UserSerializer,
    VerifyCodeSerializer,
    ResendCodeSerializer,
    RegisterTeacherSerializer,
    RegisterTutorSerializer,
    ContactMessageSerializer,
    GoogleLoginSerializer,
    CompleteGoogleRegistrationSerializer,
    StudentTutorInvitationSerializer,
    CreateTenantSerializer,
    TenantMembershipSerializer,
    SelectTenantSerializer,
    TenantTokenRefreshSerializer,
    SupportAccessSessionSerializer,
    TenantCommercialConfigSerializer,
    UpdateTenantBrandingSerializer,
    UpdateTenantCommercialSerializer,
    TenantCommercialAuditSerializer,
    TenantOperationAuditSerializer,
)
from .utils import send_tutor_invitation_email, send_verification_code_email
from .tenant_context import resolve_invitation_tenant, resolve_request_tenant
from .ratelimit import (
    ratelimit_auth,
    ratelimit_strict_auth,
    ratelimit_email,
    apply_ratelimit,
    FAILED_LOGIN_ATTEMPT_LIMIT,
    clear_failed_login_attempts,
    get_failed_login_lockout_seconds,
    register_failed_login_attempt,
)
from .permissions import IsGlobalAdmin, IsStudent
from .tenant_context import resolve_active_tenant
from .jwt_utils import issue_tenant_scoped_tokens
from .audit import TenantOperationAuditMixin

User = get_user_model()
audit_logger = logging.getLogger("aulaaldia.audit")


def _request_ip_address(request):
    ip_address = request.META.get("HTTP_X_FORWARDED_FOR")
    if ip_address:
        return ip_address.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _auto_revoke_support_access(user, reason, request=None):
    previous_expires_at = user.support_access_expires_at
    if not user.is_global_admin or previous_expires_at is None:
        return False

    user.support_access_expires_at = None
    user.save(update_fields=["support_access_expires_at"])

    ip_address = _request_ip_address(request) if request else None
    user_agent = ""
    if request is not None:
        user_agent = request.META.get("HTTP_USER_AGENT", "")[:1000]

    GlobalSupportAccessAudit.objects.create(
        user=user,
        action=GlobalSupportAccessAudit.Action.REVOKE,
        reason=reason,
        previous_expires_at=previous_expires_at,
        new_expires_at=None,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    audit_logger.info(
        "support_access_auto_revoked",
        extra={
            "event": "support_access_auto_revoked",
            "user_id": user.id,
            "reason": reason,
            "previous_expires_at": previous_expires_at.isoformat()
            if previous_expires_at
            else None,
            "ip": ip_address,
        },
    )
    return True


def _failed_login_lockout_response(retry_after_seconds):
    wait_minutes = max(1, ceil(retry_after_seconds / 60))
    return Response(
        {
            "detail": (
                "Has superado el máximo de "
                f"{FAILED_LOGIN_ATTEMPT_LIMIT} intentos fallidos. "
                f"Intenta de nuevo en {wait_minutes} minutos."
            ),
            "error": "login_temporarily_locked",
            "retry_after": retry_after_seconds,
        },
        status=status.HTTP_429_TOO_MANY_REQUESTS,
    )


def _tenant_commercial_snapshot(tenant: Tenant) -> dict:
    return {
        "plan": tenant.plan,
        "max_subjects": tenant.max_subjects,
        "max_students": tenant.max_students,
        "max_teachers": tenant.max_teachers,
        "max_members": tenant.max_members,
    }


def _serialize_invitation_preview(invitation, role):
    tenant = resolve_invitation_tenant(invitation)
    if invitation is None or tenant is None or not invitation.is_valid():
        return None

    data = {
        "code": invitation.code,
        "role": role,
        "email": invitation.email,
        "tenant_id": str(tenant.public_id),
        "tenant_name": tenant.effective_display_name,
        "expires_at": invitation.expires_at,
    }

    if role == User.Roles.TUTOR and invitation.student_id:
        student_name = (
            f"{invitation.student.first_name} {invitation.student.last_name}"
        ).strip()
        data["student_name"] = student_name or invitation.student.email
        data["student_email"] = invitation.student.email

    return data


def _get_google_registration_invitation(code, email):
    normalized_code = code.strip().upper()
    normalized_email = email.lower().strip()

    for role, model in (
        (User.Roles.TEACHER, TeacherInvitationCode),
        (User.Roles.TUTOR, TutorInvitationCode),
    ):
        related_fields = ["tenant"]
        if role == User.Roles.TUTOR:
            related_fields.extend(["student", "student__tutor"])

        invitation = (
            model.objects.select_related(*related_fields)
            .filter(code=normalized_code)
            .first()
        )
        if invitation is None:
            continue

        if invitation.used:
            return None, None, "Este código de invitación ya ha sido utilizado."
        if not invitation.is_valid():
            return None, None, "Este código de invitación ha expirado."
        if invitation.email.lower() != normalized_email:
            return None, None, "Este código de invitación no corresponde a tu email."

        tenant = resolve_invitation_tenant(invitation)
        if tenant is None:
            return (
                None,
                None,
                "Este código de invitación no está asociado a una institución activa.",
            )

        if role == User.Roles.TUTOR:
            if not invitation.student_id:
                return (
                    None,
                    None,
                    "Esta invitación de acudiente no está vinculada a un estudiante.",
                )
            if (
                invitation.student.tutor_id
                and invitation.student.tutor.email.lower() != normalized_email
            ):
                return None, None, "El estudiante ya tiene un acudiente asociado."

        return role, invitation, None

    return None, None, "Código de invitación inválido."


def _tenant_branding_snapshot(tenant: Tenant) -> dict:
    return {
        "display_name": tenant.display_name,
        "sidebar_logo_url": tenant.sidebar_logo_url,
        "favicon_url": tenant.favicon_url,
        "primary_color": tenant.primary_color,
        "accent_color": tenant.accent_color,
    }


def _can_manage_tenant_branding(user, tenant: Tenant) -> bool:
    if not user or not user.is_authenticated:
        return False

    if user.is_global_admin and user.has_active_support_access():
        return True

    if user.tenant_id != tenant.id:
        return False

    return tenant.owner_id == user.id or user.role == User.Roles.ADMIN


@method_decorator(ratelimit_auth, name="post")
class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new user",
        description="Register a new user and send verification code.",
        request=RegisterSerializer,
        responses={
            201: OpenApiTypes.OBJECT,
        },
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Login",
        description="Login with email and password to get JWT tokens.",
        request=LoginSerializer,
        responses={200: LoginSerializer},
    )
    def post(self, request):
        email = request.data.get("email", "")
        client_ip = _request_ip_address(request)
        retry_after_seconds = get_failed_login_lockout_seconds(email, client_ip)
        if retry_after_seconds:
            return _failed_login_lockout_response(retry_after_seconds)

        serializer = LoginSerializer(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except AuthenticationFailed as exc:
            if exc.get_codes() == "invalid_credentials":
                retry_after_seconds = register_failed_login_attempt(email, client_ip)
                if retry_after_seconds:
                    return _failed_login_lockout_response(retry_after_seconds)
            raise

        clear_failed_login_attempts(email, client_ip)
        return Response(serializer.validated_data, status=status.HTTP_200_OK)


@method_decorator(ratelimit_strict_auth, name="post")
class VerifyCodeView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Verify email with 6-digit code",
        request=VerifyCodeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = VerifyCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = serializer.validated_data["user"]
        verification_code = serializer.validated_data["verification_code"]

        # Marcar el código como usado
        verification_code.mark_used()

        # Verificar el email del usuario
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])

        print(
            f"✅ Usuario {user.email} verificado exitosamente con código {verification_code.code}"
        )

        return Response(
            {"message": "Correo verificado exitosamente. Ya puedes iniciar sesión."},
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_email, name="post")
class ResendCodeView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Resend verification code",
        request=ResendCodeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = ResendCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"]
        user = User.objects.filter(email=email).first()

        if user and not user.is_email_verified:
            send_verification_code_email(user)

        return Response(
            {
                "message": "Si el email existe y no está verificado, recibirás un nuevo código de verificación."
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_auth, name="post")
class RegisterTeacherView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new teacher",
        request=RegisterTeacherSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = RegisterTeacherSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro de profesor exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(ratelimit_auth, name="post")
class RegisterTutorView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new caregiver",
        request=RegisterTutorSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = RegisterTutorSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro de acudiente exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


class TeacherInvitationDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, code):
        invitation = (
            TeacherInvitationCode.objects.select_related("tenant")
            .filter(code=code.strip().upper())
            .first()
        )
        data = _serialize_invitation_preview(invitation, User.Roles.TEACHER)
        if data is None:
            return Response(
                {"detail": "Invitación inválida o expirada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(data)


class TutorInvitationDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, code):
        invitation = (
            TutorInvitationCode.objects.select_related("tenant", "student")
            .filter(code=code.strip().upper())
            .first()
        )
        data = _serialize_invitation_preview(invitation, User.Roles.TUTOR)
        if data is None:
            return Response(
                {"detail": "Invitación inválida o expirada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(data)


class StudentTutorInvitationView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsStudent]

    def get(self, request):
        student = request.user
        pending_invitation = (
            TutorInvitationCode.objects.select_related("student")
            .filter(student=student, used=False, expires_at__gt=timezone.now())
            .order_by("-created_at")
            .first()
        )

        data = {
            "has_tutor": bool(student.tutor_id),
            "tutor": None,
            "pending_invitation": None,
        }

        if student.tutor_id:
            tutor_name = f"{student.tutor.first_name} {student.tutor.last_name}".strip()
            data["tutor"] = {
                "email": student.tutor.email,
                "name": tutor_name or student.tutor.email,
            }

        if pending_invitation:
            preview = _serialize_invitation_preview(
                pending_invitation, User.Roles.TUTOR
            )
            if preview:
                data["pending_invitation"] = {
                    "email": preview["email"],
                    "expires_at": preview["expires_at"],
                    "student_name": preview.get("student_name", ""),
                }

        return Response(data)

    def post(self, request):
        serializer = StudentTutorInvitationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        student = request.user
        if student.tutor_id:
            return Response(
                {"detail": "Ya tienes un acudiente asociado."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        tenant = resolve_active_tenant(request, student)
        if tenant is None:
            return Response(
                {
                    "detail": "Debes pertenecer a una institución activa para invitar acudientes."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"]
        pending_invitation = (
            TutorInvitationCode.objects.filter(
                student=student,
                used=False,
                expires_at__gt=timezone.now(),
            )
            .order_by("-created_at")
            .first()
        )

        expires_at = timezone.now() + timedelta(days=30)
        status_code = status.HTTP_201_CREATED
        message = "Invitación enviada correctamente al acudiente."

        if pending_invitation:
            if pending_invitation.email.lower() != email:
                return Response(
                    {
                        "detail": (
                            "Ya tienes una invitación pendiente para otro correo. Usa el mismo correo para reenviar."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            pending_invitation.code = TutorInvitationCode.generate_code()
            pending_invitation.created_by = student
            pending_invitation.tenant = tenant
            pending_invitation.expires_at = expires_at
            pending_invitation.student = student
            pending_invitation.save(
                update_fields=[
                    "code",
                    "created_by",
                    "tenant",
                    "expires_at",
                    "student",
                ]
            )
            invitation = pending_invitation
            status_code = status.HTTP_200_OK
            message = "Invitación reenviada correctamente al acudiente."
        else:
            invitation = TutorInvitationCode.objects.create(
                email=email,
                code=TutorInvitationCode.generate_code(),
                created_by=student,
                tenant=tenant,
                student=student,
                expires_at=expires_at,
            )

        send_tutor_invitation_email(invitation)

        return Response(
            {
                "message": message,
                "invitation": {
                    "email": invitation.email,
                    "expires_at": invitation.expires_at,
                },
            },
            status=status_code,
        )


class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Get current user",
        responses={200: UserSerializer},
    )
    def get(self, request):
        data = UserSerializer(request.user).data
        active_tenant = resolve_active_tenant(request, request.user)
        data["active_tenant_id"] = (
            str(active_tenant.public_id) if active_tenant else None
        )
        return Response(data)


class MyTenantsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="List my active tenants",
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        active_tenant = resolve_active_tenant(request, request.user)
        tenants = [active_tenant] if active_tenant else []

        return Response(
            {
                "active_tenant_id": str(active_tenant.public_id)
                if active_tenant
                else None,
                "tenants": TenantMembershipSerializer(
                    tenants,
                    many=True,
                    context={"user": request.user},
                ).data,
            }
        )


class SelectTenantView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Select active tenant",
        request=SelectTenantSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = SelectTenantSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tenant_public_id = serializer.validated_data["tenant_id"]

        tenant = Tenant.objects.filter(public_id=tenant_public_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        using_support_access = False
        if request.user.tenant_id != tenant.id:
            if (
                request.user.is_global_admin
                and request.user.has_active_support_access()
            ):
                using_support_access = True
            else:
                return Response(
                    {"detail": "No tienes acceso a ese tenant."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        request.user.active_tenant = tenant
        request.user.save(update_fields=["active_tenant"])

        ip_address = request.META.get("HTTP_X_FORWARDED_FOR")
        if ip_address:
            ip_address = ip_address.split(",")[0].strip()
        else:
            ip_address = request.META.get("REMOTE_ADDR")

        TenantAccessAudit.objects.create(
            user=request.user,
            tenant=tenant,
            action=TenantAccessAudit.Action.TENANT_SWITCH,
            ip_address=ip_address,
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
        )

        audit_logger.info(
            "tenant_switch",
            extra={
                "event": "tenant_switch",
                "user_id": request.user.id,
                "tenant_id": str(tenant.public_id),
                "via_support": using_support_access,
                "ip": ip_address,
            },
        )

        token_data = issue_tenant_scoped_tokens(request.user, tenant)

        return Response(
            {
                "refresh": token_data["refresh"],
                "access": token_data["access"],
                "active_tenant_id": str(tenant.public_id),
                "tenant_name": tenant.name,
                "message": "Tenant activo actualizado correctamente.",
            }
        )


class ProfileView(TenantOperationAuditMixin, APIView):
    """View para obtener y actualizar el perfil del usuario autenticado"""

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Get profile",
        responses={200: UserSerializer},
    )
    def get(self, request):
        """Obtener perfil del usuario"""
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    @extend_schema(
        summary="Update profile",
        request=UserSerializer,
        responses={200: UserSerializer},
    )
    def patch(self, request):
        """Actualizar perfil del usuario"""
        user = request.user
        serializer = UserSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        # Solo permitir actualizar first_name, last_name y session_timeout
        allowed_fields = ["first_name", "last_name", "session_timeout"]
        for field in request.data.keys():
            if field not in allowed_fields:
                return Response(
                    {"detail": "Solo puedes actualizar tu nombre y tiempo de sesión."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Validar session_timeout si se proporciona
        if "session_timeout" in request.data:
            timeout = request.data["session_timeout"]
            if not isinstance(timeout, int) or timeout < 5 or timeout > 120:
                return Response(
                    {
                        "session_timeout": [
                            "El timeout debe ser un número entre 5 y 120 minutos"
                        ]
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer.save()
        return Response(serializer.data)


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="3/m", method="POST", block=True),
    name="post",
)
class ChangePasswordView(APIView):
    """View para cambiar la contraseña del usuario autenticado"""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user = request.user
        current_password = request.data.get("current_password")
        new_password = request.data.get("new_password")

        if not current_password or not new_password:
            return Response(
                {
                    "detail": "Debes proporcionar tu contraseña actual y la nueva contraseña."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verificar contraseña actual
        if not user.check_password(current_password):
            return Response(
                {"current_password": ["La contraseña actual es incorrecta"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validar nueva contraseña
        if len(new_password) < 8:
            return Response(
                {"new_password": ["La contraseña debe tener al menos 8 caracteres"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cambiar contraseña
        user.set_password(new_password)
        user.save()

        _auto_revoke_support_access(
            user,
            reason="Revocación automática por cambio de contraseña.",
            request=request,
        )

        # Crear notificación de seguridad
        from courses.models import Notification
        from django.utils import timezone

        Notification.objects.create(
            user=user,
            notification_type="GENERAL",
            title=" Contraseña actualizada",
            message=f"Tu contraseña fue cambiada exitosamente el {timezone.now().strftime('%d/%m/%Y a las %H:%M')}. Si no fuiste tú, contacta al administrador inmediatamente.",
            is_read=False,
        )

        return Response(
            {"message": "Contraseña cambiada exitosamente"}, status=status.HTTP_200_OK
        )


@method_decorator(ratelimit_email, name="post")
class ForgotPasswordView(APIView):
    """Envía un código de verificación para recuperar contraseña"""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get("email", "").strip().lower()

        if not email:
            return Response(
                {"detail": "Debes ingresar tu correo electrónico para continuar."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            # Por seguridad, no revelamos si el email existe o no
            return Response(
                {"message": "Si el email existe, recibirás un código de verificación"},
                status=status.HTTP_200_OK,
            )

        # Enviar email con código de verificación
        send_verification_code_email(user, is_password_reset=True)

        return Response(
            {"message": "Si el email existe, recibirás un código de verificación"},
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_strict_auth, name="post")
class ResetPasswordView(APIView):
    """Restablece la contraseña usando el código de verificación"""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get("email", "").strip().lower()
        code = request.data.get("code", "").strip()
        new_password = request.data.get("new_password", "")

        if not all([email, code, new_password]):
            return Response(
                {
                    "detail": "Debes ingresar tu correo, el código de verificación y la nueva contraseña."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validar longitud de contraseña
        if len(new_password) < 8:
            return Response(
                {"detail": "La contraseña debe tener al menos 8 caracteres"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return Response(
                {"detail": "Código inválido o expirado"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Buscar código válido
        try:
            verification_code = EmailVerificationCode.objects.get(
                user=user, code=code, code_type="PASSWORD_RESET", is_used=False
            )

            if not verification_code.is_valid():
                return Response(
                    {"detail": "El código ha expirado. Solicita uno nuevo"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        except EmailVerificationCode.DoesNotExist:
            return Response(
                {"detail": "Código inválido o expirado"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cambiar contraseña
        user.set_password(new_password)
        user.save()

        _auto_revoke_support_access(
            user,
            reason="Revocación automática por restablecimiento de contraseña.",
            request=request,
        )

        # Marcar código como usado
        verification_code.mark_used()

        # Crear notificación de seguridad
        from courses.models import Notification

        Notification.objects.create(
            user=user,
            notification_type="GENERAL",
            title="🔐 Contraseña restablecida",
            message=f"Tu contraseña fue restablecida exitosamente el {timezone.now().strftime('%d/%m/%Y a las %H:%M')}. Si no fuiste tú, contacta al administrador inmediatamente.",
            is_read=False,
        )

        return Response(
            {
                "message": "Contraseña restablecida exitosamente. Ya puedes iniciar sesión"
            },
            status=status.HTTP_200_OK,
        )


class CheckUserExistsView(APIView):
    """
    Vista para verificar si un usuario existe en la plataforma por email.
    Útil para profesores que quieren saber si un estudiante ya tiene cuenta.
    """

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Check if user exists",
        parameters=[
            OpenApiParameter(name="email", type=str, required=True),
        ],
        responses={
            200: inline_serializer(
                name="UserExistsResponse",
                fields={
                    "exists": serializers.BooleanField(),
                    "email": serializers.EmailField(),
                    "first_name": serializers.CharField(),
                    "last_name": serializers.CharField(),
                    "role": serializers.CharField(),
                    "is_active": serializers.BooleanField(),
                    "is_verified": serializers.BooleanField(),
                },
            )
        },
    )
    def get(self, request):
        """
        Verifica si existe un usuario con el email proporcionado.
        Retorna información básica del usuario si existe.
        """
        email = request.query_params.get("email", "").strip().lower()

        if not email:
            return Response(
                {"detail": "El parámetro email es requerido"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(email=email)

            # Retornar información básica del usuario
            return Response(
                {
                    "exists": True,
                    "email": user.email,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "role": getattr(user, "role", "STUDENT"),
                    "is_active": user.is_active,
                    "is_verified": user.is_verified
                    if hasattr(user, "is_verified")
                    else True,
                },
                status=status.HTTP_200_OK,
            )

        except User.DoesNotExist:
            return Response(
                {"exists": False, "detail": "Usuario no encontrado"},
                status=status.HTTP_404_NOT_FOUND,
            )


class ContactMessageView(APIView):
    """
    Vista para recibir mensajes del formulario de contacto público.
    No requiere autenticación pero sí verificación de Turnstile.
    """

    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Send contact message",
        request=ContactMessageSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        """Crear un nuevo mensaje de contacto"""
        serializer = ContactMessageSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                {"error": "Datos inválidos", "details": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verificar Turnstile
        turnstile_token = serializer.validated_data.get("turnstile_token")

        # Obtener IP del cliente
        remote_ip = request.META.get("HTTP_X_FORWARDED_FOR")
        if remote_ip:
            remote_ip = remote_ip.split(",")[0].strip()
        else:
            remote_ip = request.META.get("REMOTE_ADDR")

        from .utils import verify_turnstile_token

        if not verify_turnstile_token(turnstile_token, remote_ip):
            return Response(
                {
                    "error": "Verificación de seguridad fallida. Por favor intenta de nuevo."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Guardar el mensaje en la base de datos
        contact_message = ContactMessage.objects.create(
            name=serializer.validated_data["name"],
            email=serializer.validated_data["email"],
            subject=serializer.validated_data["subject"],
            message=serializer.validated_data["message"],
        )

        # TODO: Opcionalmente enviar email de notificación al admin
        # send_contact_notification_email(contact_message)

        return Response(
            {
                "message": "Mensaje enviado exitosamente. Te responderemos pronto.",
                "id": contact_message.id,
            },
            status=status.HTTP_201_CREATED,
        )


class GoogleLoginView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Google Login",
        request=GoogleLoginSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["id_token"]

        try:
            client_id = getattr(settings, "GOOGLE_CLIENT_ID", None)
            print(f"🔍 Verifying Google Token. Client ID: {client_id}")

            # Specify the CLIENT_ID of the app that accesses the backend:
            # Added clock_skew_in_seconds to handle local dev time differences
            id_info = id_token.verify_oauth2_token(
                token, google_requests.Request(), client_id, clock_skew_in_seconds=300
            )

            # ID token is valid. Get the user's Google Account ID from the decoded token.
            email = id_info["email"].lower()
            first_name = id_info.get("given_name", "")
            last_name = id_info.get("family_name", "")

            user = User.objects.filter(email=email).first()
            is_new_user = not user

            if not user:
                tenant = resolve_request_tenant(request)
                if tenant is None:
                    return Response(
                        {
                            "detail": (
                                "Debes iniciar el registro desde una institución activa."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Create as STUDENT by default; role can be upgraded via
                # the complete-google-registration endpoint after authentication
                user = User.objects.create(
                    username=email,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    role=User.Roles.STUDENT,
                    is_email_verified=True,
                    tenant=tenant,
                    active_tenant=tenant,
                )
                user.set_unusable_password()
                user.save()

            # If user exists but wasn't verified, verify them now
            if not user.is_email_verified:
                user.is_email_verified = True
                user.save()

            # Capture previous login info before updating
            prev_last_login = user.last_login
            prev_last_login_ip = getattr(user, "last_login_ip", None)

            # Extract client IP
            client_ip = None
            forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
            if forwarded_for:
                client_ip = forwarded_for.split(",")[0].strip()
            else:
                client_ip = request.META.get("REMOTE_ADDR")

            # Update last login fields
            user.last_login = timezone.now()
            user.last_login_ip = client_ip
            user.save(update_fields=["last_login", "last_login_ip"])

            active_tenant = resolve_active_tenant(request, user)
            token_data = issue_tenant_scoped_tokens(user, active_tenant)

            return Response(
                {
                    "refresh": token_data["refresh"],
                    "access": token_data["access"],
                    "user": UserSerializer(user).data,
                    "active_tenant_id": token_data["active_tenant_id"],
                    "is_new_user": is_new_user,
                    "last_login_at": prev_last_login.isoformat()
                    if prev_last_login
                    else None,
                    "last_login_ip": prev_last_login_ip,
                }
            )

        except ValueError as e:
            # Invalid token
            print(f"❌ Google Token Verification Failed: {str(e)}")
            return Response(
                {
                    "detail": "La verificación con Google falló. Por favor, intenta de nuevo."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            print(f"❌ Google Login Error: {str(e)}")
            return Response(
                {
                    "detail": "Ocurrió un error inesperado al iniciar sesión con Google. Por favor, intenta de nuevo más tarde."
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class TenantTokenRefreshView(TokenRefreshView):
    serializer_class = TenantTokenRefreshSerializer


class CompleteGoogleRegistrationView(APIView):
    """
    Upgrades a Google-authenticated user's role only when a valid
    teacher/tutor invitation exists for the authenticated email.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = CompleteGoogleRegistrationSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        invitation_code = serializer.validated_data["invitation_code"]
        user = request.user
        role, invitation, error = _get_google_registration_invitation(
            invitation_code,
            user.email,
        )
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        tenant = resolve_invitation_tenant(invitation)
        request_tenant = resolve_request_tenant(request)
        if request_tenant and request_tenant.id != tenant.id:
            return Response(
                {"error": "Esta invitación pertenece a otra institución activa."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if user.tenant_id and user.tenant_id != tenant.id:
            return Response(
                {
                    "error": (
                        "Ya perteneces a otra institución y no puedes unirte a una segunda."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if role == User.Roles.TUTOR and invitation.student_id:
            student = invitation.student
            if student.tutor_id and student.tutor_id != user.id:
                return Response(
                    {"error": "El estudiante ya tiene un acudiente asociado."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        with transaction.atomic():
            user.role = role
            user.tenant = tenant
            user.active_tenant = tenant
            user.save(update_fields=["role", "tenant", "active_tenant"])

            if getattr(invitation, "tenant_id", None) != tenant.id:
                invitation.tenant = tenant
                invitation.save(update_fields=["tenant"])

            if role == User.Roles.TUTOR and invitation.student_id:
                if student.tutor_id != user.id:
                    student.tutor = user
                    student.save(update_fields=["tutor"])

            invitation.mark_used(user)

        return Response(
            {
                "message": f"Rol actualizado a {role} exitosamente.",
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class TenantProvisionView(APIView):
    """Creación manual de tenants para operación SaaS por super admin global."""

    permission_classes = [permissions.IsAuthenticated, IsGlobalAdmin]

    @extend_schema(
        summary="Create tenant manually (global admin)",
        request=CreateTenantSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        if not request.user.has_active_support_access():
            return Response(
                {"detail": "Tu acceso global de soporte no está activo o expiró."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = CreateTenantSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        name = serializer.validated_data["name"]
        requested_slug = serializer.validated_data.get("slug")
        owner_email = serializer.validated_data.get("owner_email")
        trial_days = serializer.validated_data.get("trial_days", 14)

        base_slug = requested_slug or slugify(name)
        if not base_slug:
            return Response(
                {"detail": "No se pudo generar un slug válido para el tenant."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        slug = base_slug
        suffix = 1
        while Tenant.objects.filter(slug=slug).exists():
            suffix += 1
            slug = f"{base_slug}-{suffix}"

        owner = None
        if owner_email:
            owner = User.objects.filter(email=owner_email).first()
            if not owner:
                return Response(
                    {"detail": "No existe un usuario con owner_email."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if owner.tenant_id:
                return Response(
                    {
                        "detail": "El usuario owner_email ya pertenece a una institución."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        tenant = Tenant.objects.create(
            name=name,
            slug=slug,
            owner=owner,
            status=Tenant.Status.TRIAL,
            trial_ends_at=timezone.now() + timedelta(days=trial_days),
        )

        if owner:
            owner.tenant = tenant
            owner.active_tenant = tenant
            owner.save(update_fields=["tenant", "active_tenant"])

        return Response(
            {
                "id": tenant.id,
                "public_id": str(tenant.public_id),
                "name": tenant.name,
                "slug": tenant.slug,
                "status": tenant.status,
                "owner_email": owner.email if owner else None,
                "trial_ends_at": tenant.trial_ends_at,
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="20/m", method="PATCH", block=True),
    name="patch",
)
class TenantCommercialConfigView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsGlobalAdmin]

    @extend_schema(
        summary="Get tenant commercial config (global admin)",
        parameters=[
            OpenApiParameter(
                name="tenant_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        responses={200: TenantCommercialConfigSerializer},
    )
    def get(self, request, tenant_id):
        if not request.user.has_active_support_access():
            return Response(
                {"detail": "Tu acceso global de soporte no está activo o expiró."},
                status=status.HTTP_403_FORBIDDEN,
            )

        tenant = Tenant.objects.filter(public_id=tenant_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(TenantCommercialConfigSerializer(tenant).data)

    @extend_schema(
        summary="Update tenant plan/quotas (global admin)",
        parameters=[
            OpenApiParameter(
                name="tenant_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        request=UpdateTenantCommercialSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def patch(self, request, tenant_id):
        if not request.user.has_active_support_access():
            return Response(
                {"detail": "Tu acceso global de soporte no está activo o expiró."},
                status=status.HTTP_403_FORBIDDEN,
            )

        tenant = Tenant.objects.filter(public_id=tenant_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = UpdateTenantCommercialSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        validated = serializer.validated_data
        previous_data = _tenant_commercial_snapshot(tenant)
        usage = {
            "max_subjects": tenant.current_subjects_count(),
            "max_students": tenant.current_students_count(),
            "max_teachers": tenant.current_teachers_count(),
            "max_members": tenant.current_members_count(),
        }

        plan = validated.get("plan", tenant.plan)
        reset_to_plan_defaults = validated.get("reset_to_plan_defaults", False)

        tenant.plan = plan
        if reset_to_plan_defaults:
            tenant.apply_plan_defaults(plan=plan)

        for field in ["max_subjects", "max_students", "max_teachers", "max_members"]:
            if field in validated:
                setattr(tenant, field, validated[field])

        quota_errors = {}
        quota_labels = {
            "max_subjects": "materias",
            "max_students": "estudiantes activos",
            "max_teachers": "docentes activos",
            "max_members": "miembros activos",
        }
        for field, current in usage.items():
            limit = getattr(tenant, field)
            if limit is None or limit <= 0:
                continue
            if limit < current:
                quota_errors[field] = [
                    f"No puedes establecer un límite de {limit} porque el tenant ya tiene {current} {quota_labels[field]}."
                ]

        if quota_errors:
            return Response(quota_errors, status=status.HTTP_400_BAD_REQUEST)

        tenant.save(
            update_fields=[
                "plan",
                "max_subjects",
                "max_students",
                "max_teachers",
                "max_members",
                "updated_at",
            ]
        )

        new_data = _tenant_commercial_snapshot(tenant)

        TenantCommercialAudit.objects.create(
            actor=request.user,
            tenant=tenant,
            action=TenantCommercialAudit.Action.UPDATE,
            reason=validated["reason"],
            previous_data=previous_data,
            new_data=new_data,
            ip_address=_request_ip_address(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
        )

        audit_logger.info(
            "tenant_commercial_config_updated",
            extra={
                "event": "tenant_commercial_config_updated",
                "actor_user_id": request.user.id,
                "tenant_id": str(tenant.public_id),
                "reason": validated["reason"],
                "previous_data": previous_data,
                "new_data": new_data,
                "ip": _request_ip_address(request),
            },
        )

        return Response(
            {
                "message": "Configuración comercial actualizada correctamente.",
                "tenant": TenantCommercialConfigSerializer(tenant).data,
            },
            status=status.HTTP_200_OK,
        )


class TenantCommercialAuditListView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsGlobalAdmin]

    @extend_schema(
        summary="List tenant commercial audits (global admin)",
        parameters=[
            OpenApiParameter(
                name="tenant_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
            ),
            OpenApiParameter(
                name="limit",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Cantidad máxima de registros (1-100, default 20)",
            ),
            OpenApiParameter(
                name="offset",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Desplazamiento para paginación (>=0)",
            ),
            OpenApiParameter(
                name="actor_email",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por email del actor (contains, case-insensitive)",
            ),
            OpenApiParameter(
                name="action",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por acción de auditoría (ej. UPDATE)",
            ),
            OpenApiParameter(
                name="order",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Orden por fecha: desc (default) o asc",
            ),
            OpenApiParameter(
                name="date_from",
                type=OpenApiTypes.DATE,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Fecha inicial (YYYY-MM-DD)",
            ),
            OpenApiParameter(
                name="date_to",
                type=OpenApiTypes.DATE,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Fecha final (YYYY-MM-DD)",
            ),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, tenant_id):
        if not request.user.has_active_support_access():
            return Response(
                {"detail": "Tu acceso global de soporte no está activo o expiró."},
                status=status.HTTP_403_FORBIDDEN,
            )

        tenant = Tenant.objects.filter(public_id=tenant_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            limit = int(request.query_params.get("limit", 20))
        except (TypeError, ValueError):
            return Response(
                {"limit": ["Debes enviar un número entero válido."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if limit < 1 or limit > 100:
            return Response(
                {"limit": ["El límite debe estar entre 1 y 100."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            offset = int(request.query_params.get("offset", 0))
        except (TypeError, ValueError):
            return Response(
                {"offset": ["Debes enviar un número entero válido."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if offset < 0:
            return Response(
                {"offset": ["El offset debe ser mayor o igual a 0."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = TenantCommercialAudit.objects.filter(tenant=tenant)

        actor_email = request.query_params.get("actor_email", "").strip()
        if actor_email:
            queryset = queryset.filter(actor__email__icontains=actor_email)

        action = request.query_params.get("action", "").strip()
        if action:
            queryset = queryset.filter(action=action)

        order = request.query_params.get("order", "desc").strip().lower()
        if order not in {"asc", "desc"}:
            return Response(
                {"order": ["El orden debe ser 'asc' o 'desc'."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        date_from_raw = request.query_params.get("date_from", "").strip()
        if date_from_raw:
            try:
                date_from = parse_date(date_from_raw)
            except ValueError:
                date_from = None
            if not date_from:
                return Response(
                    {"date_from": ["Formato inválido. Usa YYYY-MM-DD."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(created_at__date__gte=date_from)

        date_to_raw = request.query_params.get("date_to", "").strip()
        if date_to_raw:
            try:
                date_to = parse_date(date_to_raw)
            except ValueError:
                date_to = None
            if not date_to:
                return Response(
                    {"date_to": ["Formato inválido. Usa YYYY-MM-DD."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(created_at__date__lte=date_to)

        order_field = "created_at" if order == "asc" else "-created_at"
        queryset = queryset.order_by(order_field)
        total_count = queryset.count()
        page_queryset = queryset[offset : offset + limit]
        page_count = len(page_queryset)
        next_offset = offset + limit if (offset + limit) < total_count else None
        previous_offset = max(0, offset - limit) if offset > 0 else None

        return Response(
            {
                "tenant_id": str(tenant.public_id),
                "count": page_count,
                "total_count": total_count,
                "limit": limit,
                "offset": offset,
                "next_offset": next_offset,
                "previous_offset": previous_offset,
                "results": TenantCommercialAuditSerializer(
                    page_queryset, many=True
                ).data,
            }
        )


class TenantOperationAuditListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="List tenant operation audits (tenant admin)",
        parameters=[
            OpenApiParameter(
                name="limit",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Cantidad máxima de registros (1-100, default 20)",
            ),
            OpenApiParameter(
                name="offset",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Desplazamiento para paginación (>=0)",
            ),
            OpenApiParameter(
                name="actor_email",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por email del actor (contains, case-insensitive)",
            ),
            OpenApiParameter(
                name="category",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por categoría de auditoría",
            ),
            OpenApiParameter(
                name="action",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por acción registrada",
            ),
            OpenApiParameter(
                name="method",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filtra por método HTTP",
            ),
            OpenApiParameter(
                name="search",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Busca por summary, path o view_name",
            ),
            OpenApiParameter(
                name="order",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Orden por fecha: desc (default) o asc",
            ),
            OpenApiParameter(
                name="date_from",
                type=OpenApiTypes.DATE,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Fecha inicial (YYYY-MM-DD)",
            ),
            OpenApiParameter(
                name="date_to",
                type=OpenApiTypes.DATE,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Fecha final (YYYY-MM-DD)",
            ),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        if getattr(request.user, "role", None) != User.Roles.ADMIN:
            return Response(
                {"detail": "Esta vista está disponible solo para administradores."},
                status=status.HTTP_403_FORBIDDEN,
            )

        tenant = resolve_active_tenant(request, request.user)
        if tenant is None:
            return Response(
                {"detail": "No se pudo resolver el tenant activo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            limit = int(request.query_params.get("limit", 20))
        except (TypeError, ValueError):
            return Response(
                {"limit": ["Debes enviar un número entero válido."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if limit < 1 or limit > 100:
            return Response(
                {"limit": ["El límite debe estar entre 1 y 100."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            offset = int(request.query_params.get("offset", 0))
        except (TypeError, ValueError):
            return Response(
                {"offset": ["Debes enviar un número entero válido."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if offset < 0:
            return Response(
                {"offset": ["El offset debe ser mayor o igual a 0."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order = request.query_params.get("order", "desc").strip().lower()
        if order not in {"asc", "desc"}:
            return Response(
                {"order": ["El orden debe ser 'asc' o 'desc'."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = TenantOperationAudit.objects.select_related(
            "actor", "tenant"
        ).filter(tenant=tenant)

        actor_email = request.query_params.get("actor_email", "").strip()
        if actor_email:
            queryset = queryset.filter(actor_email__icontains=actor_email)

        category = request.query_params.get("category", "").strip()
        if category:
            queryset = queryset.filter(category=category)

        action = request.query_params.get("action", "").strip()
        if action:
            queryset = queryset.filter(action=action)

        method = request.query_params.get("method", "").strip().upper()
        if method:
            queryset = queryset.filter(method=method)

        search = request.query_params.get("search", "").strip()
        if search:
            queryset = queryset.filter(
                Q(summary__icontains=search)
                | Q(path__icontains=search)
                | Q(view_name__icontains=search)
            )

        date_from_raw = request.query_params.get("date_from", "").strip()
        if date_from_raw:
            try:
                date_from = parse_date(date_from_raw)
            except ValueError:
                date_from = None
            if not date_from:
                return Response(
                    {"date_from": ["Formato inválido. Usa YYYY-MM-DD."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(created_at__date__gte=date_from)

        date_to_raw = request.query_params.get("date_to", "").strip()
        if date_to_raw:
            try:
                date_to = parse_date(date_to_raw)
            except ValueError:
                date_to = None
            if not date_to:
                return Response(
                    {"date_to": ["Formato inválido. Usa YYYY-MM-DD."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(created_at__date__lte=date_to)

        queryset = queryset.order_by("created_at" if order == "asc" else "-created_at")
        total_count = queryset.count()
        page_queryset = queryset[offset : offset + limit]
        page_count = len(page_queryset)
        next_offset = offset + limit if (offset + limit) < total_count else None
        previous_offset = max(0, offset - limit) if offset > 0 else None

        return Response(
            {
                "tenant_id": str(tenant.public_id),
                "count": page_count,
                "total_count": total_count,
                "limit": limit,
                "offset": offset,
                "next_offset": next_offset,
                "previous_offset": previous_offset,
                "results": TenantOperationAuditSerializer(
                    page_queryset, many=True
                ).data,
            }
        )


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="20/m", method="PATCH", block=True),
    name="patch",
)
class TenantBrandingConfigView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Get tenant branding config",
        parameters=[
            OpenApiParameter(
                name="tenant_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, tenant_id):
        tenant = Tenant.objects.filter(public_id=tenant_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not _can_manage_tenant_branding(request.user, tenant):
            return Response(
                {"detail": "No tienes permisos para ver el branding de este tenant."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response(
            {
                "tenant_id": str(tenant.public_id),
                "tenant_name": tenant.name,
                "branding": _tenant_branding_snapshot(tenant),
            }
        )

    @extend_schema(
        summary="Update tenant branding config",
        parameters=[
            OpenApiParameter(
                name="tenant_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        request=UpdateTenantBrandingSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def patch(self, request, tenant_id):
        tenant = Tenant.objects.filter(public_id=tenant_id).first()
        if not tenant:
            return Response(
                {"detail": "Tenant no encontrado."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not _can_manage_tenant_branding(request.user, tenant):
            return Response(
                {
                    "detail": "No tienes permisos para actualizar el branding de este tenant."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = UpdateTenantBrandingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        previous_data = _tenant_branding_snapshot(tenant)
        for field in [
            "display_name",
            "sidebar_logo_url",
            "favicon_url",
            "primary_color",
            "accent_color",
        ]:
            if field in validated:
                setattr(tenant, field, validated[field])

        tenant.save(
            update_fields=[
                "display_name",
                "sidebar_logo_url",
                "favicon_url",
                "primary_color",
                "accent_color",
                "updated_at",
            ]
        )

        new_data = _tenant_branding_snapshot(tenant)
        audit_logger.info(
            "tenant_branding_updated",
            extra={
                "event": "tenant_branding_updated",
                "actor_user_id": request.user.id,
                "tenant_id": str(tenant.public_id),
                "previous_data": previous_data,
                "new_data": new_data,
                "ip": _request_ip_address(request),
            },
        )

        return Response(
            {
                "message": "Branding actualizado correctamente.",
                "tenant_id": str(tenant.public_id),
                "branding": new_data,
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="10/m", method="POST", block=True),
    name="post",
)
class SupportAccessSessionView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsGlobalAdmin]

    @extend_schema(
        summary="Manage global support access session (break-glass)",
        request=SupportAccessSessionSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = SupportAccessSessionSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        action = serializer.validated_data["action"]
        reason = serializer.validated_data["reason"]
        duration_minutes = serializer.validated_data.get("duration_minutes")
        previous_expires_at = request.user.support_access_expires_at

        if action == "REVOKE":
            request.user.support_access_expires_at = None
            request.user.save(update_fields=["support_access_expires_at"])

            GlobalSupportAccessAudit.objects.create(
                user=request.user,
                action=GlobalSupportAccessAudit.Action.REVOKE,
                reason=reason,
                previous_expires_at=previous_expires_at,
                new_expires_at=None,
                ip_address=_request_ip_address(request),
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
            )

            audit_logger.info(
                "support_access_revoked",
                extra={
                    "event": "support_access_revoked",
                    "user_id": request.user.id,
                    "reason": reason,
                    "previous_expires_at": previous_expires_at.isoformat()
                    if previous_expires_at
                    else None,
                    "ip": _request_ip_address(request),
                },
            )

            return Response(
                {
                    "message": "Acceso global revocado correctamente.",
                    "support_access_expires_at": None,
                    "is_support_access_active": False,
                }
            )

        new_expires_at = timezone.now() + timedelta(minutes=duration_minutes)
        request.user.support_access_expires_at = new_expires_at
        request.user.save(update_fields=["support_access_expires_at"])

        is_extend = previous_expires_at and previous_expires_at > timezone.now()
        audit_action = (
            GlobalSupportAccessAudit.Action.EXTEND
            if is_extend
            else GlobalSupportAccessAudit.Action.ACTIVATE
        )

        GlobalSupportAccessAudit.objects.create(
            user=request.user,
            action=audit_action,
            reason=reason,
            previous_expires_at=previous_expires_at,
            new_expires_at=new_expires_at,
            ip_address=_request_ip_address(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
        )

        audit_logger.info(
            "support_access_activated",
            extra={
                "event": "support_access_activated",
                "user_id": request.user.id,
                "audit_action": audit_action,
                "reason": reason,
                "previous_expires_at": previous_expires_at.isoformat()
                if previous_expires_at
                else None,
                "new_expires_at": new_expires_at.isoformat(),
                "ip": _request_ip_address(request),
            },
        )

        return Response(
            {
                "message": "Acceso global activado correctamente.",
                "support_access_expires_at": new_expires_at,
                "is_support_access_active": True,
            }
        )

    @extend_schema(
        summary="Get global support access status",
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        expires_at = request.user.support_access_expires_at
        is_active = request.user.has_active_support_access()
        return Response(
            {
                "is_support_access_active": is_active,
                "support_access_expires_at": expires_at,
                "is_global_admin": request.user.is_global_admin,
            }
        )
