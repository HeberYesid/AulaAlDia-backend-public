"""Tenant support tickets views (institution admin -> developer contact)."""

import logging

from django.db.models import Q
from django.utils.decorators import method_decorator

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from drf_spectacular.utils import extend_schema, OpenApiTypes, OpenApiParameter

from accounts.audit import TenantOperationAuditMixin
from accounts.permissions import IsAdmin
from accounts.ratelimit import apply_ratelimit
from accounts.serializers import SupportTicketCreateSerializer, SupportTicketSerializer
from accounts.tenant_context import resolve_active_tenant
from accounts.utils import send_support_ticket_email
from accounts.models import SupportTicket

logger = logging.getLogger(__name__)


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="20/m", method="POST", block=True),
    name="post",
)
class TenantSupportTicketsView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def _resolve_admin_tenant(self, request):
        tenant = resolve_active_tenant(request, request.user)
        if tenant is None:
            return None, Response(
                {"detail": "No tienes una institución activa seleccionada."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if request.user.tenant_id != tenant.id:
            return None, Response(
                {"detail": "No tienes acceso a la institución seleccionada."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return tenant, None

    @extend_schema(
        summary="List support tickets in my institution",
        parameters=[
            OpenApiParameter(
                name="status",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=[choice for choice, _ in SupportTicket.Status.choices],
                description="Filtrar por estado del ticket.",
            ),
            OpenApiParameter(
                name="search",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Buscar por asunto, mensaje o correo del remitente.",
            ),
        ],
        responses={200: SupportTicketSerializer(many=True)},
    )
    def get(self, request):
        tenant, error_response = self._resolve_admin_tenant(request)
        if error_response:
            return error_response

        queryset = SupportTicket.objects.select_related("tenant", "created_by").filter(
            tenant=tenant
        )

        status_filter = request.query_params.get("status", "").strip().upper()
        if status_filter:
            allowed_statuses = {status_key for status_key, _ in SupportTicket.Status.choices}
            if status_filter not in allowed_statuses:
                return Response(
                    {"detail": "El estado enviado no es válido."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(status=status_filter)

        search_filter = request.query_params.get("search", "").strip()
        if search_filter:
            queryset = queryset.filter(
                Q(subject__icontains=search_filter)
                | Q(message__icontains=search_filter)
                | Q(created_by_email__icontains=search_filter)
            )

        tickets = queryset.order_by("-created_at")
        return Response(SupportTicketSerializer(tickets, many=True).data)

    @extend_schema(
        summary="Create support ticket in my institution",
        request=SupportTicketCreateSerializer,
        responses={201: SupportTicketSerializer, 400: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        tenant, error_response = self._resolve_admin_tenant(request)
        if error_response:
            return error_response

        serializer = SupportTicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ticket = SupportTicket.objects.create(
            tenant=tenant,
            created_by=request.user,
            created_by_email=request.user.email,
            subject=serializer.validated_data["subject"],
            message=serializer.validated_data["message"],
            status=SupportTicket.Status.OPEN,
        )

        try:
            send_support_ticket_email(ticket)
        except Exception:
            logger.warning(
                "No se pudo enviar email de ticket %s; se mantiene ticket creado.",
                ticket.id,
                exc_info=True,
            )

        return Response(SupportTicketSerializer(ticket).data, status=status.HTTP_201_CREATED)
