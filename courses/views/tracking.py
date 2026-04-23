"""Student tracking views (observations, absences)."""

from rest_framework import viewsets, permissions, status, decorators, views
from rest_framework.response import Response

from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from rest_framework.exceptions import PermissionDenied, ValidationError
from accounts.audit import TenantOperationAuditMixin

from courses.models import (
    Observation,
    Absence,
)
from courses.serializers import (
    ObservationSerializer,
    AbsenceSerializer,
)
from courses.permissions import (
    IsTeacherOrAdmin,
)

from .helpers import (
    _get_tutor_student_ids,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_academic_period_for_request,
    _filter_queryset_by_academic_period_date,
    _tenant_scope_or_none,
)

User = get_user_model()


class ObservationViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    """ViewSet for managing teacher observations about student behavior."""

    serializer_class = ObservationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        qs = Observation.objects.select_related("teacher", "student", "subject")
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
            require_active_academic_period=True,
        )
        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        qs = _filter_queryset_by_academic_period_date(
            qs,
            active_period,
            date_lookup="occurred_on",
        )

        if role == "ADMIN" or role == "TEACHER" or _is_global_support_user(user):
            # Teachers and admins see all observations
            pass
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = qs.filter(student_id__in=student_ids)
        else:
            # Students only see their own observations
            qs = qs.filter(student=user)

        # Optional query-param filters
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(student_id=student_id)

        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            qs = qs.filter(subject_id=subject_id)

        return qs

    def get_permissions(self):
        if self.action in ["create", "student_options"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        if self.action in ["update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
            ]
        return super().get_permissions()

    @decorators.action(detail=False, methods=["get"], url_path="student-options")
    def student_options(self, request):
        search = request.query_params.get("search", "").strip()
        if len(search) < 2:
            return Response([])

        _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )

        active_tenant = _active_tenant_for_request(request)
        if active_tenant is None and not _is_global_support_user(request.user):
            raise PermissionDenied("Access denied. You do not have access to this institution.")

        students = User.objects.filter(role="STUDENT")
        if active_tenant is not None:
            students = students.filter(tenant=active_tenant)

        search_terms = [term for term in search.split() if term]
        if search_terms:
            query = Q()
            for term in search_terms:
                query &= (
                    Q(first_name__icontains=term)
                    | Q(last_name__icontains=term)
                    | Q(email__icontains=term)
                )
            students = students.filter(query)

        students = students.order_by("first_name", "last_name", "email")[:10]
        data = [
            {
                "id": student.id,
                "email": student.email,
                "full_name": (f"{student.first_name} {student.last_name}".strip() or student.email),
            }
            for student in students
        ]
        return Response(data)

    def perform_destroy(self, instance):
        """Only the author teacher or an admin can delete."""
        user = self.request.user
        if getattr(user, "role", None) != "ADMIN" and instance.teacher_id != user.id:
            raise PermissionDenied(
                "Solo el autor o un administrador puede eliminar esta observaci\u00f3n."
            )
        instance.delete()

    def perform_create(self, serializer):
        _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        serializer.save()

    def perform_update(self, serializer):
        """Only the author teacher or an admin can update."""
        user = self.request.user
        if getattr(user, "role", None) != "ADMIN" and serializer.instance.teacher_id != user.id:
            raise PermissionDenied(
                "Solo el autor o un administrador puede editar esta observaci\u00f3n."
            )
        _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        serializer.save()


class AbsenceViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    """ViewSet for managing student absences (attendance tracking)."""

    serializer_class = AbsenceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action in {
            "list",
            "summary",
        }
        qs = Absence.objects.select_related(
            "enrollment__student",
            "enrollment__subject",
            "enrollment__course_subject",
            "recorded_by",
        )
        active_tenant = _active_tenant_for_request(self.request)
        if active_tenant is not None:
            legacy_filter = Q(
                tenant__slug="legacy-subjects",
                enrollment__student__tenant=active_tenant,
            ) | Q(
                tenant__slug="legacy-subjects",
                enrollment__subject__teacher__tenant=active_tenant,
            ) | Q(
                tenant__slug="legacy-subjects",
                enrollment__course_subject__teacher__tenant=active_tenant,
            )
            qs = qs.filter(Q(tenant=active_tenant) | legacy_filter).distinct()
            _active_academic_period_for_request(
                self.request,
                require_active_academic_period=True,
            )
        elif _is_global_support_user(user):
            _active_academic_period_for_request(
                self.request,
                require_active_academic_period=True,
            )
        elif require_active_tenant:
            raise PermissionDenied("Access denied. You do not have access to this institution.")
        else:
            return qs.none()

        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        qs = _filter_queryset_by_academic_period_date(
            qs,
            active_period,
            date_lookup="date",
        )

        if role == "ADMIN" or _is_global_support_user(user):
            pass  # admins see all
        elif role == "TEACHER":
            qs = qs.filter(
                Q(enrollment__subject__teacher=user)
                | Q(enrollment__course_subject__teacher=user)
            )
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = qs.filter(enrollment__student_id__in=student_ids)
        else:
            # Students only see their own absences
            qs = qs.filter(enrollment__student=user)

        # Optional query-param filters
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(enrollment__student_id=student_id)

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            qs = qs.filter(
                Q(enrollment__subject_id=subject_id)
                | Q(enrollment__course_subject_id=subject_id)
            )

        justified = self.request.query_params.get("justified")
        if justified is not None:
            qs = qs.filter(justified=justified.lower() == "true")

        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(date__gte=date_from)

        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(date__lte=date_to)

        return qs

    def get_permissions(self):
        if self.action in ["create"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        if self.action in ["update", "partial_update", "destroy"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        return super().get_permissions()

    def perform_destroy(self, instance):
        """Only the recording teacher or an admin can delete."""
        user = self.request.user
        if getattr(user, "role", None) != "ADMIN" and instance.recorded_by_id != user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo quien registr\u00f3 la falta o un administrador puede eliminarla."
            )
        instance.delete()

    def perform_update(self, serializer):
        """Only the recording teacher or an admin can update."""
        user = self.request.user
        if getattr(user, "role", None) != "ADMIN" and serializer.instance.recorded_by_id != user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo quien registr\u00f3 la falta o un administrador puede editarla."
            )

        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        absence_date = serializer.validated_data.get("date", serializer.instance.date)
        if active_period is not None and not active_period.contains_date(absence_date):
            raise ValidationError(
                {"date": ("La fecha de la falta debe estar dentro del periodo académico vigente.")}
            )
        serializer.save()

    def perform_create(self, serializer):
        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        absence_date = serializer.validated_data.get("date")
        if absence_date is None:
            raise ValidationError({"date": "La fecha es obligatoria."})
        if active_period is not None and not active_period.contains_date(absence_date):
            raise ValidationError(
                {"date": ("La fecha de la falta debe estar dentro del periodo académico vigente.")}
            )
        serializer.save()

    @decorators.action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """Return per-student absence summary for a given subject."""
        subject_id = request.query_params.get("subject")
        if not subject_id:
            return Response(
                {"detail": "El par\u00e1metro 'subject' es requerido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        qs = self.get_queryset().filter(
            Q(enrollment__subject_id=subject_id) | Q(enrollment__course_subject_id=subject_id)
        )
        stats = (
            qs.values(
                "enrollment__student__email",
                "enrollment__student__first_name",
                "enrollment__student__last_name",
            )
            .annotate(
                total=Count("id"),
                justified_count=Count("id", filter=Q(justified=True)),
                unjustified_count=Count("id", filter=Q(justified=False)),
            )
            .order_by("enrollment__student__first_name")
        )

        result = []
        for s in stats:
            name = f"{s['enrollment__student__first_name']} {s['enrollment__student__last_name']}".strip()
            result.append(
                {
                    "student_email": s["enrollment__student__email"],
                    "student_name": name,
                    "total": s["total"],
                    "justified": s["justified_count"],
                    "unjustified": s["unjustified_count"],
                }
            )

        return Response(result)
