"""Calendar event views."""

from django.db.models import Q
from rest_framework import viewsets, permissions, decorators
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied

from accounts.audit import TenantOperationAuditMixin

from courses.models import (
    CalendarEvent,
    Exercise,
    Announcement,
    Enrollment,
    Subject,
    CourseSubject,
)
from courses.serializers import (
    CalendarEventSerializer,
    AnnouncementSerializer,
)
from courses.permissions import (
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
)
from courses.news_utils import filter_queryset_by_target_scope

from .helpers import (
    _is_tutor,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_overlap,
    _filter_queryset_by_school_year_datetime,
    _filter_queryset_by_school_year_period,
    _tenant_scope_or_none,
)


def _calendar_event_base_queryset_for_request(request, *, require_active_tenant):
    qs = CalendarEvent.objects.all().select_related(
        "tenant",
        "subject",
        "course_subject",
    ).prefetch_related("target_courses")
    qs = _tenant_scope_or_none(
        qs,
        "tenant",
        request,
        include_unscoped=False,
        require_active_tenant=require_active_tenant,
        require_active_school_year=True,
    )
    active_school_year = _active_school_year_for_request(
        request,
        require_active_school_year=True,
    )
    return _filter_queryset_by_school_year_overlap(
        qs,
        active_school_year,
        start_datetime_lookup="start_time",
        end_datetime_lookup="end_time",
    )


def _announcement_base_queryset_for_request(request, *, require_active_tenant):
    qs = Announcement.objects.all().select_related(
        "tenant",
        "published_by",
    ).prefetch_related("target_courses")
    qs = _tenant_scope_or_none(
        qs,
        "tenant",
        request,
        include_unscoped=False,
        require_active_tenant=require_active_tenant,
        require_active_school_year=True,
    )
    active_school_year = _active_school_year_for_request(
        request,
        require_active_school_year=True,
    )
    return _filter_queryset_by_school_year_datetime(
        qs,
        active_school_year,
        datetime_lookup="created_at",
    )


class CalendarViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = CalendarEventSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action in {
            "list",
            "all_events",
            "news_feed",
        }
        qs = _calendar_event_base_queryset_for_request(
            self.request,
            require_active_tenant=require_active_tenant,
        )

        if role == "ADMIN" or _is_global_support_user(user):
            return qs

        active_tenant = _active_tenant_for_request(self.request)
        return filter_queryset_by_target_scope(qs, user, active_tenant)

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    def perform_create(self, serializer):
        active_school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        subject = serializer.validated_data.get("subject", None)
        course_subject = serializer.validated_data.get("course_subject", None)
        tenant = _active_tenant_for_request(self.request)
        user = self.request.user
        start_time = serializer.validated_data.get("start_time")
        end_time = serializer.validated_data.get("end_time")
        if user.role not in ["ADMIN", "TEACHER"]:
            raise permissions.PermissionDenied("No tienes permisos para crear eventos.")

        if subject is None and course_subject is None:
            if user.role != "ADMIN":
                raise permissions.PermissionDenied(
                    "Solo los administradores pueden crear eventos institucionales."
                )
        else:
            source_teacher = None
            if subject is not None:
                source_teacher = subject.teacher
            elif course_subject is not None:
                source_teacher = course_subject.teacher

            if user.role == "TEACHER" and source_teacher != user:
                raise permissions.PermissionDenied(
                    "No puedes crear eventos para materias que no enseñas."
                )

        if start_time and end_time:
            if (
                start_time.date() > active_school_year.end_date
                or end_time.date() < active_school_year.start_date
            ):
                raise permissions.PermissionDenied(
                    "Las fechas del evento deben pertenecer al año escolar activo."
                )

        serializer.save(tenant=tenant)

    def perform_update(self, serializer):
        active_school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        start_time = serializer.validated_data.get("start_time", serializer.instance.start_time)
        end_time = serializer.validated_data.get("end_time", serializer.instance.end_time)
        if (
            start_time.date() > active_school_year.end_date
            or end_time.date() < active_school_year.start_date
        ):
            raise permissions.PermissionDenied(
                "Las fechas del evento deben pertenecer al año escolar activo."
            )
        serializer.save()

    @decorators.action(detail=False, methods=["get"])
    def all_events(self, request):
        """
        Returns combined list of CalendarEvents and Exercises (as deadlines)
        """
        user = request.user
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        start_date = request.query_params.get("start")
        end_date = request.query_params.get("end")
        subject_id = request.query_params.get("subject")

        # 1. Get CalendarEvents
        events_qs = self.get_queryset().filter(
            subject__isnull=True,
            course_subject__isnull=True,
        )
        if start_date:
            events_qs = events_qs.filter(start_time__gte=start_date)
        if end_date:
            events_qs = events_qs.filter(end_time__lte=end_date)
        if subject_id:
            subject_course_id = Subject.objects.filter(pk=subject_id).values_list("course_id", flat=True).first()
            subject_filter = Q(subject_id=subject_id)
            if subject_course_id:
                subject_filter |= Q(course_subject__course_id=subject_course_id)
                subject_filter |= Q(target_courses__id=subject_course_id)
            events_qs = events_qs.filter(subject_filter).distinct()

        # 2. Get Exercises with deadlines
        exercises_qs = Exercise.objects.filter(deadline__isnull=False).select_related("subject")
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"}
        exercises_qs = _tenant_scope_or_none(
            exercises_qs,
            "tenant",
            request,
            include_unscoped=False,
            require_active_tenant=require_active_tenant,
            require_active_school_year=True,
        )
        exercises_qs = _filter_queryset_by_school_year_period(
            exercises_qs,
            active_school_year,
            period_year_lookup="academic_period__year",
        ).filter(academic_period__isnull=False)
        if role == "TEACHER":
            exercises_qs = exercises_qs.filter(subject__teacher=user)
        elif _is_tutor(user):
            exercises_qs = exercises_qs.filter(subject__enrollments__student__tutor=user).distinct()
        elif role == "STUDENT":
            exercises_qs = exercises_qs.filter(subject__enrollments__student=user)

        if start_date:
            exercises_qs = exercises_qs.filter(deadline__gte=start_date)
        if end_date:
            exercises_qs = exercises_qs.filter(deadline__lte=end_date)
        if subject_id:
            subject_course_id = Subject.objects.filter(pk=subject_id).values_list("course_id", flat=True).first()
            subject_filter = Q(subject_id=subject_id)
            if subject_course_id:
                subject_filter |= Q(course_subject__course_id=subject_course_id)
            exercises_qs = exercises_qs.filter(subject_filter).distinct()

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

    @decorators.action(detail=False, methods=["get"])
    def news_feed(self, request):
        user = request.user
        role = getattr(user, "role", None)
        announcements_qs = _announcement_base_queryset_for_request(
            request,
            require_active_tenant=role in {"TEACHER", "ADMIN", "TUTOR", "STUDENT"},
        )

        if role != "ADMIN" and not _is_global_support_user(user):
            announcements_qs = announcements_qs.filter(is_active=True)
            active_tenant = _active_tenant_for_request(request)
            announcements_qs = filter_queryset_by_target_scope(
                announcements_qs,
                user,
                active_tenant,
            )

        events_qs = self.get_queryset()

        combined_items = []

        for announcement in announcements_qs:
            serialized = AnnouncementSerializer(announcement, context={"request": request}).data
            combined_items.append(
                (
                    announcement.created_at,
                    {
                        "id": f"announcement-{serialized['id']}",
                        "item_type": "ANNOUNCEMENT",
                        "title": serialized["title"],
                        "content": serialized["content"],
                        "target_scope": serialized["target_scope"],
                        "target_roles": serialized["target_roles"],
                        "target_courses": serialized["target_courses"],
                        "published_by": serialized["published_by"],
                        "created_at": serialized["created_at"],
                        "updated_at": serialized["updated_at"],
                        "relevant_at": serialized["created_at"],
                        "is_active": serialized["is_active"],
                    },
                )
            )

        for event in events_qs:
            serialized = CalendarEventSerializer(event, context={"request": request}).data
            combined_items.append(
                (
                    event.start_time,
                    {
                        "id": f"event-{serialized['id']}",
                        "item_type": "EVENT",
                        "title": serialized["title"],
                        "content": serialized["description"],
                        "description": serialized["description"],
                        "start_time": serialized["start_time"],
                        "end_time": serialized["end_time"],
                        "event_type": serialized["event_type"],
                        "target_scope": serialized["target_scope"],
                        "target_roles": serialized["target_roles"],
                        "target_courses": serialized["target_courses"],
                        "subject": serialized.get("subject"),
                        "subject_name": serialized.get("subject_name"),
                        "course_subject": serialized.get("course_subject"),
                        "course_subject_name": serialized.get("course_subject_name"),
                        "created_at": serialized["created_at"],
                        "relevant_at": serialized["start_time"],
                    },
                )
            )

        combined_items.sort(key=lambda item: item[0], reverse=True)
        return Response([payload for _, payload in combined_items])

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
            role in {"TEACHER", "ADMIN", "TUTOR", "STUDENT"} and self.action == "list"
        )
        scoped_qs = _announcement_base_queryset_for_request(
            self.request,
            require_active_tenant=require_active_tenant,
        )

        if self.action != "list":
            return scoped_qs

        if role == "ADMIN" or _is_global_support_user(self.request.user):
            return scoped_qs

        scoped_qs = scoped_qs.filter(is_active=True)
        active_tenant = _active_tenant_for_request(self.request)
        return filter_queryset_by_target_scope(scoped_qs, self.request.user, active_tenant)

    def get_permissions(self):
        return super().get_permissions()

    def perform_create(self, serializer):
        _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise PermissionDenied("Solo los administradores pueden crear anuncios.")

        tenant = _active_tenant_for_request(self.request)
        serializer.save(tenant=tenant, published_by=self.request.user)

    def perform_update(self, serializer):
        _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise PermissionDenied(
                "Solo los administradores pueden modificar anuncios."
            )
        serializer.save()

    def perform_destroy(self, instance):
        _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        if getattr(self.request.user, "role", None) != "ADMIN":
            raise PermissionDenied("Solo los administradores pueden eliminar anuncios.")
        instance.delete()
