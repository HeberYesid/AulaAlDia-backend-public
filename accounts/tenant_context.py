from uuid import UUID

from accounts.models import Tenant


ACTIVE_TENANT_STATUSES = {Tenant.Status.ACTIVE, Tenant.Status.TRIAL}


def _safe_get(source, key):
    if source is None:
        return None

    get_fn = getattr(source, "get", None)
    if callable(get_fn):
        try:
            value = get_fn(key)
        except Exception:
            return None
        return value if isinstance(value, str) else None

    return None


def is_active_tenant(tenant):
    return bool(tenant and tenant.status in ACTIVE_TENANT_STATUSES)


def resolve_request_tenant(request):
    if request is None:
        return None

    headers = getattr(request, "headers", None)
    query_params = getattr(request, "query_params", None)

    tenant_public_id = _safe_get(headers, "X-Tenant-ID") or _safe_get(
        query_params, "tenant_id"
    )
    if not tenant_public_id:
        return None

    try:
        normalized_public_id = UUID(tenant_public_id)
    except (TypeError, ValueError):
        return None

    tenant = Tenant.objects.filter(public_id=normalized_public_id).first()
    if not is_active_tenant(tenant):
        return None

    return tenant


def resolve_invitation_tenant(invitation):
    if not invitation:
        return None

    invitation_tenant = getattr(invitation, "tenant", None)
    if is_active_tenant(invitation_tenant):
        return invitation_tenant

    created_by = getattr(invitation, "created_by", None)
    if created_by:
        created_by_tenant = getattr(created_by, "tenant", None)
        if is_active_tenant(created_by_tenant):
            return created_by_tenant

        created_by_active_tenant = getattr(created_by, "active_tenant", None)
        if is_active_tenant(created_by_active_tenant):
            return created_by_active_tenant

    used_by = getattr(invitation, "used_by", None)
    if used_by:
        used_by_tenant = getattr(used_by, "tenant", None)
        if is_active_tenant(used_by_tenant):
            return used_by_tenant

        used_by_active_tenant = getattr(used_by, "active_tenant", None)
        if is_active_tenant(used_by_active_tenant):
            return used_by_active_tenant

    return None


def resolve_active_tenant(request, user):
    """
    Resuelve el tenant activo del usuario.

    Prioridad:
    1) Header X-Tenant-ID con public_id UUID, si coincide con la institución del usuario
    2) tenant directo del usuario
    3) active_tenant si coincide con el tenant del usuario o hay soporte global

    Retorna None si no hay tenant válido para el usuario.
    """
    if not user or not user.is_authenticated:
        return None

    tenant = resolve_request_tenant(request)
    if tenant:
        user_tenant = getattr(user, "tenant", None)
        if user_tenant and user_tenant.id == tenant.id:
            return tenant

        if getattr(user, "is_global_admin", False) and user.has_active_support_access():
            return tenant

        return None

    user_tenant = getattr(user, "tenant", None)
    if is_active_tenant(user_tenant):
        return user_tenant

    user_active_tenant = getattr(user, "active_tenant", None)
    if is_active_tenant(user_active_tenant):
        if getattr(user, "is_global_admin", False) and user.has_active_support_access():
            return user_active_tenant

    return None
