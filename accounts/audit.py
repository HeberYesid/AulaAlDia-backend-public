import json
from uuid import UUID

from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Tenant, TenantOperationAudit
from .utils import get_client_ip
from .tenant_context import (
    is_active_tenant,
    resolve_active_tenant,
    resolve_request_tenant,
)

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SENSITIVE_KEYS = {
    "password",
    "current_password",
    "new_password",
    "refresh",
    "access",
    "token",
    "id_token",
    "turnstile_token",
    "invitation_code",
}
EXCLUDED_PATH_PREFIXES = (
    "/api/v1/auth/token/refresh/",
    "/api/auth/token/refresh/",
    "/api/v1/auth/tenant-operation-audits/",
    "/api/auth/tenant-operation-audits/",
)

RESOURCE_LABELS = {
    "subject": ("subject", "Materia"),
    "exercise": ("exercise", "Ejercicio"),
    "result": ("result", "Resultado"),
    "announcement": ("announcement", "Anuncio"),
    "notification": ("notification", "Notificación"),
    "calendar": ("calendar_event", "Evento de calendario"),
    "observation": ("observation", "Observación"),
    "absence": ("absence", "Inasistencia"),
    "academic-period": ("academic_period", "Periodo académico"),
    "teacher-evaluation": ("teacher_evaluation", "Evaluación docente"),
    "teacher-evaluation-question": (
        "teacher_evaluation_question",
        "Pregunta de evaluación docente",
    ),
    "school-year": ("school_year", "Año escolar"),
    "grade-level": ("grade_level", "Grado"),
    "course-section": ("course_section", "Sección de curso"),
    "course": ("course", "Curso"),
    "curriculum": ("curriculum", "Plan de estudios"),
    "curriculum-subject": ("curriculum_subject", "Materia del plan de estudios"),
    "course-subject": ("course_subject", "Materia del curso"),
    "profile": ("profile", "Perfil"),
    "tenant-commercial-config": ("tenant", "Configuración comercial"),
    "tenant-branding-config": ("tenant", "Branding de la institución"),
    "select-tenant": ("tenant", "Cambio de institución"),
    "support-access-session": ("support_session", "Sesión de soporte"),
    "student-tutor-invitation": ("student_tutor_invitation", "Invitación de acudiente"),
    "tenant-users": ("user", "Usuario"),
    "tenant-support-tickets": ("support_ticket", "Ticket de soporte"),
    "conversation-lock": ("conversation", "Bloqueo de conversación"),
    "conversation-unlock": ("conversation", "Desbloqueo de conversación"),
    "teacher-attendance": ("teacher_attendance_shift", "Asistencia docente"),
}
RESOURCE_CATEGORIES = {
    "subject": TenantOperationAudit.Category.ACADEMIC,
    "exercise": TenantOperationAudit.Category.ACADEMIC,
    "result": TenantOperationAudit.Category.ACADEMIC,
    "announcement": TenantOperationAudit.Category.ACADEMIC,
    "notification": TenantOperationAudit.Category.ACADEMIC,
    "calendar": TenantOperationAudit.Category.ACADEMIC,
    "observation": TenantOperationAudit.Category.ACADEMIC,
    "absence": TenantOperationAudit.Category.ACADEMIC,
    "academic-period": TenantOperationAudit.Category.ACADEMIC,
    "teacher-evaluation": TenantOperationAudit.Category.ACADEMIC,
    "teacher-evaluation-question": TenantOperationAudit.Category.ACADEMIC,
    "school-year": TenantOperationAudit.Category.ACADEMIC,
    "grade-level": TenantOperationAudit.Category.ACADEMIC,
    "course-section": TenantOperationAudit.Category.ACADEMIC,
    "course": TenantOperationAudit.Category.ACADEMIC,
    "curriculum": TenantOperationAudit.Category.ACADEMIC,
    "curriculum-subject": TenantOperationAudit.Category.ACADEMIC,
    "course-subject": TenantOperationAudit.Category.ACADEMIC,
    "profile": TenantOperationAudit.Category.USER_MANAGEMENT,
    "teacher-invitation-detail": TenantOperationAudit.Category.USER_MANAGEMENT,
    "tutor-invitation-detail": TenantOperationAudit.Category.USER_MANAGEMENT,
    "register-teacher": TenantOperationAudit.Category.USER_MANAGEMENT,
    "register-tutor": TenantOperationAudit.Category.USER_MANAGEMENT,
    "student-tutor-invitation": TenantOperationAudit.Category.USER_MANAGEMENT,
    "tenant-users": TenantOperationAudit.Category.USER_MANAGEMENT,
    "tenant-support-tickets": TenantOperationAudit.Category.OTHER,
    "conversation-lock": TenantOperationAudit.Category.MESSAGING,
    "conversation-unlock": TenantOperationAudit.Category.MESSAGING,
    "select-tenant": TenantOperationAudit.Category.ACCESS,
    "support-access-session": TenantOperationAudit.Category.ACCESS,
    "tenant-commercial-config": TenantOperationAudit.Category.CONFIGURATION,
    "tenant-branding-config": TenantOperationAudit.Category.CONFIGURATION,
    "teacher-attendance": TenantOperationAudit.Category.ACADEMIC,
}


