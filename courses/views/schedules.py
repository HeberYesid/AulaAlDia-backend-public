from __future__ import annotations

from rest_framework import decorators, permissions, viewsets
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied

from courses.models import ScheduleSlot
from courses.permissions import IsAdmin
from courses.serializers import (
    ScheduleSlotSerializer,
    StudentWeeklyQuerySerializer,
    TeacherDailyQuerySerializer,
)
from courses.services_schedules import (
    build_empty_state_payload,
    list_student_weekly_slots,
    list_teacher_daily_slots,
    resolve_academic_period_for_query,
    resolve_tutor_student,
)

from .helpers import (
    _active_academic_period_for_request,
    _active_tenant_for_request,
    _tenant_scope_or_none,
)


class ScheduleViewSet(viewsets.ModelViewSet):
    serializer_class = ScheduleSlotSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_permissions(self):
        if self.action in {"create", "update", "partial_update", "destroy", "list", "retrieve"}:
            return [permissions.IsAuthenticated(), IsAdmin()]
        if self.action in {"student_weekly", "teacher_daily"}:
            return [permissions.IsAuthenticated()]
        return super().get_permissions()

    def get_queryset(self):
        qs = ScheduleSlot.objects.select_related(
            "subject",
            "subject__teacher",
            "academic_period",
            "tenant",
        )
        return _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            include_unscoped=False,
            require_active_tenant=True,
        ).order_by("day_of_week", "start_time", "id")

    def _active_tenant_or_403(self):
        tenant = _active_tenant_for_request(self.request)
        if tenant is None:
            raise PermissionDenied("Access denied. You do not have access to this institution.")
        return tenant

    @decorators.action(detail=False, methods=["get"], url_path="student-weekly")
    def student_weekly(self, request):
        tenant = self._active_tenant_or_403()
        role = getattr(request.user, "role", None)

        if role not in {"STUDENT", "TUTOR"}:
            raise PermissionDenied("No tienes permisos para consultar este horario.")

        query = StudentWeeklyQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        requested_period_id = query.validated_data.get("academic_period_id")
        active_period = _active_academic_period_for_request(
            request, require_active_academic_period=False
        )
        period = resolve_academic_period_for_query(
            tenant=tenant,
            requested_period_id=requested_period_id,
            active_period=active_period,
        )

        linked_students = []
        if role == "STUDENT":
            student = request.user
        else:
            student, linked_students = resolve_tutor_student(
                user=request.user,
                tenant=tenant,
                requested_student_id=query.validated_data.get("student_id"),
            )

        slots_qs = list_student_weekly_slots(
            tenant=tenant,
            student=student,
            academic_period=period,
        )
        data = ScheduleSlotSerializer(slots_qs, many=True).data
        empty_state = build_empty_state_payload(role=role) if len(data) == 0 else None

        return Response(
            {
                "timezone": tenant.timezone,
                "student": (
                    {
                        "id": student.id,
                        "email": student.email,
                        "first_name": student.first_name,
                        "last_name": student.last_name,
                    }
                    if student
                    else None
                ),
                "linked_students": [
                    {
                        "id": item.id,
                        "email": item.email,
                        "first_name": item.first_name,
                        "last_name": item.last_name,
                    }
                    for item in linked_students
                ],
                "academic_period_id": period.id if period else None,
                "slots": data,
                "empty_state": empty_state,
            }
        )

    @decorators.action(detail=False, methods=["get"], url_path="teacher-daily")
    def teacher_daily(self, request):
        tenant = self._active_tenant_or_403()
        role = getattr(request.user, "role", None)

        if role != "TEACHER":
            raise PermissionDenied("No tienes permisos para consultar este horario.")

        query = TeacherDailyQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        target_date = query.validated_data["date"]
        requested_period_id = query.validated_data.get("academic_period_id")

        active_period = _active_academic_period_for_request(
            request, require_active_academic_period=False
        )
        period = resolve_academic_period_for_query(
            tenant=tenant,
            requested_period_id=requested_period_id,
            active_period=active_period,
        )

        slots_qs = list_teacher_daily_slots(
            tenant=tenant,
            teacher=request.user,
            target_date=target_date,
            academic_period=period,
        )
        data = ScheduleSlotSerializer(slots_qs, many=True).data
        empty_state = build_empty_state_payload(role=role) if len(data) == 0 else None

        return Response(
            {
                "timezone": tenant.timezone,
                "date": str(target_date),
                "day_of_week": target_date.weekday(),
                "academic_period_id": period.id if period else None,
                "slots": data,
                "empty_state": empty_state,
            }
        )
