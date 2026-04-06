from rest_framework import viewsets, permissions, decorators, status
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, OpenApiTypes
from accounts.tenant_context import resolve_active_tenant

from .models import Notification
from .serializers import NotificationSerializer


class NotificationViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        active_tenant = resolve_active_tenant(self.request, user)
        if active_tenant is None:
            return Notification.objects.none()

        return Notification.objects.filter(
            recipient=user,
            recipient__tenant=active_tenant,
        )

    def perform_create(self, serializer):
        # Not exposed publicly; reserved for system events (signals)
        serializer.save(recipient=self.request.user)

    def update(self, request, *args, **kwargs):
        # Limit updates to 'is_read'
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        data = {"is_read": request.data.get("is_read", True)}
        serializer = self.get_serializer(instance, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    @extend_schema(
        summary="Get unread count",
        responses={200: OpenApiTypes.OBJECT},
    )
    @decorators.action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        count = self.get_queryset().filter(is_read=False).count()
        return Response({"unread": count})

    @extend_schema(
        summary="Mark as read",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @decorators.action(detail=True, methods=["post"], url_path="mark-read")
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        notification.is_read = True
        notification.save()
        return Response({"message": "Notificación marcada como leída."})

    @extend_schema(
        summary="Mark all as read",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @decorators.action(detail=False, methods=["post"], url_path="mark-all-read")
    def mark_all_read(self, request):
        qs = self.get_queryset().filter(is_read=False)
        updated = qs.update(is_read=True)
        return Response({"updated": updated})

    @extend_schema(
        summary="Delete all notifications",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @decorators.action(detail=False, methods=["post"], url_path="delete-all")
    def delete_all(self, request):
        count = self.get_queryset().count()
        self.get_queryset().delete()
        return Response({"deleted": count})