def _raw_request(request):
    return getattr(request, "_request", request)


def _safe_uuid(value):
    if not value:
        return None

    if isinstance(value, UUID):
        return value

    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _request_ip_address(request):
    """Extract client IP, unwrapping DRF request if needed."""
    return get_client_ip(_raw_request(request))


def get_authenticated_user(request):
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return user

    raw_request = _raw_request(request)
    user = getattr(raw_request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return user

    try:
        auth_result = JWTAuthentication().authenticate(raw_request)
    except Exception:
        return None

    if not auth_result:
        return None

    user, _token = auth_result
    raw_request.user = user
    return user


def _sanitize_value(value, depth=0):
    if depth > 4:
        return "[max-depth]"

    if isinstance(value, dict):
        sanitized = {}
        for key, nested_value in value.items():
            normalized_key = str(key).lower()
            if normalized_key in SENSITIVE_KEYS:
                sanitized[str(key)] = "[redacted]"
                continue
            sanitized[str(key)] = _sanitize_value(nested_value, depth + 1)
        return sanitized

    if isinstance(value, list):
        return [_sanitize_value(item, depth + 1) for item in value[:25]]

    if isinstance(value, tuple):
        return [_sanitize_value(item, depth + 1) for item in value[:25]]

    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and len(value) > 500:
            return f"{value[:500]}...[truncated]"
        return value

    return str(value)


def extract_request_payload(request):
    raw_request = _raw_request(request)
    content_type = raw_request.META.get("CONTENT_TYPE", "")

    if hasattr(request, "data") and request.method.upper() in MUTATING_METHODS:
        try:
            payload = _sanitize_value(request.data)
            if getattr(request, "FILES", None):
                payload = payload if isinstance(payload, dict) else {"data": payload}
                payload["files"] = {
                    key: [
                        {"name": uploaded_file.name, "size": uploaded_file.size}
                        for uploaded_file in request.FILES.getlist(key)
                    ]
                    for key in request.FILES.keys()
                }
            return payload
        except Exception:
            pass

    if "application/json" in content_type:
        body = getattr(raw_request, "body", b"") or b""
        if not body:
            return {}
        if len(body) > 20000:
            return {"content_length": len(body), "truncated": True}
        try:
            return _sanitize_value(json.loads(body.decode(raw_request.encoding or "utf-8")))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"raw": "[unparseable-json]"}

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        payload = {}
        for key in raw_request.POST.keys():
            values = raw_request.POST.getlist(key)
            payload[key] = values if len(values) > 1 else raw_request.POST.get(key)
        if raw_request.FILES:
            payload["files"] = {
                key: [
                    {"name": uploaded_file.name, "size": uploaded_file.size}
                    for uploaded_file in raw_request.FILES.getlist(key)
                ]
                for key in raw_request.FILES.keys()
            }
        return _sanitize_value(payload)

    return {}


