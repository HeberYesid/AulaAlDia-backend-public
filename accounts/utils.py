import os
import logging
import requests
from django.conf import settings
from django.template.loader import render_to_string
from .email_delivery import send_transactional_email
from .models import User
from .tenant_context import resolve_invitation_tenant

logger = logging.getLogger(__name__)


def get_client_ip(request) -> str | None:
    """Extract client IP from request, handling proxied requests."""
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def get_remote_addr(request) -> str | None:
    """Extract the direct remote address without trusting forwarded headers."""
    if request is None:
        return None
    return request.META.get("REMOTE_ADDR")


# Allowed file extensions for student submissions (academic documents, code, etc.)
ALLOWED_SUBMISSION_FILE_TYPES = [
    "pdf",
    "zip",
    "rar",
    "tar",
    "gz",
    "doc",
    "docx",
    "xls",
    "xlsx",
    "ppt",
    "pptx",
    "jpg",
    "jpeg",
    "png",
    "txt",
    "py",
    "js",
    "html",
    "css",
    "java",
    "c",
    "cpp",
]


def _send_email(to_email: str, subject: str, plain_text: str, html_content: str = None) -> None:
    """
    Sends an email via configured providers with automatic failover.
    Raises RuntimeError if all providers fail.
    """
    try:
        send_transactional_email(
            to_email=to_email,
            subject=subject,
            plain_text=plain_text,
            html_content=html_content,
        )
    except Exception as e:
        logger.error("Error enviando email a %s: %s", to_email, e, exc_info=True)
        raise RuntimeError(f"No se pudo enviar el email a {to_email}: {e}") from e


def send_verification_code_email(user: User, is_password_reset: bool = False) -> str:
    """
    Crea y envía un código de verificación por email.
    Puede ser para verificación de cuenta o recuperación de contraseña.
    Retorna el código generado. Lanza RuntimeError si el envío falla.
    """
    code_type = "PASSWORD_RESET" if is_password_reset else "EMAIL_VERIFICATION"
    code = user.create_email_verification_code(code_type=code_type)

    if settings.DEBUG:
        label = "RECUPERACIÓN DE CONTRASEÑA" if is_password_reset else "VERIFICACIÓN DE CUENTA"
        logger.debug(
            "\n%s\n🔐 CÓDIGO DE %s\n%s\nEmail: %s\nCódigo: %s\nVálido por: 15 minutos\n%s",
            "=" * 50,
            label,
            "=" * 50,
            user.email,
            code,
            "=" * 50,
        )

    if is_password_reset:
        subject = "Recuperación de contraseña - AulaAlDía"
        template = "emails/password_reset"
    else:
        subject = "Código de verificación - AulaAlDía"
        template = "emails/verification_code"

    context = {"user": user, "code": code}
    plain_text = render_to_string(f"{template}.txt", context)
    html_content = render_to_string(f"{template}.html", context)

    _send_email(user.email, subject, plain_text, html_content)
    return code


def send_teacher_invitation_email(invitation) -> None:
    """
    Envía un email con el código de invitación para registro de profesor.
    Lanza RuntimeError si el envío falla.
    """
    if settings.DEBUG:
        logger.debug(
            "\n%s\n📧 CÓDIGO DE INVITACIÓN PARA PROFESOR\n%s\nEmail: %s\nCódigo: %s\nVálido hasta: %s\n%s",
            "=" * 60,
            "=" * 60,
            invitation.email,
            invitation.code,
            invitation.expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            "=" * 60,
        )

    frontend_url = getattr(settings, "FRONTEND_URL", "http://localhost:5173")
    tenant = resolve_invitation_tenant(invitation)
    register_url = f"{frontend_url}/register-teacher?code={invitation.code}"
    if tenant:
        register_url = f"{register_url}&tenant_id={tenant.public_id}"
    context = {
        "invitation": invitation,
        "register_url": register_url,
    }
    subject = "Invitación para registrarse como Profesor - AulaAlDía"
    plain_text = render_to_string("emails/teacher_invitation.txt", context)
    html_content = render_to_string("emails/teacher_invitation.html", context)

    _send_email(invitation.email, subject, plain_text, html_content)


