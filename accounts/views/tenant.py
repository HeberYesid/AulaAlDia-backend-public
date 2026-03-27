"""Institution views (provisioning, commercial, audit, branding, selection)."""

import logging
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from django.db.models import Q
from django.utils.decorators import method_decorator
from django.contrib.auth import get_user_model

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from drf_spectacular.utils import extend_schema, OpenApiTypes, OpenApiParameter

from accounts.models import (
    Tenant,
    TenantAccessAudit,
    TenantCommercialAudit,
    TenantOperationAudit,
    GlobalSupportAccessAudit,
)
from accounts.serializers import (
    TenantMembershipSerializer,
    SelectTenantSerializer,
    CreateTenantSerializer,
    TenantCommercialConfigSerializer,
    UpdateTenantCommercialSerializer,
    TenantCommercialAuditSerializer,
    TenantOperationAuditSerializer,
    UpdateTenantBrandingSerializer,
    SupportAccessSessionSerializer,
)
from accounts.utils import get_client_ip
from accounts.jwt_utils import issue_tenant_scoped_tokens
from accounts.tenant_context import resolve_active_tenant
from accounts.permissions import IsGlobalAdmin
from accounts.audit import TenantOperationAuditMixin
from accounts.ratelimit import apply_ratelimit

from .helpers import (
    _tenant_branding_snapshot,
    _tenant_commercial_snapshot,
    _can_manage_tenant_branding,
    _request_ip_address,
)

User = get_user_model()
logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("aulaaldia.audit")


class MyTenantsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="List my active institutions",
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
        summary="Select active institution",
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
                {"detail": "Institución no encontrada."},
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
                    {"detail": "No tienes acceso a esa institución."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        request.user.active_tenant = tenant
        request.user.save(update_fields=["active_tenant"])

        ip_address = get_client_ip(request)

        TenantAccessAudit.objects.create(
            user=request.user,
            tenant=tenant,
            action=TenantAccessAudit.Action.LOGIN,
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
                "message": "Institución activa actualizada correctamente.",
            }
        )


class TenantProvisionView(APIView):
    """Creación manual de instituciones para operación SaaS por super admin global."""

    permission_classes = [permissions.IsAuthenticated, IsGlobalAdmin]

    @extend_schema(
        summary="Create institution manually (global admin)",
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
                {"detail": "No se pudo generar un slug válido para la institución."},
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
        summary="Get institution commercial config (global admin)",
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
                {"detail": "Institución no encontrada."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(TenantCommercialConfigSerializer(tenant).data)

    @extend_schema(
        summary="Update institution plan/quotas (global admin)",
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
                {"detail": "Institución no encontrada."},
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
                    f"No puedes establecer un límite de {limit} porque la institución ya tiene {current} {quota_labels[field]}."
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
        summary="List institution commercial audits (global admin)",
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
                {"detail": "Institución no encontrada."},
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
        summary="List institution operation audits (institution admin)",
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
                {"detail": "No se pudo resolver la institución activa."},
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
        summary="Get institution branding config",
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
                {"detail": "Institución no encontrada."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not _can_manage_tenant_branding(request.user, tenant):
            return Response(
                {"detail": "No tienes permisos para ver el branding de esta institución."},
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
        summary="Update institution branding config",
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
                {"detail": "Institución no encontrada."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not _can_manage_tenant_branding(request.user, tenant):
            return Response(
                {
                    "detail": "No tienes permisos para actualizar el branding de esta institución."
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