def resolve_audit_tenant(request, user, payload=None):
    tenant = resolve_request_tenant(request)
    if tenant:
        return tenant

    resolver_match = getattr(request, "resolver_match", None)
    route_tenant_id = None
    if resolver_match:
        route_tenant_id = resolver_match.kwargs.get("tenant_id")

    payload_tenant_id = None
    if isinstance(payload, dict):
        payload_tenant_id = payload.get("tenant_id")

    for candidate in [route_tenant_id, payload_tenant_id]:
        normalized_uuid = _safe_uuid(candidate)
        if not normalized_uuid:
            continue
        tenant = Tenant.objects.filter(public_id=normalized_uuid).first()
        if is_active_tenant(tenant):
            return tenant

    return resolve_active_tenant(request, user)


def _infer_resource_name(view_name, path):
    if view_name:
        parts = view_name.split("-")
        if parts:
            for size in range(len(parts), 0, -1):
                candidate = "-".join(parts[:size])
                if candidate in RESOURCE_LABELS:
                    return candidate
            return parts[0]

    path_parts = [segment for segment in path.strip("/").split("/") if segment]
    if len(path_parts) >= 4:
        return path_parts[3].rstrip("s")
    return "operation"


def _build_operation_descriptor(request, payload):
    method = request.method.upper()
    resolver_match = getattr(request, "resolver_match", None)
    view_name = getattr(resolver_match, "view_name", "") or ""
    resource_name = _infer_resource_name(view_name, request.path)
    prefix = f"{resource_name}-"
    if view_name.startswith(prefix):
        action_suffix = view_name[len(prefix) :]
    else:
        action_suffix = view_name.split("-", 1)[1] if "-" in view_name else ""
    target_type, resource_label = RESOURCE_LABELS.get(
        resource_name,
        (resource_name.replace("-", "_"), resource_name.replace("-", " ").title()),
    )
    category = RESOURCE_CATEGORIES.get(resource_name, TenantOperationAudit.Category.OTHER)

    target_id = ""
    if resolver_match:
        target_id = str(
            resolver_match.kwargs.get("pk") or resolver_match.kwargs.get("tenant_id") or ""
        )

    if not target_id and isinstance(payload, dict):
        payload_id = payload.get("id") or payload.get("tenant_id")
        if payload_id:
            target_id = str(payload_id)

    if method == "POST" and action_suffix == "list":
        action = f"{target_type.upper()}_CREATED"
        summary = f"Creó {resource_label.lower()}"
    elif method in {"PUT", "PATCH"} and action_suffix == "detail":
        action = f"{target_type.upper()}_UPDATED"
        summary = f"Actualizó {resource_label.lower()}"
    elif method == "DELETE" and action_suffix == "detail":
        action = f"{target_type.upper()}_DELETED"
        summary = f"Eliminó {resource_label.lower()}"
    elif view_name == "select-tenant":
        action = "TENANT_SWITCH"
        summary = "Cambió la institución activa"
    elif view_name == "support-access-session":
        support_action = payload.get("action") if isinstance(payload, dict) else None
        action = f"SUPPORT_SESSION_{str(support_action or 'UPDATE').upper()}"
        summary = "Actualizó la sesión de soporte"
    elif view_name == "tenant-commercial-config":
        action = "TENANT_COMMERCIAL_UPDATED"
        summary = "Actualizó la configuración comercial"
    elif view_name == "tenant-branding-config":
        action = "TENANT_BRANDING_UPDATED"
        summary = "Actualizó el branding de la institución"
    elif action_suffix == "upload-results-csv":
        action = "RESULTS_CSV_UPLOADED"
        summary = "Cargó resultados por CSV"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "subject"
    elif action_suffix == "upload-enrollments-csv":
        action = "ENROLLMENTS_CSV_UPLOADED"
        summary = "Cargó matrículas por CSV"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "subject"
    elif action_suffix == "enrollments" and method == "POST":
        action = "ENROLLMENT_CREATED"
        summary = "Creó una matrícula"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "enrollment"
    elif action_suffix == "enrollments" and method == "PATCH":
        action = "ENROLLMENT_UPDATED"
        summary = "Actualizó una matrícula"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "enrollment"
    elif action_suffix == "check-in" and resource_name == "teacher-attendance":
        action = "TEACHER_ATTENDANCE_CHECKED_IN"
        summary = "Marcó entrada docente"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "teacher_attendance_shift"
    elif action_suffix == "check-out" and resource_name == "teacher-attendance":
        action = "TEACHER_ATTENDANCE_CHECKED_OUT"
        summary = "Marcó salida docente"
        category = TenantOperationAudit.Category.ACADEMIC
        target_type = "teacher_attendance_shift"
    elif view_name in {"tenant-users-list", "tenant-users-detail"}:
        category = TenantOperationAudit.Category.USER_MANAGEMENT
        target_type = "user"
        if method == "POST":
            action = "USER_CREATED"
            summary = "Creó un usuario"
        elif method == "PATCH":
            action = "USER_STATUS_UPDATED"
            summary = "Actualizó el estado de un usuario"
        elif method == "DELETE":
            action = "USER_DELETED"
            summary = "Eliminó un usuario"
        else:
            action = "USER_EXECUTED"
            summary = "Ejecutó una operación de usuarios"
    elif view_name == "conversation-lock":
        category = TenantOperationAudit.Category.MESSAGING
        target_type = "conversation"
        action = "CONVERSATION_LOCKED"
        summary = "Bloqueó una conversación"
    elif view_name == "conversation-unlock":
        category = TenantOperationAudit.Category.MESSAGING
        target_type = "conversation"
        action = "CONVERSATION_UNLOCKED"
        summary = "Desbloqueó una conversación"
    elif view_name == "tenant-support-tickets":
        category = TenantOperationAudit.Category.OTHER
        target_type = "support_ticket"
        if method == "POST":
            action = "SUPPORT_TICKET_CREATED"
            summary = "Creó un ticket de soporte"
        else:
            action = "SUPPORT_TICKET_EXECUTED"
            summary = "Gestionó tickets de soporte"
    else:
        verb = {
            "POST": "EXECUTED",
            "PUT": "UPDATED",
            "PATCH": "UPDATED",
            "DELETE": "DELETED",
        }.get(method, method)
        action = f"{target_type.upper()}_{verb}"
        summary = f"Ejecutó {resource_label.lower()}"

    return {
        "action": action,
        "summary": summary,
        "category": category,
        "target_type": target_type,
        "target_id": target_id,
        "view_name": view_name,
    }