def send_tutor_invitation_email(invitation) -> None:
    """
    Envía un email con el código de invitación para registro de acudiente observador.
    Lanza RuntimeError si el envío falla.
    """
    if settings.DEBUG:
        logger.debug(
            "\n%s\n📧 CÓDIGO DE INVITACIÓN PARA ACUDIENTE\n%s\nEmail: %s\nCódigo: %s\nVálido hasta: %s\n%s",
            "=" * 60,
            "=" * 60,
            invitation.email,
            invitation.code,
            invitation.expires_at.strftime("%Y-%m-%d %H:%M:%S"),
            "=" * 60,
        )

    frontend_url = getattr(settings, "FRONTEND_URL", "http://localhost:5173")
    tenant = resolve_invitation_tenant(invitation)
    register_url = f"{frontend_url}/register-tutor?code={invitation.code}"
    if tenant:
        register_url = f"{register_url}&tenant_id={tenant.public_id}"
    context = {
        "invitation": invitation,
        "register_url": register_url,
    }
    subject = "Invitación para registrarse como Acudiente - AulaAlDía"
    plain_text = render_to_string("emails/tutor_invitation.txt", context)
    html_content = render_to_string("emails/tutor_invitation.html", context)

    _send_email(invitation.email, subject, plain_text, html_content)


def send_support_ticket_email(ticket) -> None:
    """Envía un aviso por email cuando se crea un ticket de atención al cliente."""
    support_email = getattr(settings, "SUPPORT_CONTACT_EMAIL", "").strip()
    if not support_email:
        logger.warning(
            "SUPPORT_CONTACT_EMAIL no configurado; ticket %s guardado sin notificación.",
            getattr(ticket, "id", None),
        )
        return

    tenant_name = getattr(ticket.tenant, "effective_display_name", "") or getattr(
        ticket.tenant, "name", "Institución"
    )
    requester_name = (
        f"{ticket.created_by.first_name} {ticket.created_by.last_name}".strip()
        if getattr(ticket, "created_by", None)
        else ""
    )
    requester_identity = requester_name or ticket.created_by_email or "Sin remitente"

    frontend_url = getattr(settings, "FRONTEND_URL", "").rstrip("/")
    admin_path = f"{frontend_url}/admin/support" if frontend_url else ""

    subject = f"[AulaAlDia] Nuevo ticket #{ticket.id} - {tenant_name}"
    plain_text = "\n".join(
        [
            "Se registró un nuevo ticket de atención al cliente.",
            "",
            f"Ticket ID: {ticket.id}",
            f"Institución: {tenant_name}",
            f"Estado: {ticket.get_status_display()}",
            f"Creado por: {requester_identity}",
            f"Correo remitente: {ticket.created_by_email or 'No disponible'}",
            f"Asunto: {ticket.subject}",
            "",
            "Mensaje:",
            ticket.message,
            "",
            f"Fecha de creación: {ticket.created_at.isoformat()}",
            f"Panel sugerido: {admin_path or 'No disponible'}",
        ]
    )

    html_content = (
        "<h2>Nuevo ticket de atención al cliente</h2>"
        f"<p><strong>Ticket ID:</strong> {ticket.id}</p>"
        f"<p><strong>Institución:</strong> {tenant_name}</p>"
        f"<p><strong>Estado:</strong> {ticket.get_status_display()}</p>"
        f"<p><strong>Creado por:</strong> {requester_identity}</p>"
        f"<p><strong>Correo remitente:</strong> {ticket.created_by_email or 'No disponible'}</p>"
        f"<p><strong>Asunto:</strong> {ticket.subject}</p>"
        f"<p><strong>Mensaje:</strong><br>{ticket.message}</p>"
        f"<p><strong>Fecha de creación:</strong> {ticket.created_at.isoformat()}</p>"
        f"<p><strong>Panel sugerido:</strong> {admin_path or 'No disponible'}</p>"
    )

    _send_email(support_email, subject, plain_text, html_content)


def verify_turnstile_token(token: str, remote_ip: str = None) -> bool:
    """
    Verifies a Cloudflare Turnstile token.
    Returns True if the token is valid, False otherwise.
    """
    if not token:
        logger.warning("Turnstile: Token vacío")
        return False

    secret_key = os.getenv("TURNSTILE_SECRET_KEY")
    if not secret_key:
        logger.warning("Turnstile: TURNSTILE_SECRET_KEY no configurado")
        # For development, you might want to skip verification
        # In production, this should always be required
        return getattr(settings, "DEBUG", False)

    url = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    data = {
        "secret": secret_key,
        "response": token,
    }

    if remote_ip:
        data["remoteip"] = remote_ip

    try:
        response = requests.post(url, data=data, timeout=10)
        response.raise_for_status()
        result = response.json()
        success = result.get("success", False)

        if not success:
            logger.warning("Turnstile falló: %s", result.get("error-codes", []))
        else:
            logger.debug("Turnstile validado correctamente")

        return success
    except (requests.RequestException, ValueError, KeyError) as e:
        # In case of network errors or invalid responses,
        # deny by default in production; DEBUG mode allows pass-through
        logger.error("Turnstile error: %s", e, exc_info=True)
        return False
