"""Subject and enrollment views."""

import csv

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model
from django.utils.decorators import method_decorator
from django.db.models import Q

from rest_framework import viewsets, permissions, status, decorators, parsers, views
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiTypes, inline_serializer
from rest_framework import serializers

from accounts.ratelimit import ratelimit_upload
from accounts.audit import TenantOperationAuditMixin

from courses.models import (
    Subject,
    Enrollment,
    AcademicPeriod,
    get_academic_settings_for_tenant,
    validate_grade_value_for_tenant,
)
from courses.serializers import (
    SubjectSerializer,
    EnrollmentSerializer,
    CSVUploadSerializer,
)
from courses.permissions import (
    IsAdmin,
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
)
from courses.services import process_enrollments_csv, process_results_csv

from .helpers import (
    _is_tutor,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _tenant_scope_or_none,
)

User = get_user_model()


class SubjectViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = SubjectSerializer
    permission_classes = [permissions.IsAuthenticated]

    @staticmethod
    def _active_year_enrollment_queryset(enrollments_qs, school_year):
        return enrollments_qs.filter(
            Q(
                created_at__date__gte=school_year.start_date,
                created_at__date__lte=school_year.end_date,
            )
            | Q(
                course_subject__course__academic_period__year__gte=school_year.start_date.year,
                course_subject__course__academic_period__year__lte=school_year.end_date.year,
            )
        ).distinct()

    def perform_create(self, serializer):
        _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        serializer.save()

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = (
            role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        )
        # Annotate to avoid N+1 queries when getting enrollments_count
        qs = Subject.objects.select_related("teacher").prefetch_related("enrollments")
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
            require_active_school_year=True,
        )
        active_school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )

        if active_school_year is not None and not _is_global_support_user(user):
            qs = qs.filter(
                Q(
                    created_at__date__gte=active_school_year.start_date,
                    created_at__date__lte=active_school_year.end_date,
                )
                | Q(
                    exercises__academic_period__year__gte=active_school_year.start_date.year,
                    exercises__academic_period__year__lte=active_school_year.end_date.year,
                )
                | Q(
                    enrollments__created_at__date__gte=active_school_year.start_date,
                    enrollments__created_at__date__lte=active_school_year.end_date,
                )
                | Q(
                    enrollments__course_subject__course__academic_period__year__gte=active_school_year.start_date.year,
                    enrollments__course_subject__course__academic_period__year__lte=active_school_year.end_date.year,
                )
            ).distinct()

        if role == "ADMIN" or _is_global_support_user(user):
            return qs
        if role == "TEACHER":
            return qs.filter(Q(teacher=user) | Q(enrollments__student=user)).distinct()
        if _is_tutor(user):
            return qs.filter(
                Q(enrollments__student__tutor=user) | Q(enrollments__student=user)
            ).distinct()
        # Students: subjects where enrolled
        return qs.filter(enrollments__student=user).distinct()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [permissions.IsAuthenticated(), IsAdmin()]
        if self.action in ["upload_enrollments_csv", "upload_results_csv"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    @extend_schema(
        methods=["GET"],
        summary="List enrollments for a subject",
        description="Returns a list of students enrolled in the subject.",
        responses={200: EnrollmentSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        summary="Enroll a student",
        description="Enroll a student in the subject.",
        request=EnrollmentSerializer,
        responses={201: EnrollmentSerializer},
    )
    @decorators.action(
        detail=True, methods=["get", "post", "patch"], url_path="enrollments"
    )
    def enrollments(self, request, pk=None):
        subject = self.get_object()
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        if request.method == "GET":
            enrollments = self._active_year_enrollment_queryset(
                subject.enrollments.select_related("student"),
                active_school_year,
            )
            if _is_tutor(request.user):
                enrollments = enrollments.filter(student__tutor=request.user)
            data = [
                {
                    "id": e.id,
                    "student": {
                        "id": e.student.id,
                        "email": e.student.email,
                        "first_name": e.student.first_name,
                        "last_name": e.student.last_name,
                    },
                    "manual_final_grade": e.manual_final_grade,
                    "created_at": e.created_at,
                    "course_subject_id": e.course_subject_id,
                }
                for e in enrollments
            ]
            return Response(data)
        elif request.method == "POST":
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )
            serializer = EnrollmentSerializer(
                data=request.data, context={"request": request, "subject": subject}
            )
            serializer.is_valid(raise_exception=True)
            enrollment = serializer.save()
            return Response(
                EnrollmentSerializer(enrollment).data, status=status.HTTP_201_CREATED
            )
        else:
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )

            enrollment_id = request.data.get("enrollment_id")
            manual_final_grade = request.data.get("manual_final_grade")

            if enrollment_id is None or manual_final_grade is None:
                return Response(
                    {
                        "detail": "Debes enviar enrollment_id y manual_final_grade (1.0 a 5.0)."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                parsed_grade = float(manual_final_grade)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "manual_final_grade debe ser un número válido."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            active_tenant = _active_tenant_for_request(request)
            try:
                validate_grade_value_for_tenant(parsed_grade, active_tenant)
            except Exception as exc:
                return Response(
                    {"detail": str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            academic_period_id = request.data.get("academic_period_id")
            if academic_period_id:
                period = get_object_or_404(
                    _tenant_scope_or_none(
                        AcademicPeriod.objects.all(), "tenant", request
                    ),
                    id=academic_period_id,
                )
                if period.is_grade_locked():
                    return Response(
                        {
                            "detail": "El periodo académico seleccionado tiene bloqueo de notas."
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            enrollments_qs = self._active_year_enrollment_queryset(
                subject.enrollments,
                active_school_year,
            )
            enrollment = get_object_or_404(enrollments_qs, id=enrollment_id)
            if (
                getattr(request.user, "role", None) == "TEACHER"
                and subject.teacher_id != request.user.id
            ):
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )

            enrollment.manual_final_grade = round(parsed_grade, 2)
            enrollment.save(update_fields=["manual_final_grade"])
            return Response(EnrollmentSerializer(enrollment).data)

    @extend_schema(
        summary="Upload enrollments via CSV",
        description="Upload a CSV file to bulk enroll students. Required columns: email. Optional: first_name, last_name.",
        request=CSVUploadSerializer,
        responses={
            200: inline_serializer(
                name="EnrollmentCSVResponse",
                fields={
                    "created": serializers.IntegerField(),
                    "existed": serializers.IntegerField(),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            )
        },
    )
    @decorators.action(
        detail=True,
        methods=["post"],
        url_path="enrollments/upload-csv",
        parser_classes=[parsers.MultiPartParser],
    )
    @method_decorator(ratelimit_upload)
    def upload_enrollments_csv(self, request, pk=None):
        subject = self.get_object()
        _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        file_serializer = CSVUploadSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)

        try:
            result = process_enrollments_csv(
                subject, file_serializer.validated_data["file"]
            )
            return Response(result)
        except Exception as e:
            # If it's a specific validation error from the service
            if hasattr(e, "detail"):
                return Response(e.detail, status=400)
            # Generic error fallback (though validation errors are preferred)
            return Response({"detail": str(e)}, status=400)

    @extend_schema(
        summary="Get subject dashboard",
        description="Returns aggregated score stats and final grades for the subject.",
        responses={
            200: inline_serializer(
                name="SubjectDashboardResponse",
                fields={
                    "subject_id": serializers.IntegerField(),
                    "subject_code": serializers.CharField(),
                    "subject_name": serializers.CharField(),
                    "total_exercises": serializers.IntegerField(),
                    "enrollments": serializers.ListField(child=serializers.DictField()),
                    "aggregates": serializers.DictField(),
                },
            )
        },
    )
    @decorators.action(detail=True, methods=["get"], url_path="dashboard")
    def dashboard(self, request, pk=None):
        subject = self.get_object()
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        exercises_count = subject.exercises.filter(
            academic_period__year__gte=active_school_year.start_date.year,
            academic_period__year__lte=active_school_year.end_date.year,
        ).count()
        settings = get_academic_settings_for_tenant(subject.tenant)
        enrollments = self._active_year_enrollment_queryset(
            subject.enrollments.select_related("student").all(),
            active_school_year,
        )
        if _is_tutor(request.user):
            enrollments = enrollments.filter(student__tutor=request.user)

        items = []
        grades = []
        average_scores = []
        graded_totals = 0
        submitted_totals = 0
        for e in enrollments:
            s = e.stats()
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "total_exercises": s["total_exercises"],
                    "graded_count": s["graded_count"],
                    "submitted_count": s["submitted_count"],
                    "average_score": s["average_score"],
                    "grade": s["grade"],
                    "grade_label": s.get("grade_label"),
                    "has_manual_grade": s["has_manual_grade"],
                }
            )
            grades.append(s["grade"])
            if s["graded_count"] > 0:
                average_scores.append(s["average_score"])
            graded_totals += s["graded_count"]
            submitted_totals += s["submitted_count"]

        aggregates = {
            "avg_grade": round(sum(grades) / len(grades), 2) if grades else 0.0,
            "avg_score": (
                round(sum(average_scores) / len(average_scores), 2)
                if average_scores
                else 0.0
            ),
            "total_graded_results": graded_totals,
            "total_submitted_results": submitted_totals,
        }
        return Response(
            {
                "subject_id": subject.id,
                "subject_code": subject.code,
                "subject_name": subject.name,
                "total_exercises": exercises_count,
                "academic_settings": (
                    {
                        "period_scheme": settings.period_scheme,
                        "min_grade": str(settings.min_grade),
                        "max_grade": str(settings.max_grade),
                        "passing_grade": str(settings.passing_grade),
                        "lock_grades_after_deadline": settings.lock_grades_after_deadline,
                        "active_grading_scale": (
                            {
                                "id": settings.active_grading_scale.id,
                                "name": settings.active_grading_scale.name,
                                "ranges": [
                                    {
                                        "id": item.id,
                                        "label": item.label,
                                        "min_value": str(item.min_value),
                                        "max_value": str(item.max_value),
                                        "order": item.order,
                                    }
                                    for item in settings.active_grading_scale.ranges.all().order_by(
                                        "order", "min_value"
                                    )
                                ],
                            }
                            if settings.active_grading_scale_id
                            else None
                        ),
                    }
                    if settings
                    else None
                ),
                "enrollments": items,
                "aggregates": aggregates,
            }
        )

    @extend_schema(
        summary="Export results CSV",
        description="Download a CSV with all student grades and score stats.",
        responses={(200, "text/csv"): OpenApiTypes.BINARY},
    )
    @decorators.action(detail=True, methods=["get"], url_path="export-csv")
    def export_csv(self, request, pk=None):
        subject = self.get_object()
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        # Prepare CSV with score-based columns
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="{subject.code}_consolidado.csv"'
        )

        writer = csv.writer(response)
        writer.writerow(
            [
                "student_email",
                "total_exercises",
                "graded_count",
                "submitted_count",
                "average_score",
                "final_grade",
            ]
        )
        enrollments = self._active_year_enrollment_queryset(
            subject.enrollments.select_related("student").all(),
            active_school_year,
        )
        if _is_tutor(request.user):
            enrollments = enrollments.filter(student__tutor=request.user)
        for e in enrollments:
            s = e.stats()
            writer.writerow(
                [
                    e.student.email,
                    s["total_exercises"],
                    s["graded_count"],
                    s["submitted_count"],
                    s["average_score"],
                    s["grade"],
                ]
            )
        return response

    @extend_schema(
        summary="Upload results via CSV",
        description="Upload a CSV file to bulk upload results. Required columns: student_email, exercise_name, score.",
        request=CSVUploadSerializer,
        responses={
            200: inline_serializer(
                name="ResultsCSVResponse",
                fields={
                    "created": serializers.IntegerField(),
                    "updated": serializers.IntegerField(),
                    "skipped": serializers.IntegerField(),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            )
        },
    )
    @decorators.action(
        detail=True,
        methods=["post"],
        url_path="results/upload-csv",
        parser_classes=[parsers.MultiPartParser],
    )
    @method_decorator(ratelimit_upload)
    def upload_results_csv(self, request, pk=None):
        subject = self.get_object()
        _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        file_serializer = CSVUploadSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        try:
            result = process_results_csv(
                subject, file_serializer.validated_data["file"]
            )
            return Response(result)
        except Exception as e:
            if hasattr(e, "detail"):
                return Response(e.detail, status=400)
            return Response({"detail": str(e)}, status=400)


class MyEnrollmentsView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if getattr(user, "role", None) not in ["STUDENT", "TUTOR"]:
            return Response({"detail": "No autorizado."}, status=403)
        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        if active_tenant is None:
            return Response({"enrollments": []})

        tenant_filter = {"tenant": active_tenant}

        if getattr(user, "role", None) == "TUTOR":
            enrollments = Enrollment.objects.filter(
                student__tutor=user,
                **tenant_filter,
            ).select_related("subject", "student")
        else:
            enrollments = Enrollment.objects.filter(
                student=user,
                **tenant_filter,
            ).select_related("subject", "student")

        enrollments = enrollments.filter(
            Q(
                created_at__date__gte=active_school_year.start_date,
                created_at__date__lte=active_school_year.end_date,
            )
            | Q(
                course_subject__course__academic_period__year__gte=active_school_year.start_date.year,
                course_subject__course__academic_period__year__lte=active_school_year.end_date.year,
            )
        ).distinct()
        items = []
        for e in enrollments:
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "student_name": f"{e.student.first_name} {e.student.last_name}".strip(),
                    "subject_id": e.subject.id,
                    "subject_code": e.subject.code,
                    "subject_name": e.subject.name,
                    "stats": e.stats(),
                }
            )
        return Response({"enrollments": items})