def should_log_request(request, response):
    raw_request = _raw_request(request)
    if request.method.upper() not in MUTATING_METHODS:
        return False

    if getattr(raw_request, "_tenant_operation_audit_logged", False):
        return False

    if not (request.path.startswith("/api/v1/") or request.path.startswith("/api/")):
        return False

    if any(request.path.startswith(prefix) for prefix in EXCLUDED_PATH_PREFIXES):
        return False

    return 200 <= response.status_code < 400


def record_tenant_operation(request, response):
    raw_request = _raw_request(request)
    if not should_log_request(request, response):
        return

    user = get_authenticated_user(request)
    if not user or not getattr(user, "is_authenticated", False):
        return

    payload = extract_request_payload(request)
    tenant = resolve_audit_tenant(request, user, payload)
    if tenant is None:
        return

    descriptor = _build_operation_descriptor(request, payload)
    metadata = {
        "payload": payload,
        "query": _sanitize_value(
            dict(getattr(request, "query_params", getattr(raw_request, "GET", {})))
        ),
        "route_kwargs": _sanitize_value(
            getattr(getattr(request, "resolver_match", None), "kwargs", {})
        ),
    }

    TenantOperationAudit.objects.create(
        actor=user,
        actor_email=getattr(user, "email", "") or "",
        tenant=tenant,
        category=descriptor["category"],
        action=descriptor["action"],
        summary=descriptor["summary"],
        method=request.method.upper(),
        path=request.path,
        view_name=descriptor["view_name"],
        target_type=descriptor["target_type"],
        target_id=descriptor["target_id"],
        status_code=response.status_code,
        metadata=metadata,
        ip_address=_request_ip_address(request),
        user_agent=raw_request.META.get("HTTP_USER_AGENT", "")[:1000],
    )
    raw_request._tenant_operation_audit_logged = True


class TenantOperationAuditMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        try:
            record_tenant_operation(request, response)
        except Exception:
            return response
        return response
