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

from .utils import send_verification_code_email, verify_turnstile_token
from .models import Tenant, TenantCommercialAudit
from .tenant_context import (
    resolve_active_tenant,
    resolve_invitation_tenant,
    resolve_request_tenant,
)
from .jwt_utils import issue_tenant_scoped_tokens, tenant_claim_value, NULL_TENANT_CLAIM

User = get_user_model()
audit_logger = logging.getLogger("aulaaldia.audit")


def _assign_user_to_invitation_tenant(user, invitation):
    tenant = resolve_invitation_tenant(invitation)
    if tenant is None:
        raise serializers.ValidationError(
            {
                "invitation_code": (
                    "El código de invitación no está asociado a una institución activa."
                )
            }
        )

    if user.tenant_id and user.tenant_id != tenant.id:
        raise serializers.ValidationError(
            {
                "invitation_code": (
                    "El usuario ya pertenece a otra institución y no puede unirse a una segunda."
                )
            }
        )

    invitation_tenant_id = getattr(invitation, "tenant_id", None)
    if invitation_tenant_id is None:
        invitation.tenant = tenant
        invitation.save(update_fields=["tenant"])

    if user.tenant_id != tenant.id:
        user.tenant = tenant
    if user.active_tenant_id != tenant.id:
        user.active_tenant = tenant

    if user.pk:
        update_fields = []
        if user.tenant_id == tenant.id:
            update_fields.append("tenant")
        if user.active_tenant_id == tenant.id:
            update_fields.append("active_tenant")
        user.save(update_fields=update_fields)

    return tenant


class UserSerializer(serializers.ModelSerializer):
    is_verified = serializers.BooleanField(source="is_email_verified", read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    is_global_admin = serializers.BooleanField(read_only=True)
    support_access_expires_at = serializers.DateTimeField(read_only=True)
    active_tenant_id = serializers.UUIDField(
        source="active_tenant.public_id", read_only=True
    )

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
        ]


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    role = serializers.ChoiceField(
        choices=[User.Roles.STUDENT], default=User.Roles.STUDENT
    )
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "role",
            "turnstile_token",
        ]

    def validate(self, attrs):
        email = attrs.get("email", "").lower().strip()
        turnstile_token = attrs.get("turnstile_token")

        # Check if user already exists
        if User.objects.filter(email=email).exists():
            raise serializers.ValidationError(
                {"email": "Este email ya está registrado."}
            )

        request = self.context.get("request")
        tenant = resolve_request_tenant(request)
        if tenant is None:
            raise serializers.ValidationError(
                {"tenant": ("Debes registrar el usuario desde una institución activa.")}
            )

        attrs["tenant"] = tenant

        # Get client IP from request context
        remote_ip = None
        if request:
            remote_ip = request.META.get("HTTP_X_FORWARDED_FOR")
            if remote_ip:
                remote_ip = remote_ip.split(",")[0].strip()
            else:
                remote_ip = request.META.get("REMOTE_ADDR")

        print(
            f"🔍 Validando Turnstile - Token: {turnstile_token[:20]}... | IP: {remote_ip}"
        )

        if not verify_turnstile_token(turnstile_token, remote_ip):
            print(f"❌ Turnstile falló para {email}")
            raise serializers.ValidationError(
                {
                    "turnstile_token": "Verificación de seguridad fallida. Intenta de nuevo."
                }
            )

        print(f"✅ Turnstile validado correctamente para {email}")
        return attrs

    def create(self, validated_data):
        # Remove turnstile_token from validated_data as it's not a model field
        validated_data.pop("turnstile_token", None)
        tenant = validated_data.pop("tenant")

        email = validated_data["email"].lower().strip()
        password = validated_data["password"]
        first_name = validated_data.get("first_name", "")
        last_name = validated_data.get("last_name", "")
        role = validated_data.get("role", User.Roles.STUDENT)

        # Use email as username for simplicity
        user = User(
            username=email,
            email=email,
            first_name=first_name,
            last_name=last_name,
            role=role,
            tenant=tenant,
            active_tenant=tenant,
        )
        user.set_password(password)
        user.is_active = True
        user.is_email_verified = False
        user.save()

        # Send verification code email
        send_verification_code_email(user)
        return user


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
            raise AuthenticationFailed("Credenciales inválidas.")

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
            raise AuthenticationFailed("Credenciales inválidas.")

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
                "Debes verificar tu correo con el código de 6 dígitos para iniciar sesión."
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
                "El token de refresh pertenece a un tenant distinto al tenant activo."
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
    password = serializers.CharField(write_only=True, min_length=8)
    invitation_code = serializers.CharField(write_only=True, required=True)
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "invitation_code",
            "turnstile_token",
        ]

    def validate(self, attrs):
        email = attrs.get("email", "").lower().strip()
        invitation_code = attrs.get("invitation_code", "").strip()
        turnstile_token = attrs.get("turnstile_token")

        # Verify Turnstile token
        request = self.context.get("request")
        remote_ip = None
        if request:
            remote_ip = request.META.get("HTTP_X_FORWARDED_FOR")
            if remote_ip:
                remote_ip = remote_ip.split(",")[0].strip()
            else:
                remote_ip = request.META.get("REMOTE_ADDR")

        if not verify_turnstile_token(turnstile_token, remote_ip):
            raise serializers.ValidationError(
                "Verificación de seguridad fallida. Intenta de nuevo."
            )

        # Verificar código de invitación
        from .models import TeacherInvitationCode

        try:
            invitation = TeacherInvitationCode.objects.get(code=invitation_code)
        except TeacherInvitationCode.DoesNotExist:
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

        # Verificar que el email coincida con el de la invitación
        if invitation.email.lower() != email:
            raise serializers.ValidationError(
                {"email": "Este email no corresponde al código de invitación."}
            )

        attrs["invitation"] = invitation
        return attrs

    def create(self, validated_data):
        # Remove non-model fields
        invitation = validated_data.pop("invitation")
        validated_data.pop("invitation_code", None)
        validated_data.pop("turnstile_token", None)

        email = validated_data["email"].lower().strip()
        password = validated_data["password"]
        first_name = validated_data.get("first_name", "")
        last_name = validated_data.get("last_name", "")

        with transaction.atomic():
            tenant = resolve_invitation_tenant(invitation)
            user = User(
                username=email,
                email=email,
                first_name=first_name,
                last_name=last_name,
                role=User.Roles.TEACHER,
                tenant=tenant,
                active_tenant=tenant,
            )
            user.set_password(password)
            user.is_active = True
            user.is_email_verified = False
            user.save()

            _assign_user_to_invitation_tenant(user, invitation)
            invitation.mark_used(user)

        send_verification_code_email(user)
        return user


class RegisterTutorSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    invitation_code = serializers.CharField(write_only=True, required=True)
    turnstile_token = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "invitation_code",
            "turnstile_token",
        ]

    def validate(self, attrs):
        email = attrs.get("email", "").lower().strip()
        invitation_code = attrs.get("invitation_code", "").strip()
        turnstile_token = attrs.get("turnstile_token")

        request = self.context.get("request")
        remote_ip = None
        if request:
            remote_ip = request.META.get("HTTP_X_FORWARDED_FOR")
            if remote_ip:
                remote_ip = remote_ip.split(",")[0].strip()
            else:
                remote_ip = request.META.get("REMOTE_ADDR")

        if not verify_turnstile_token(turnstile_token, remote_ip):
            raise serializers.ValidationError(
                "Verificación de seguridad fallida. Intenta de nuevo."
            )

        from .models import TutorInvitationCode

        try:
            invitation = TutorInvitationCode.objects.get(code=invitation_code)
        except TutorInvitationCode.DoesNotExist:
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

        attrs["invitation"] = invitation
        return attrs

    def create(self, validated_data):
        invitation = validated_data.pop("invitation")
        validated_data.pop("invitation_code", None)
        validated_data.pop("turnstile_token", None)

        email = validated_data["email"].lower().strip()
        password = validated_data["password"]
        first_name = validated_data.get("first_name", "")
        last_name = validated_data.get("last_name", "")

        with transaction.atomic():
            tenant = resolve_invitation_tenant(invitation)
            user = User(
                username=email,
                email=email,
                first_name=first_name,
                last_name=last_name,
                role=User.Roles.TUTOR,
                tenant=tenant,
                active_tenant=tenant,
            )
            user.set_password(password)
            user.is_active = True
            user.is_email_verified = False
            user.save()

            _assign_user_to_invitation_tenant(user, invitation)
            invitation.mark_used(user)

        send_verification_code_email(user)
        return user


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
        choices=[
            "soporte",
            "registro",
            "calificaciones",
            "profesor",
            "bug",
            "sugerencia",
            "otro",
        ],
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


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(required=True)


class CompleteGoogleRegistrationSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=["TEACHER", "TUTOR"], required=True)
    invitation_code = serializers.CharField(required=True)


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
