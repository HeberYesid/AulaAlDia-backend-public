"""Calendar event views."""

from rest_framework import viewsets, permissions, decorators
from rest_framework.response import Response

from accounts.audit import TenantOperationAuditMixin

from courses.models import (
    CalendarEvent,
    Exercise,
    Announcement,
)
from courses.serializers import (
    CalendarEventSerializer,
    AnnouncementSerializer,
)
from courses.permissions import (
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
)

from .helpers import (
    _is_tutor,
    _is_global_support_user,
    _tenant_scope_or_none,
)


class CalendarViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = CalendarEventSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = (
            role in {"TEACHER", "ADMIN", "TUTOR"}
            and self.action in {"list", "all_events"}
        )
        qs = CalendarEvent.objects.all()
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
        )

        from django.db.models import Q

        if role == "ADMIN" or _is_global_support_user(user):
            return qs
        if role == "TEACHER":
            return qs.filter(
                Q(subject__isnull=True)
                | Q(subject__teacher=user)
                | Q(subject__enrollments__student=user)
            ).distinct()
        if _is_tutor(user):
            return qs.filter(
                Q(subject__isnull=True)
                | Q(subject__enrollments__student__tutor=user)
                | Q(subject__enrollments__student=user)
            ).distinct()
        # Students: events for enrolled subjects + institutional
        return qs.filter(
            Q(subject__isnull=True) | Q(subject__enrollments__student=user)
        ).distinct()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    def perform_create(self, serializer):
        subject = serializer.validated_data.get("subject", None)
        user = self.request.user
        if user.role not in ["ADMIN", "TEACHER"]:
            raise permissions.PermissionDenied("No tienes permisos para crear eventos.")

        if subject is None:
            if user.role != "ADMIN":
                raise permissions.PermissionDenied(
                    "Solo los administradores pueden crear eventos institucionales."
                )
        else:
            if user.role == "TEACHER" and subject.teacher != user:
                raise permissions.PermissionDenied(
                    "No puedes crear eventos para materias que no enseñas."
                )

        serializer.save()

    @decorators.action(detail=False, methods=["get"])
    def all_events(self, request):
        """
        Returns combined list of CalendarEvents and Exercises (as deadlines)
        """
        user = request.user
        start_date = request.query_params.get("start")
        end_date = request.query_params.get("end")
        subject_id = request.query_params.get("subject")

        # 1. Get CalendarEvents
        events_qs = self.get_queryset()
        if start_date:
            events_qs = events_qs.filter(start_time__gte=start_date)
        if end_date:
            events_qs = events_qs.filter(end_time__lte=end_date)
        if subject_id:
            events_qs = events_qs.filter(subject_id=subject_id)

        # 2. Get Exercises with deadlines
        exercises_qs = Exercise.objects.filter(deadline__isnull=False).select_related(
            "subject"
        )
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"}
        exercises_qs = _tenant_scope_or_none(
            exercises_qs,
            "tenant",
            request,
            require_active_tenant=require_active_tenant,
        )
        if role == "TEACHER":
            exercises_qs = exercises_qs.filter(subject__teacher=user)
        elif _is_tutor(user):
            exercises_qs = exercises_qs.filter(
                subject__enrollments__student__tutor=user
            ).distinct()
        elif role == "STUDENT":
            exercises_qs = exercises_qs.filter(subject__enrollments__student=user)

        if start_date:
            exercises_qs = exercises_qs.filter(deadline__gte=start_date)
        if end_date:
            exercises_qs = exercises_qs.filter(deadline__lte=end_date)
        if subject_id:
            exercises_qs = exercises_qs.filter(subject_id=subject_id)

        # 3. Combine and format
        combined_events = []

        for event in events_qs:
            combined_events.append(
                {
                    "id": f"event-{event.id}",
                    "title": event.title,
                    "start": event.start_time,
                    "end": event.end_time,
                    "allDay": False,
                    "type": event.event_type,
                    "subject": event.subject.name if event.subject else None,
                    "color": self._get_color(event.event_type),
                    "description": event.description,
                }
            )

        for ex in exercises_qs:
            combined_events.append(
                {
                    "id": f"exercise-{ex.id}",
                    "title": f"Entrega: {ex.name}",
                    "start": ex.deadline,
                    "end": ex.deadline,  # Point in time
                    "allDay": False,
                    "type": "DEADLINE",
                    "subject": ex.subject.name,
                    "color": "#dc3545",  # Red for deadlines
                    "description": ex.description,
                }
            )

        return Response(combined_events)

    def _get_color(self, event_type):
        colors = {
            "EXAM": "#ffc107",  # Yellow
            "CLASS": "#0d6efd",  # Blue
            "OTHER": "#6c757d",  # Grey
        }
        return colors.get(event_type, "#6c757d")


class AnnouncementViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = AnnouncementSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        role = getattr(self.request.user, "role", None)
        require_active_tenant = (
            role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        )
        qs = Announcement.objects.all()
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
        )
        return qs

    def get_permissions(self):
        return super().get_permissions()

    def perform_create(self, serializer):
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise permissions.PermissionDenied(
                "Solo los administradores pueden crear anuncios."
            )

        t = getattr(self.request, "tenant", None)
        serializer.save(tenant_id=t.id if t else None)

    def perform_update(self, serializer):
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise permissions.PermissionDenied(
                "Solo los administradores pueden modificar anuncios."
            )
        serializer.save()

    def perform_destroy(self, instance):
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise permissions.PermissionDenied(
                "Solo los administradores pueden eliminar anuncios."
            )
        instance.delete()
