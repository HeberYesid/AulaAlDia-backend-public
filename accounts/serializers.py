from typing import Any
import logging
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.exceptions import InvalidToken

from .utils import send_verification_code_email, verify_turnstile_token, get_client_ip
from .models import (
    ContactMessage,
    SupportTicket,
    TeacherInvitationCode,
    Tenant,
    TenantCommercialAudit,
    TenantOperationAudit,
    TenantAccessAudit,
    TutorInvitationCode,
)
from .tenant_context import (
    resolve_active_tenant,
    resolve_invitation_tenant,
    resolve_request_tenant,
)
from .jwt_utils import issue_tenant_scoped_tokens, tenant_claim_value, NULL_TENANT_CLAIM
from .ratelimit import clear_failed_login_attempts
from .validators import validate_password_strength

User = get_user_model()
logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("aulaaldia.audit")
ADMIN_MANAGED_USER_ROLES = (
    User.Roles.TEACHER,
    User.Roles.TUTOR,
    User.Roles.STUDENT,
)


def _validate_admin_managed_user_limits(tenant, role):
    if tenant is None:
        raise serializers.ValidationError(
            {"tenant": "No se pudo resolver una institución activa para la operación."}
        )

    if tenant.is_member_limit_reached():
        raise serializers.ValidationError(
            {
                "detail": (
                    "No se pueden crear o habilitar más usuarios porque la institución "
                    "alcanzó su límite de miembros activos."
                )
            }
        )

    if role == User.Roles.TEACHER and tenant.is_teacher_limit_reached():
        raise serializers.ValidationError(
            {
                "detail": (
                    "No se pueden crear o habilitar más docentes porque la institución "
                    "alcanzó su límite de docentes activos."
                )
            }
        )


def _validate_turnstile_for_email(email, turnstile_token, request):
    remote_ip = get_client_ip(request)
    preview = (turnstile_token or "")[:20]
    logger.debug("Validando Turnstile - Token: %s... | IP: %s", preview, remote_ip)

    if not verify_turnstile_token(turnstile_token, remote_ip):
        logger.warning("Turnstile falló para %s", email)
        raise serializers.ValidationError(
            {"turnstile_token": "Verificación de seguridad fallida. Intenta de nuevo."}
        )

    logger.debug("Turnstile validado correctamente para %s", email)


def _capture_legal_consent(attrs, request):
    if attrs.get("legal_acceptance") is not True:
        raise serializers.ValidationError(
            {
                "legal_acceptance": (
                    "Debes aceptar la política de privacidad, términos y habeas data para continuar."
                )
            }
        )

    attrs["legal_consent_version"] = settings.LEGAL_CONSENT_VERSION
    attrs["legal_consent_accepted_at"] = timezone.now()
    attrs["legal_consent_ip"] = get_client_ip(request)
    attrs["legal_consent_user_agent"] = (
        request.META.get("HTTP_USER_AGENT", "")[:1000] if request else ""
    )
    return attrs


def _validate_tenant_scoped_registration(attrs, request):
    email = attrs.get("email", "").lower().strip()
    turnstile_token = attrs.get("turnstile_token")

    if User.objects.filter(email=email).exists():
        raise serializers.ValidationError({"email": "Este email ya está registrado."})

    tenant = resolve_request_tenant(request)
    if tenant is None:
        raise serializers.ValidationError(
            {"tenant": "Debes registrar el usuario desde una institución activa."}
        )

    _capture_legal_consent(attrs, request)
    _validate_turnstile_for_email(email, turnstile_token, request)
    attrs["email"] = email
    attrs["tenant"] = tenant
    return attrs


