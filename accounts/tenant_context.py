from uuid import UUID

from accounts.models import Membership, Tenant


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


def resolve_active_tenant(request, user):
    """
    Resuelve el tenant activo del usuario.

    Prioridad:
    1) Header X-Tenant-ID con public_id UUID
    2) Primer membership activo del usuario

    Retorna None si no hay tenant válido para el usuario.
    """
    if not user or not user.is_authenticated:
        return None

    headers = getattr(request, "headers", None)
    query_params = getattr(request, "query_params", None)

    tenant_public_id = _safe_get(headers, "X-Tenant-ID") or _safe_get(
        query_params, "tenant_id"
    )

    if tenant_public_id:
        try:
            normalized_public_id = UUID(tenant_public_id)
        except (TypeError, ValueError):
            return None

        tenant = Tenant.objects.filter(public_id=normalized_public_id).first()
        if not tenant:
            return None

        is_member = Membership.objects.filter(
            user=user, tenant=tenant, is_active=True
        ).exists()

        if is_member:
            return tenant

        if getattr(user, "is_global_admin", False) and user.has_active_support_access():
            return tenant

        return None

    user_active_tenant = getattr(user, "active_tenant", None)
    if user_active_tenant:
        is_member_of_active = Membership.objects.filter(
            user=user,
            tenant=user_active_tenant,
            is_active=True,
        ).exists()
        if is_member_of_active:
            return user_active_tenant
        if getattr(user, "is_global_admin", False) and user.has_active_support_access():
            return user_active_tenant

    membership = (
        Membership.objects.filter(user=user, is_active=True)
        .select_related("tenant")
        .first()
    )
    if membership:
        return membership.tenant

    return None
