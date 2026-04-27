"""Shared helper functions for accounts views."""
import logging
from math import ceil

from django.utils import timezone
from rest_framework.response import Response
from rest_framework import status

from django.contrib.auth import get_user_model

from accounts.models import (
    GlobalSupportAccessAudit,
    Tenant,
    TeacherInvitationCode,
    TutorInvitationCode,
)
from accounts.utils import get_remote_addr
from accounts.tenant_context import resolve_invitation_tenant
from accounts.ratelimit import FAILED_LOGIN_ATTEMPT_LIMIT

User = get_user_model()
audit_logger = logging.getLogger("aulaaldia.audit")

# Alias for backward compatibility
_request_ip_address = get_remote_addr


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