def _validate_invitation_registration(attrs, request, invitation_model):
    email = attrs.get("email", "").lower().strip()
    turnstile_token = attrs.get("turnstile_token")
    invitation_code = attrs.get("invitation_code", "").strip().upper()

    if User.objects.filter(email=email).exists():
        raise serializers.ValidationError({"email": "Este email ya está registrado."})

    _capture_legal_consent(attrs, request)
    _validate_turnstile_for_email(email, turnstile_token, request)

    related_fields = ["tenant"]
    if invitation_model is TutorInvitationCode:
        related_fields.extend(["student", "student__tutor"])

    invitation = (
        invitation_model.objects.select_related(*related_fields)
        .filter(code=invitation_code)
        .first()
    )
    if invitation is None:
        raise serializers.ValidationError(
            {"invitation_code": "Código de invitación inválido."}
        )

    if invitation.used:
        raise serializers.ValidationError(
            {"invitation_code": "Este código ya ha sido utilizado."}
        )

    if not invitation.is_valid():
        raise serializers.ValidationError(
            {"invitation_code": "Este código ha expirado."}
        )

    if invitation.email.lower() != email:
        raise serializers.ValidationError(
            {"email": "Este email no corresponde al código de invitación."}
        )

    tenant = resolve_invitation_tenant(invitation)
    if tenant is None:
        raise serializers.ValidationError(
            {
                "invitation_code": (
                    "El código de invitación no está asociado a una institución activa."
                )
            }
        )

    request_tenant = resolve_request_tenant(request)
    if request_tenant and request_tenant.id != tenant.id:
        raise serializers.ValidationError(
            {
                "invitation_code": (
                    "Esta invitación pertenece a otra institución activa."
                )
            }
        )

    if invitation_model is TutorInvitationCode:
        if not invitation.student_id:
            raise serializers.ValidationError(
                {
                    "invitation_code": (
                        "Esta invitación de acudiente no está vinculada a un estudiante."
                    )
                }
            )

        if (
            invitation.student.tutor_id
            and invitation.student.tutor.email.lower() != email
        ):
            raise serializers.ValidationError(
                {"invitation_code": ("El estudiante ya tiene un acudiente asociado.")}
            )

    attrs["email"] = email
    attrs["invitation"] = invitation
    attrs["tenant"] = tenant
    return attrs


def _create_tenant_scoped_user(validated_data, role, *, send_verification=True):
    validated_data.pop("turnstile_token", None)
    validated_data.pop("legal_acceptance", None)
    tenant = validated_data.pop("tenant")
    legal_consent_version = validated_data.pop("legal_consent_version", "")
    legal_consent_accepted_at = validated_data.pop("legal_consent_accepted_at", None)
    legal_consent_ip = validated_data.pop("legal_consent_ip", None)
    legal_consent_user_agent = validated_data.pop("legal_consent_user_agent", "")

    email = validated_data["email"].lower().strip()
    password = validated_data["password"]
    first_name = validated_data.get("first_name", "")
    last_name = validated_data.get("last_name", "")

    user = User(
        username=email,
        email=email,
        first_name=first_name,
        last_name=last_name,
        role=role,
        tenant=tenant,
        active_tenant=tenant,
        legal_consent_version=legal_consent_version,
        legal_consent_accepted_at=legal_consent_accepted_at,
        legal_consent_ip=legal_consent_ip,
        legal_consent_user_agent=legal_consent_user_agent,
    )
    user.set_password(password)
    user.is_active = True
    user.is_email_verified = False
    user.save()

    if send_verification:
        send_verification_code_email(user)
    return user


def _create_invited_user(validated_data, role):
    invitation = validated_data.pop("invitation")
    validated_data.pop("invitation_code", None)

    with transaction.atomic():
        user = _create_tenant_scoped_user(
            validated_data,
            role,
            send_verification=False,
        )

        tenant = user.tenant
        invitation_updates = []
        if getattr(invitation, "tenant_id", None) != tenant.id:
            invitation.tenant = tenant
            invitation_updates.append("tenant")
        if invitation_updates:
            invitation.save(update_fields=invitation_updates)

        if role == User.Roles.TUTOR and invitation.student_id:
            student = invitation.student
            if student.tutor_id != user.id:
                student.tutor = user
                student.save(update_fields=["tutor"])

        invitation.mark_used(user)

    send_verification_code_email(user)
    return user


