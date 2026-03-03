from __future__ import annotations

from rest_framework_simplejwt.tokens import RefreshToken


NULL_TENANT_CLAIM = "__NONE__"


def tenant_claim_value(tenant) -> str:
    if tenant is None:
        return NULL_TENANT_CLAIM
    return str(tenant.public_id)


def issue_tenant_scoped_tokens(user, tenant=None) -> dict:
    refresh = RefreshToken.for_user(user)
    tenant_id = tenant_claim_value(tenant)
    refresh["tenant_id"] = tenant_id

    access = refresh.access_token
    access["tenant_id"] = tenant_id

    return {
        "refresh": str(refresh),
        "access": str(access),
        "active_tenant_id": None if tenant is None else tenant_id,
    }
