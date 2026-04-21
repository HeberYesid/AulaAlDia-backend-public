from rest_framework import status, viewsets, decorators, permissions
from rest_framework.response import Response
from django.utils import timezone

from accounts.audit import TenantOperationAuditMixin
from accounts.tenant_context import resolve_active_tenant

from courses.models import TeacherAttendanceShift
from courses.permissions import IsTeacherAttendanceActionAllowed
from courses.serializers import (
    TeacherAttendanceActionResponseSerializer,
    TeacherAttendanceAdminFilterSerializer,
    TeacherAttendanceCurrentSerializer,
    TeacherAttendanceShiftSerializer,
)
from courses.services_attendance import (
    check_in_teacher,
    check_out_teacher,
    get_current_teacher_shift,
)


class TeacherAttendanceViewSet(TenantOperationAuditMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = TeacherAttendanceShiftSerializer
    permission_classes = [permissions.IsAuthenticated, IsTeacherAttendanceActionAllowed]

    def _active_tenant_or_response(self):
        tenant = resolve_active_tenant(self.request, self.request.user)
        if tenant is None:
            return None, Response(
                {"detail": "No hay una institución activa para esta operación."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return tenant, None

    def get_queryset(self):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return TeacherAttendanceShift.objects.none()

        return (
            TeacherAttendanceShift.objects.select_related("teacher", "tenant")
            .filter(tenant=tenant)
            .order_by("-check_in_at", "-id")
        )

    def list(self, request, *args, **kwargs):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return error_response

        serializer = TeacherAttendanceAdminFilterSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        filters = serializer.validated_data

        queryset = TeacherAttendanceShift.objects.select_related("teacher", "tenant").filter(
            tenant=tenant
        )

        teacher_id = filters.get("teacher_id")
        if teacher_id is not None:
            queryset = queryset.filter(teacher_id=teacher_id)

        date_from = filters.get("date_from")
        if date_from is not None:
            queryset = queryset.filter(working_date__gte=date_from)

        date_to = filters.get("date_to")
        if date_to is not None:
            queryset = queryset.filter(working_date__lte=date_to)

        status_filter = filters.get("status")
        if status_filter == "open":
            queryset = queryset.filter(check_out_at__isnull=True)
        elif status_filter == "closed":
            queryset = queryset.filter(check_out_at__isnull=False)

        order = filters.get("order", "desc")
        if order == "asc":
            queryset = queryset.order_by("check_in_at", "id")
        else:
            queryset = queryset.order_by("-check_in_at", "-id")

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        data = self.get_serializer(queryset, many=True).data
        return Response(data)

    @decorators.action(detail=False, methods=["get"], url_path="current")
    def current(self, request):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return error_response

        shift = get_current_teacher_shift(tenant=tenant, teacher=request.user)
        today = timezone.localdate()
        today_shift = (
            TeacherAttendanceShift.objects.filter(
                tenant=tenant,
                teacher=request.user,
                working_date=today,
            )
            .order_by("-check_in_at", "-id")
            .first()
        )
        payload = {
            "has_open_shift": shift is not None,
            "shift": shift,
            "has_marked_today": today_shift is not None,
            "today_shift": today_shift,
        }
        data = TeacherAttendanceCurrentSerializer(payload).data
        return Response(data)

    @decorators.action(detail=False, methods=["get"], url_path="my-history")
    def my_history(self, request):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return error_response

        serializer = TeacherAttendanceAdminFilterSerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        filters = serializer.validated_data

        queryset = TeacherAttendanceShift.objects.select_related("teacher", "tenant").filter(
            tenant=tenant,
            teacher=request.user,
        )

        date_from = filters.get("date_from")
        if date_from is not None:
            queryset = queryset.filter(working_date__gte=date_from)

        date_to = filters.get("date_to")
        if date_to is not None:
            queryset = queryset.filter(working_date__lte=date_to)

        status_filter = filters.get("status")
        if status_filter == "open":
            queryset = queryset.filter(check_out_at__isnull=True)
        elif status_filter == "closed":
            queryset = queryset.filter(check_out_at__isnull=False)

        order = filters.get("order", "desc")
        if order == "asc":
            queryset = queryset.order_by("check_in_at", "id")
        else:
            queryset = queryset.order_by("-check_in_at", "-id")

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        data = self.get_serializer(queryset, many=True).data
        return Response(data)

    @decorators.action(detail=False, methods=["post"], url_path="check-in")
    def check_in(self, request):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return error_response

        result = check_in_teacher(tenant=tenant, teacher=request.user)
        payload = {
            "result": result.result,
            "shift": result.shift,
            "idempotent": result.idempotent,
        }
        status_code = status.HTTP_201_CREATED if result.result == "created" else status.HTTP_200_OK
        data = TeacherAttendanceActionResponseSerializer(payload).data
        return Response(data, status=status_code)

    @decorators.action(detail=False, methods=["post"], url_path="check-out")
    def check_out(self, request):
        tenant, error_response = self._active_tenant_or_response()
        if error_response is not None:
            return error_response

        result = check_out_teacher(tenant=tenant, teacher=request.user)
        payload = {
            "result": result.result,
            "shift": result.shift,
            "idempotent": result.idempotent,
        }
        data = TeacherAttendanceActionResponseSerializer(payload).data
        return Response(data, status=status.HTTP_200_OK)