class UserSerializer(serializers.ModelSerializer):
    is_verified = serializers.BooleanField(source="is_email_verified", read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    is_global_admin = serializers.BooleanField(read_only=True)
    support_access_expires_at = serializers.DateTimeField(read_only=True)
    active_tenant_id = serializers.UUIDField(
        source="active_tenant.public_id", read_only=True
    )
    tutor_email = serializers.EmailField(source="tutor.email", read_only=True)
    tutor_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "username",
            "first_name",
            "last_name",
            "role",
            "is_email_verified",
            "is_verified",
            "is_active",
            "session_timeout",
            "is_global_admin",
            "support_access_expires_at",
            "active_tenant_id",
            "tutor_email",
            "tutor_name",
        ]

    def get_tutor_name(self, obj):
        tutor = getattr(obj, "tutor", None)
        if not tutor:
            return ""

        full_name = f"{tutor.first_name} {tutor.last_name}".strip()
        return full_name or tutor.email


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, validators=[validate_password_strength]
    )
    role = serializers.ChoiceField(
        choices=[User.Roles.STUDENT], default=User.Roles.STUDENT
    )
    legal_acceptance = serializers.BooleanField(write_only=True, required=True)
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "role",
            "legal_acceptance",
            "turnstile_token",
        ]

    def validate(self, attrs):
        request = self.context.get("request")
        return _validate_tenant_scoped_registration(attrs, request)

    def create(self, validated_data):
        role = validated_data.get("role", User.Roles.STUDENT)
        return _create_tenant_scoped_user(validated_data, role)


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, attrs: dict) -> dict:
        email = attrs.get("email", "").lower().strip()
        password = attrs.get("password")
        request = self.context.get("request")

        client_ip = None
        if request:
            forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
            if forwarded_for:
                client_ip = forwarded_for.split(",")[0].strip()
            else:
                client_ip = request.META.get("REMOTE_ADDR")

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            audit_logger.warning(
                "login_failed",
                extra={
                    "event": "login_failed",
                    "reason": "user_not_found",
                    "email": email,
                    "ip": client_ip,
                },
            )
            raise AuthenticationFailed(
                "Credenciales inválidas.", code="invalid_credentials"
            )

        if not user.check_password(password):
            audit_logger.warning(
                "login_failed",
                extra={
                    "event": "login_failed",
                    "reason": "invalid_password",
                    "user_id": user.id,
                    "email": email,
                    "ip": client_ip,
                },
            )
            raise AuthenticationFailed(
                "Credenciales inválidas.", code="invalid_credentials"
            )

        clear_failed_login_attempts(email, client_ip)

        if not user.is_email_verified:
            audit_logger.warning(
                "login_failed",
                extra={
                    "event": "login_failed",
                    "reason": "email_not_verified",
                    "user_id": user.id,
                    "email": email,
                    "ip": client_ip,
                },
            )
            raise AuthenticationFailed(
                "Debes verificar tu correo con el código de 6 dígitos para iniciar sesión.",
                code="email_not_verified",
            )

        # Capture previous login info before updating
        prev_last_login = user.last_login
        prev_last_login_ip = user.last_login_ip

        # Update last login fields
        user.last_login = timezone.now()
        user.last_login_ip = client_ip
        user.save(update_fields=["last_login", "last_login_ip"])

        active_tenant = resolve_active_tenant(request, user) if request else None
        audit_logger.info(
            "login_success",
            extra={
                "event": "login_success",
                "user_id": user.id,
                "tenant_id": str(active_tenant.public_id) if active_tenant else None,
                "ip": client_ip,
            },
        )

        if active_tenant:
            TenantAccessAudit.objects.create(
                user=user,
                tenant=active_tenant,
                action=TenantAccessAudit.Action.LOGIN,
                ip_address=client_ip,
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000]
                if request
                else "",
            )

        token_data = issue_tenant_scoped_tokens(user, active_tenant)
        data: dict[str, Any] = {
            "refresh": token_data["refresh"],
            "access": token_data["access"],
            "user": UserSerializer(user).data,
            "active_tenant_id": token_data["active_tenant_id"],
            "last_login_at": prev_last_login.isoformat() if prev_last_login else None,
            "last_login_ip": prev_last_login_ip,
        }
        return data


class TenantTokenRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)

        raw_refresh = attrs.get("refresh")
        if not raw_refresh:
            return data

        refresh = RefreshToken(raw_refresh)
        user_id = refresh.get("user_id")
        user = User.objects.filter(id=user_id).first()
        if not user:
            raise InvalidToken("Token inválido para el usuario.")

        request = self.context.get("request")
        active_tenant = resolve_active_tenant(request, user) if request else None
        current_claim = tenant_claim_value(active_tenant)
        token_claim = refresh.get("tenant_id")

        if token_claim is not None and token_claim != current_claim:
            audit_logger.warning(
                "token_refresh_rejected",
                extra={
                    "event": "token_refresh_rejected",
                    "reason": "tenant_mismatch",
                    "user_id": user.id,
                    "token_tenant": token_claim,
                    "active_tenant": current_claim,
                },
            )
            raise InvalidToken(
                "El token de refresh pertenece a una institución distinta a la institución activa."
            )

        effective_claim = token_claim if token_claim is not None else current_claim

        access_token = refresh.access_token
        access_token["tenant_id"] = effective_claim
        data["access"] = str(access_token)
        data["active_tenant_id"] = (
            None if effective_claim == NULL_TENANT_CLAIM else effective_claim
        )

        return data


class VerifyCodeSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(max_length=6, min_length=6)

    def validate(self, attrs):
        email = attrs.get("email", "").lower().strip()
        code = attrs.get("code", "").strip()

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            raise serializers.ValidationError("Código inválido o expirado.")

        # Buscar el código más reciente no usado
        from .models import EmailVerificationCode

        verification_code = EmailVerificationCode.objects.filter(
            user=user, code=code, is_used=False
        ).first()

        if not verification_code:
            raise serializers.ValidationError("Código inválido o expirado.")

        if not verification_code.is_valid():
            raise serializers.ValidationError("Código inválido o expirado.")

        attrs["user"] = user
        attrs["verification_code"] = verification_code
        return attrs


class ResendCodeSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value.lower().strip()


class RegisterTeacherSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, validators=[validate_password_strength]
    )
    invitation_code = serializers.CharField(write_only=True, required=True)
    legal_acceptance = serializers.BooleanField(write_only=True, required=True)
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "invitation_code",
            "legal_acceptance",
            "turnstile_token",
        ]

    def validate(self, attrs):
        request = self.context.get("request")
        return _validate_invitation_registration(attrs, request, TeacherInvitationCode)

    def create(self, validated_data):
        return _create_invited_user(validated_data, User.Roles.TEACHER)


class RegisterTutorSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, validators=[validate_password_strength]
    )
    invitation_code = serializers.CharField(write_only=True, required=True)
    legal_acceptance = serializers.BooleanField(write_only=True, required=True)
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "invitation_code",
            "legal_acceptance",
            "turnstile_token",
        ]

    def validate(self, attrs):
        request = self.context.get("request")
        return _validate_invitation_registration(attrs, request, TutorInvitationCode)

    def create(self, validated_data):
        return _create_invited_user(validated_data, User.Roles.TUTOR)


class ContactMessageSerializer(serializers.Serializer):
    """
    Serializer para mensajes de contacto del formulario público
    """

    name = serializers.CharField(
        max_length=200,
        required=True,
        error_messages={
            "required": "El nombre es obligatorio",
            "max_length": "El nombre no puede exceder 200 caracteres",
        },
    )
    email = serializers.EmailField(
        required=True,
        error_messages={
            "required": "El correo electrónico es obligatorio",
            "invalid": "Ingresa un correo electrónico válido",
        },
    )
    subject = serializers.ChoiceField(
        choices=ContactMessage.Subject.choices,
        required=True,
        error_messages={
            "required": "Debes seleccionar un asunto",
            "invalid_choice": "Selecciona un asunto válido",
        },
    )
    message = serializers.CharField(
        required=True,
        min_length=10,
        max_length=2000,
        error_messages={
            "required": "El mensaje es obligatorio",
            "min_length": "El mensaje debe tener al menos 10 caracteres",
            "max_length": "El mensaje no puede exceder 2000 caracteres",
        },
    )
    turnstile_token = serializers.CharField(
        write_only=True,
        required=True,
        error_messages={"required": "Debes completar la verificación de seguridad"},
    )
    legal_acceptance = serializers.BooleanField(
        required=True,
        error_messages={
            "required": (
                "Debes aceptar el tratamiento de datos personales para enviar el mensaje"
            )
        },
    )

    def validate_email(self, value):
        """Validar formato de email"""
        return value.lower().strip()

    def validate_name(self, value):
        """Validar que el nombre no esté vacío y contenga solo caracteres válidos"""
        value = value.strip()
        if not value:
            raise serializers.ValidationError("El nombre no puede estar vacío")

        # Validar que contenga solo letras, espacios, guiones, apóstrofes y acentos
        import re

        if not re.match(r"^[a-zA-ZáéíóúÁÉÍÓÚñÑüÜ\s'-]+$", value):
            raise serializers.ValidationError(
                "El nombre solo puede contener letras, espacios y guiones"
            )

        return value

    def validate_message(self, value):
        """Validar longitud del mensaje"""
        value = value.strip()
        if len(value) < 10:
            raise serializers.ValidationError(
                "El mensaje debe tener al menos 10 caracteres"
            )
        if len(value) > 2000:
            raise serializers.ValidationError(
                "El mensaje no puede exceder 2000 caracteres"
            )
        return value

    def validate_legal_acceptance(self, value):
        if value is not True:
            raise serializers.ValidationError(
                "Debes aceptar el tratamiento de datos personales para enviar el mensaje"
            )
        return value


