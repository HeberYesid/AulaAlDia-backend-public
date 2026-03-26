"""Tenant admin user management views."""

from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from drf_spectacular.utils import extend_schema, OpenApiTypes, OpenApiParameter

from accounts.audit import TenantOperationAuditMixin
from accounts.permissions import IsAdmin
from accounts.ratelimit import apply_ratelimit
from accounts.serializers import (
    TenantManagedUserSerializer,
    TenantManagedUserCreateSerializer,
    TenantManagedUserStatusSerializer,
)
from accounts.tenant_context import resolve_active_tenant

User = get_user_model()


def _resolve_admin_tenant(request):
    tenant = resolve_active_tenant(request, request.user)
    if tenant is None:
        return None, Response(
            {"detail": "No tienes una institución activa seleccionada."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if request.user.tenant_id != tenant.id:
        return None, Response(
            {"detail": "No tienes acceso al tenant seleccionado."},
            status=status.HTTP_403_FORBIDDEN,
        )

    return tenant, None


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="30/m", method="POST", block=True),
    name="post",
)
class TenantUsersListCreateView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    @extend_schema(
        summary="List users in my tenant",
        responses={200: TenantManagedUserSerializer(many=True)},
    )
    def get(self, request):
        tenant, error_response = _resolve_admin_tenant(request)
        if error_response:
            return error_response

        users = User.objects.filter(tenant=tenant).order_by(
            "-is_active", "first_name", "last_name", "email"
        )
        return Response(TenantManagedUserSerializer(users, many=True).data)

    @extend_schema(
        summary="Create a user in my tenant",
        request=TenantManagedUserCreateSerializer,
        responses={201: TenantManagedUserSerializer, 400: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        tenant, error_response = _resolve_admin_tenant(request)
        if error_response:
            return error_response

        serializer = TenantManagedUserCreateSerializer(
            data=request.data,
            context={"request": request, "tenant": tenant},
        )
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        return Response(
            TenantManagedUserSerializer(user).data,
            status=status.HTTP_201_CREATED,
        )


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="60/m", method="PATCH", block=True),
    name="patch",
)
@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="30/m", method="DELETE", block=True),
    name="delete",
)
class TenantUsersDetailView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def _get_target_user(self, tenant, user_id):
        return get_object_or_404(User.objects.filter(tenant=tenant), pk=user_id)

    @extend_schema(
        summary="Enable or disable a user in my tenant",
        parameters=[
            OpenApiParameter(
                name="user_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        request=TenantManagedUserStatusSerializer,
        responses={200: TenantManagedUserSerializer, 400: OpenApiTypes.OBJECT},
    )
    def patch(self, request, user_id):
        tenant, error_response = _resolve_admin_tenant(request)
        if error_response:
            return error_response

        target_user = self._get_target_user(tenant, user_id)

        if target_user.id == request.user.id:
            return Response(
                {"detail": "No puedes inhabilitar tu propio usuario."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if target_user.is_global_admin:
            return Response(
                {"detail": "No puedes modificar el estado de un administrador global."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = TenantManagedUserStatusSerializer(
            target_user,
            data=request.data,
            partial=True,
            context={"request": request, "tenant": tenant},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(TenantManagedUserSerializer(target_user).data)

    @extend_schema(
        summary="Delete a user in my tenant",
        parameters=[
            OpenApiParameter(
                name="user_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                required=True,
            )
        ],
        responses={204: OpenApiTypes.NONE, 400: OpenApiTypes.OBJECT},
    )
    def delete(self, request, user_id):
        tenant, error_response = _resolve_admin_tenant(request)
        if error_response:
            return error_response

        target_user = self._get_target_user(tenant, user_id)

        if target_user.id == request.user.id:
            return Response(
                {"detail": "No puedes eliminar tu propio usuario."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if target_user.is_global_admin:
            return Response(
                {"detail": "No puedes eliminar un administrador global."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