class WaitlistEntrySerializer(serializers.Serializer):
    """Serializer para altas en la waitlist pública de la landing."""

    name = serializers.CharField(
        max_length=120,
        required=True,
        error_messages={
            "required": "El nombre es obligatorio.",
            "max_length": "El nombre no puede exceder 120 caracteres.",
        },
    )
    email = serializers.EmailField(
        required=True,
        error_messages={
            "required": "El correo electrónico es obligatorio.",
            "invalid": "Ingresa un correo electrónico válido.",
        },
    )

    def validate_name(self, value):
        name = value.strip()
        if not name:
            raise serializers.ValidationError("El nombre no puede estar vacío.")
        if len(name) < 2:
            raise serializers.ValidationError(
                "El nombre debe tener al menos 2 caracteres."
            )
        return name

    def validate_email(self, value):
        email = value.lower().strip()
        if not email:
            raise serializers.ValidationError("El correo electrónico es obligatorio.")
        return email


class SupportTicketCreateSerializer(serializers.Serializer):
    subject = serializers.CharField(
        required=True,
        min_length=5,
        max_length=180,
        error_messages={
            "required": "El asunto es obligatorio.",
            "min_length": "El asunto debe tener al menos 5 caracteres.",
            "max_length": "El asunto no puede exceder 180 caracteres.",
        },
    )
    message = serializers.CharField(
        required=True,
        min_length=10,
        max_length=4000,
        error_messages={
            "required": "El mensaje es obligatorio.",
            "min_length": "El mensaje debe tener al menos 10 caracteres.",
            "max_length": "El mensaje no puede exceder 4000 caracteres.",
        },
    )

    def validate_subject(self, value):
        subject = value.strip()
        if not subject:
            raise serializers.ValidationError("El asunto no puede estar vacío.")
        return subject

    def validate_message(self, value):
        message = value.strip()
        if not message:
            raise serializers.ValidationError("El mensaje no puede estar vacío.")
        return message


class SupportTicketSerializer(serializers.ModelSerializer):
    tenant_id = serializers.UUIDField(source="tenant.public_id", read_only=True)
    created_by_name = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = SupportTicket
        fields = [
            "id",
            "tenant_id",
            "created_by",
            "created_by_name",
            "created_by_email",
            "subject",
            "message",
            "status",
            "status_label",
            "created_at",
            "updated_at",
            "resolved_at",
        ]
        read_only_fields = fields

    def get_created_by_name(self, obj):
        user = getattr(obj, "created_by", None)
        if not user:
            return obj.created_by_email or ""

        full_name = f"{user.first_name} {user.last_name}".strip()
        return full_name or user.email


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(required=True)


class CompleteGoogleRegistrationSerializer(serializers.Serializer):
    invitation_code = serializers.CharField(required=True, max_length=12)

    def validate_invitation_code(self, value):
        return value.strip().upper()


class StudentTutorInvitationSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value.strip().lower()


class CreateTenantSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=180)
    slug = serializers.SlugField(max_length=120, required=False, allow_blank=True)
    owner_email = serializers.EmailField(required=False, allow_blank=True)
    trial_days = serializers.IntegerField(min_value=1, max_value=90, required=False)

    def validate_name(self, value):
        return value.strip()

    def validate_owner_email(self, value):
        if not value:
            return ""
        return value.strip().lower()


class TenantMembershipSerializer(serializers.ModelSerializer):
    tenant_id = serializers.UUIDField(source="public_id", read_only=True)
    tenant_name = serializers.CharField(source="name", read_only=True)
    tenant_display_name = serializers.CharField(
        source="effective_display_name", read_only=True
    )
    tenant_slug = serializers.CharField(source="slug", read_only=True)
    tenant_status = serializers.CharField(source="status", read_only=True)
    tenant_plan = serializers.CharField(source="plan", read_only=True)
    tenant_sidebar_logo_url = serializers.CharField(
        source="sidebar_logo_url", read_only=True
    )
    tenant_favicon_url = serializers.CharField(source="favicon_url", read_only=True)
    tenant_primary_color = serializers.CharField(source="primary_color", read_only=True)
    tenant_accent_color = serializers.CharField(source="accent_color", read_only=True)
    max_subjects = serializers.IntegerField(read_only=True)
    max_students = serializers.IntegerField(read_only=True)
    max_teachers = serializers.IntegerField(read_only=True)
    max_members = serializers.IntegerField(read_only=True)
    role = serializers.SerializerMethodField()
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = Tenant
        fields = [
            "tenant_id",
            "tenant_name",
            "tenant_display_name",
            "tenant_slug",
            "tenant_status",
            "tenant_plan",
            "tenant_sidebar_logo_url",
            "tenant_favicon_url",
            "tenant_primary_color",
            "tenant_accent_color",
            "max_subjects",
            "max_students",
            "max_teachers",
            "max_members",
            "role",
            "is_active",
        ]

    def get_role(self, tenant):
        user = self.context.get("user")
        if not user or getattr(user, "tenant_id", None) != tenant.id:
            return None
        return user.role

    def get_is_active(self, tenant):
        user = self.context.get("user")
        return bool(
            user and user.is_active and getattr(user, "tenant_id", None) == tenant.id
        )


class TenantCommercialConfigSerializer(serializers.ModelSerializer):
    tenant_id = serializers.UUIDField(source="public_id", read_only=True)

    class Meta:
        model = Tenant
        fields = [
            "tenant_id",
            "name",
            "display_name",
            "slug",
            "sidebar_logo_url",
            "favicon_url",
            "primary_color",
            "accent_color",
            "status",
            "plan",
            "max_subjects",
            "max_students",
            "max_teachers",
            "max_members",
        ]


class UpdateTenantBrandingSerializer(serializers.Serializer):
    display_name = serializers.CharField(
        max_length=180, required=False, allow_blank=True
    )
    sidebar_logo_url = serializers.URLField(required=False, allow_blank=True)
    favicon_url = serializers.URLField(required=False, allow_blank=True)
    primary_color = serializers.RegexField(
        regex=r"^#[0-9A-Fa-f]{6}$",
        required=False,
        error_messages={"invalid": "Usa un color HEX válido en formato #RRGGBB."},
    )
    accent_color = serializers.RegexField(
        regex=r"^#[0-9A-Fa-f]{6}$",
        required=False,
        error_messages={"invalid": "Usa un color HEX válido en formato #RRGGBB."},
    )

    def validate_display_name(self, value):
        return value.strip()

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError(
                {
                    "detail": "Debes enviar al menos un campo de branding para actualizar."
                }
            )
        return attrs


class UpdateTenantCommercialSerializer(serializers.Serializer):
    plan = serializers.ChoiceField(choices=Tenant.Plan.choices, required=False)
    max_subjects = serializers.IntegerField(
        required=False, allow_null=True, min_value=0
    )
    max_students = serializers.IntegerField(
        required=False, allow_null=True, min_value=0
    )
    max_teachers = serializers.IntegerField(
        required=False, allow_null=True, min_value=0
    )
    max_members = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    reset_to_plan_defaults = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(min_length=10, max_length=500)

    def validate_reason(self, value):
        return value.strip()

    def validate(self, attrs):
        editable_fields = {
            "plan",
            "max_subjects",
            "max_students",
            "max_teachers",
            "max_members",
        }
        touched_fields = editable_fields.intersection(set(attrs.keys()))

        if not touched_fields and not attrs.get("reset_to_plan_defaults", False):
            raise serializers.ValidationError(
                {
                    "detail": "Debes enviar al menos plan, una cuota o reset_to_plan_defaults=true."
                }
            )

        return attrs


class TenantCommercialAuditSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source="actor.email", read_only=True)

    class Meta:
        model = TenantCommercialAudit
        fields = [
            "id",
            "action",
            "reason",
            "actor_email",
            "previous_data",
            "new_data",
            "ip_address",
            "created_at",
        ]


class TenantOperationAuditSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantOperationAudit
        fields = [
            "id",
            "category",
            "action",
            "summary",
            "actor_email",
            "method",
            "path",
            "view_name",
            "target_type",
            "target_id",
            "status_code",
            "metadata",
            "ip_address",
            "created_at",
        ]


class SupportAccessSessionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["ACTIVATE", "REVOKE"])
    reason = serializers.CharField(min_length=10, max_length=500)
    duration_minutes = serializers.IntegerField(
        required=False, min_value=1, max_value=240
    )

    def validate_reason(self, value):
        return value.strip()

    def validate(self, attrs):
        action = attrs.get("action")
        duration_minutes = attrs.get("duration_minutes")

        if action == "ACTIVATE" and duration_minutes is None:
            raise serializers.ValidationError(
                {
                    "duration_minutes": [
                        "Debes indicar la duración en minutos para activar el acceso."
                    ]
                }
            )

        if action == "REVOKE" and duration_minutes is not None:
            raise serializers.ValidationError(
                {"duration_minutes": ["No envíes duración cuando revocas el acceso."]}
            )

        max_minutes = int(getattr(settings, "SUPPORT_ACCESS_MAX_MINUTES", 120))

        if action == "ACTIVATE" and duration_minutes and duration_minutes > max_minutes:
            raise serializers.ValidationError(
                {
                    "duration_minutes": [
                        f"La duración máxima permitida es {max_minutes} minutos."
                    ]
                }
            )

        return attrs


class SelectTenantSerializer(serializers.Serializer):
    tenant_id = serializers.UUIDField(required=True)


class TenantManagedUserSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "role",
            "is_active",
            "is_email_verified",
            "date_joined",
            "last_login",
        ]

    def get_full_name(self, obj):
        full_name = f"{obj.first_name} {obj.last_name}".strip()
        return full_name or obj.email


class TenantManagedUserCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True,
        validators=[validate_password_strength],
    )
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    role = serializers.ChoiceField(choices=ADMIN_MANAGED_USER_ROLES)

    def validate_email(self, value):
        normalized_email = value.lower().strip()
        if User.objects.filter(email=normalized_email).exists():
            raise serializers.ValidationError("Este email ya está registrado.")
        return normalized_email

    def validate_first_name(self, value):
        return value.strip()

    def validate_last_name(self, value):
        return value.strip()

    def validate_role(self, value):
        if value not in ADMIN_MANAGED_USER_ROLES:
            raise serializers.ValidationError(
                "Solo puedes crear docentes, acudientes y estudiantes."
            )
        return value

    def validate(self, attrs):
        tenant = self.context.get("tenant")
        _validate_admin_managed_user_limits(tenant, attrs.get("role"))
        return attrs

    def create(self, validated_data):
        tenant = self.context["tenant"]
        email = validated_data["email"]
        password = validated_data.pop("password")

        user = User(
            username=email,
            email=email,
            first_name=validated_data.get("first_name", ""),
            last_name=validated_data.get("last_name", ""),
            role=validated_data["role"],
            tenant=tenant,
            active_tenant=tenant,
            is_active=True,
            is_email_verified=False,
        )
        user.set_password(password)
        user.save()

        send_verification_code_email(user)
        return user


class TenantManagedUserStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["is_active"]

    def validate(self, attrs):
        tenant = self.context.get("tenant")
        next_is_active = attrs.get("is_active")

        if next_is_active and self.instance and not self.instance.is_active:
            _validate_admin_managed_user_limits(tenant, self.instance.role)

        return attrs
