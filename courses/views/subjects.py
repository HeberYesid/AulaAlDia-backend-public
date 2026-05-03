"""Subject and enrollment views."""

import csv

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model
from django.utils.decorators import method_decorator
from django.db.models import Avg, Count, DecimalField, Prefetch, Q, Sum, Value
from django.db.models.functions import Coalesce

from rest_framework import viewsets, permissions, status, decorators, parsers, views
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiTypes, inline_serializer
from rest_framework import serializers

from accounts.ratelimit import ratelimit_upload
from accounts.audit import TenantOperationAuditMixin

from courses.models import (
    Bulletin,
    Subject,
    Enrollment,
    AcademicPeriod,
    Absence,
    StudentExerciseResult,
    get_academic_settings_for_tenant,
    validate_grade_value_for_tenant,
)
from courses.models_curriculum import CourseSubject
from courses.serializers import (
    BulletinListSerializer,
    SubjectSerializer,
    EnrollmentSerializer,
    CSVUploadSerializer,
)
from courses.serializers_curriculum import CourseSubjectSerializer
from courses.permissions import (
    IsAdmin,
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
)
from courses.services import process_enrollments_csv, process_results_csv
from courses.subject_identity import decode_subject_api_id
from courses.services_bulletins_official import build_financial_hold_lookup

from .helpers import (
    _is_tutor,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_period,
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

    @staticmethod
    def _prefetch_filtered_results(enrollments_qs, school_year):
        filtered_results_qs = _filter_queryset_by_school_year_period(
            StudentExerciseResult.objects.select_related("exercise"),
            school_year,
            period_year_lookup="exercise__academic_period__year",
        ).filter(exercise__academic_period__isnull=False)
        return enrollments_qs.prefetch_related(
            Prefetch(
                "results",
                queryset=filtered_results_qs,
                to_attr="filtered_results",
            )
        )

    @staticmethod
    def _prefetch_results_and_absences(enrollments_qs):
        return enrollments_qs.prefetch_related(
            Prefetch(
                "results",
                queryset=StudentExerciseResult.objects.select_related("exercise"),
                to_attr="prefetched_results",
            ),
            Prefetch(
                "absences",
                queryset=Absence.objects.only("id", "enrollment_id", "justified"),
                to_attr="prefetched_absences",
            ),
        )

    @staticmethod
    def _stats_from_prefetched_results(enrollment, *, include_absence_stats=False):
        filtered_results = getattr(enrollment, "filtered_results", None)
        if filtered_results is None:
            filtered_results = getattr(enrollment, "prefetched_results", None)

        if filtered_results is None:
            return enrollment.stats()

        graded_results = [result for result in filtered_results if result.score is not None]
        graded_count = len(graded_results)
        submitted_count = sum(
            1
            for result in filtered_results
            if result.status == StudentExerciseResult.Status.SUBMITTED
        )
        average_score = 0.0
        if graded_count > 0:
            average_score = round(
                sum(float(result.score) for result in graded_results) / graded_count,
                2,
            )
        grade = (
            float(enrollment.manual_final_grade)
            if enrollment.manual_final_grade is not None
            else 0.0
        )

        stats = {
            "total_exercises": graded_count,
            "graded_count": graded_count,
            "submitted_count": submitted_count,
            "average_score": average_score,
            "grade": grade,
            "has_manual_grade": enrollment.manual_final_grade is not None,
        }

        if not include_absence_stats:
            return stats

        prefetched_absences = getattr(enrollment, "prefetched_absences", None)
        if prefetched_absences is None:
            fallback = enrollment.stats()
            stats["total_absences"] = fallback.get("total_absences", 0)
            stats["justified_absences"] = fallback.get("justified_absences", 0)
            stats["unjustified_absences"] = fallback.get("unjustified_absences", 0)
            return stats

        total_absences = len(prefetched_absences)
        justified_absences = sum(1 for absence in prefetched_absences if absence.justified)

        stats["total_absences"] = total_absences
        stats["justified_absences"] = justified_absences
        stats["unjustified_absences"] = total_absences - justified_absences
        return stats

    @staticmethod
    def _is_course_subject_identifier(raw_pk):
        try:
            subject_type, _ = decode_subject_api_id(raw_pk)
        except ValueError:
            return False
        return subject_type == "course_subject"

    def _build_course_subject_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        qs = CourseSubject.objects.select_related(
            "teacher",
            "course",
            "course__grade_level",
            "course__section",
            "course__school_year",
            "curriculum_subject",
            "curriculum_subject__curriculum",
        ).prefetch_related("enrollments")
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
                Q(course__school_year=active_school_year)
                | Q(
                    course__school_year__isnull=True,
                    course__academic_period__year__gte=active_school_year.start_date.year,
                    course__academic_period__year__lte=active_school_year.end_date.year,
                )
                | Q(
                    exercises__academic_period__year__gte=active_school_year.start_date.year,
                    exercises__academic_period__year__lte=active_school_year.end_date.year,
                )
                | Q(
                    enrollments__created_at__date__gte=active_school_year.start_date,
                    enrollments__created_at__date__lte=active_school_year.end_date,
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
        return qs.filter(enrollments__student=user).distinct()

    def _get_target_subject(self, raw_pk=None):
        raw_value = raw_pk if raw_pk is not None else self.kwargs.get(self.lookup_field or "pk")
        subject_type, object_pk = decode_subject_api_id(raw_value)
        if subject_type == "course_subject":
            return get_object_or_404(self._build_course_subject_queryset(), pk=object_pk)
        return super().get_object()

    def _subject_identity_payload(self, subject):
        if isinstance(subject, CourseSubject):
            return {
                "subject_id": -subject.id,
                "subject_code": subject.code,
                "subject_name": subject.curriculum_subject.name,
                "tenant": subject.tenant,
            }
        return {
            "subject_id": subject.id,
            "subject_code": subject.code,
            "subject_name": subject.name,
            "tenant": subject.tenant,
        }

    def perform_create(self, serializer):
        _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        serializer.save()

    def get_object(self):
        return self._get_target_subject()

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        # Preload the course tree and enrollments used by the list serializer.
        qs = Subject.objects.select_related(
            "teacher",
            "course",
            "course__grade_level",
            "course__section",
            "course__school_year",
        ).prefetch_related("enrollments")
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
            qs = qs.annotate(
                enrollments_count=Count(
                    "enrollments",
                    filter=Q(enrollments__student__tutor=user),
                    distinct=True,
                )
            )
            return qs.filter(
                Q(enrollments__student__tutor=user) | Q(enrollments__student=user)
            ).distinct()
        # Students: subjects where enrolled
        return qs.filter(enrollments__student=user).distinct()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [permissions.IsAuthenticated(), IsAdmin()]
        if self.action == "upload_enrollments_csv":
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        if self.action == "upload_results_csv":
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        if isinstance(instance, CourseSubject):
            serializer = CourseSubjectSerializer(instance, context={"request": request})
            return Response(serializer.data)
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if isinstance(instance, CourseSubject):
            detail = (
                "Las materias generadas desde la malla del curso no se eliminan desde este módulo. "
                "Debes actualizar la malla o el curso asociado."
            )
            return Response(
                {
                    "detail": detail,
                    "message": detail,
                    "error_code": "COURSE_SUBJECT_DELETE_UNSUPPORTED",
                },
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)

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
    @decorators.action(detail=True, methods=["get", "post", "patch"], url_path="enrollments")
    def enrollments(self, request, pk=None):
        subject = self.get_object()
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        is_course_subject = isinstance(subject, CourseSubject)
        if request.method == "GET":
            user_role = getattr(request.user, "role", None)
            enrollments = self._active_year_enrollment_queryset(
                subject.enrollments.select_related("student"),
                active_school_year,
            )

            if user_role == "TEACHER":
                return Response(
                    {
                        "count": enrollments.count(),
                    }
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
                    "subject_id": e.subject_id,
                }
                for e in enrollments
            ]
            return Response(data)
        elif request.method == "POST":
            if getattr(request.user, "role", None) != "ADMIN":
                return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)
            serializer = EnrollmentSerializer(
                data=request.data,
                context={
                    "request": request,
                    **({"course_subject": subject} if is_course_subject else {"subject": subject}),
                },
            )
            serializer.is_valid(raise_exception=True)
            enrollment = serializer.save()
            return Response(EnrollmentSerializer(enrollment).data, status=status.HTTP_201_CREATED)
        else:
            if getattr(request.user, "role", None) != "ADMIN":
                return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)

            enrollment_id = request.data.get("enrollment_id")
            manual_final_grade = request.data.get("manual_final_grade")

            if enrollment_id is None or manual_final_grade is None:
                return Response(
                    {"detail": "Debes enviar enrollment_id y manual_final_grade (1.0 a 5.0)."},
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
                        AcademicPeriod.objects.all(),
                        "tenant",
                        request,
                        include_unscoped=False,
                    ),
                    id=academic_period_id,
                )
                if period.is_grade_locked():
                    return Response(
                        {"detail": "El periodo académico seleccionado tiene bloqueo de notas."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            enrollments_qs = self._active_year_enrollment_queryset(
                subject.enrollments,
                active_school_year,
            )
            enrollment = get_object_or_404(enrollments_qs, id=enrollment_id)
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
            result = process_enrollments_csv(subject, file_serializer.validated_data["file"])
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
        exercises_count = _filter_queryset_by_school_year_period(
            subject.exercises.all(),
            active_school_year,
            period_year_lookup="academic_period__year",
        ).count()
        identity = self._subject_identity_payload(subject)
        settings = get_academic_settings_for_tenant(identity["tenant"])
        enrollments_qs = self._active_year_enrollment_queryset(
            subject.enrollments.select_related("student").all(),
            active_school_year,
        )
        if _is_tutor(request.user):
            enrollments_qs = enrollments_qs.filter(student__tutor=request.user)

        enrollments = list(self._prefetch_filtered_results(enrollments_qs, active_school_year))

        items = []
        grades = []
        average_scores = []
        graded_totals = 0
        submitted_totals = 0
        for e in enrollments:
            s = self._stats_from_prefetched_results(e)
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "total_exercises": s["total_exercises"],
                    "graded_count": s["graded_count"],
                    "submitted_count": s["submitted_count"],
                    "average_score": s["average_score"],
                    "grade": s["grade"],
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
                round(sum(average_scores) / len(average_scores), 2) if average_scores else 0.0
            ),
            "total_graded_results": graded_totals,
            "total_submitted_results": submitted_totals,
        }
        return Response(
            {
                "subject_id": identity["subject_id"],
                "subject_code": identity["subject_code"],
                "subject_name": identity["subject_name"],
                "total_exercises": exercises_count,
                "academic_settings": (
                    {
                        "period_scheme": settings.period_scheme,
                        "min_grade": str(settings.min_grade),
                        "max_grade": str(settings.max_grade),
                        "passing_grade": str(settings.passing_grade),
                        "lock_grades_after_deadline": settings.lock_grades_after_deadline,
                    }
                    if settings
                    else None
                ),
                "enrollments": items,
                "aggregates": aggregates,
            }
        )

    @extend_schema(
        summary="Get multiple subject dashboards",
        description=(
            "Returns lightweight aggregate metrics for multiple subjects in a single request. "
            "Use query param ids=1,2,3 to limit response to specific subjects."
        ),
        responses={
            200: inline_serializer(
                name="SubjectDashboardBatchResponse",
                fields={
                    "results": serializers.ListField(child=serializers.DictField()),
                },
            )
        },
    )
    @decorators.action(detail=False, methods=["get"], url_path="dashboard-batch")
    def dashboard_batch(self, request):
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )

        subjects_qs = self.get_queryset()

        raw_ids = request.query_params.get("ids", "")
        if raw_ids:
            parsed_ids = []
            for raw_id in raw_ids.split(","):
                raw_id = raw_id.strip()
                if not raw_id:
                    continue
                try:
                    parsed_ids.append(int(raw_id))
                except ValueError:
                    continue
            if parsed_ids:
                subjects_qs = subjects_qs.filter(id__in=parsed_ids)
            else:
                return Response({"results": []})

        subjects = list(subjects_qs)
        if not subjects:
            return Response({"results": []})

        subject_ids = [subject.id for subject in subjects]

        enrollments_qs = self._active_year_enrollment_queryset(
            Enrollment.objects.filter(subject_id__in=subject_ids),
            active_school_year,
        )

        grades_by_subject = {
            row["subject_id"]: float(row["avg_grade"] or 0)
            for row in enrollments_qs.values("subject_id").annotate(
                avg_grade=Avg(
                    Coalesce(
                        "manual_final_grade",
                        Value(0),
                        output_field=DecimalField(max_digits=3, decimal_places=2),
                    )
                )
            )
        }

        subject_results_qs = _filter_queryset_by_school_year_period(
            StudentExerciseResult.objects.filter(enrollment__subject_id__in=subject_ids),
            active_school_year,
            period_year_lookup="exercise__academic_period__year",
        ).filter(exercise__academic_period__isnull=False)

        results_by_subject = {
            row["enrollment__subject_id"]: row
            for row in subject_results_qs.values("enrollment__subject_id").annotate(
                graded_count=Count("id", filter=Q(score__isnull=False)),
                submitted_count=Count(
                    "id",
                    filter=Q(status=StudentExerciseResult.Status.SUBMITTED),
                ),
                score_sum=Sum("score", filter=Q(score__isnull=False)),
            )
        }

        payload = []
        for subject in subjects:
            result_row = results_by_subject.get(subject.id, {})
            graded_count = result_row.get("graded_count") or 0
            submitted_count = result_row.get("submitted_count") or 0
            score_sum = float(result_row.get("score_sum") or 0)
            avg_score = round(score_sum / graded_count, 2) if graded_count > 0 else 0.0

            payload.append(
                {
                    "subject_id": subject.id,
                    "subject_code": subject.code,
                    "subject_name": subject.name,
                    "aggregates": {
                        "avg_grade": round(grades_by_subject.get(subject.id, 0.0), 2),
                        "avg_score": avg_score,
                        "total_graded_results": graded_count,
                        "total_submitted_results": submitted_count,
                    },
                }
            )

        return Response({"results": payload})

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
        identity = self._subject_identity_payload(subject)
        # Prepare CSV with score-based columns
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="{identity["subject_code"]}_consolidado.csv"'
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
        enrollments_qs = self._active_year_enrollment_queryset(
            subject.enrollments.select_related("student").all(),
            active_school_year,
        )
        if _is_tutor(request.user):
            enrollments_qs = enrollments_qs.filter(student__tutor=request.user)

        enrollments = self._prefetch_filtered_results(enrollments_qs, active_school_year)
        for e in enrollments:
            s = self._stats_from_prefetched_results(e)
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
            result = process_results_csv(subject, file_serializer.validated_data["file"])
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
            return Response(
                {"detail": "Access denied. You do not have access to this institution."},
                status=status.HTTP_403_FORBIDDEN,
            )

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

        enrollments = SubjectViewSet._prefetch_results_and_absences(enrollments)

        items = []
        student_ids = list({e.student_id for e in enrollments})
        bulletin_by_student = {}
        if student_ids:
            bulletins_qs = Bulletin.objects.filter(
                tenant=active_tenant,
                student_id__in=student_ids,
                academic_period__year__gte=active_school_year.start_date.year,
                academic_period__year__lte=active_school_year.end_date.year,
            ).select_related("student", "academic_period")
            financial_hold_pairs = build_financial_hold_lookup(bulletins=bulletins_qs)
            bulletin_rows = BulletinListSerializer(
                bulletins_qs,
                many=True,
                context={
                    "request": request,
                    "financial_hold_pairs": financial_hold_pairs,
                },
            ).data
            student_by_bulletin = {b.id: b.student_id for b in bulletins_qs}
            for row in bulletin_rows:
                student_id = student_by_bulletin.get(row.get("id"))
                if student_id is None:
                    continue
                previous = bulletin_by_student.get(student_id)
                if previous is None or row.get("sequence", 0) > previous.get("sequence", 0):
                    bulletin_by_student[student_id] = row

        for e in enrollments:
            bulletin = bulletin_by_student.get(e.student_id) or {}
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "student_name": f"{e.student.first_name} {e.student.last_name}".strip(),
                    "subject_id": e.subject.id,
                    "subject_code": e.subject.code,
                    "subject_name": e.subject.name,
                    "stats": {
                        **SubjectViewSet._stats_from_prefetched_results(
                            e,
                            include_absence_stats=True,
                        ),
                        "bulletin_id": bulletin.get("id"),
                        "bulletin_official_status": bulletin.get("official_status"),
                        "can_download_official_pdf": bulletin.get(
                            "can_download_official_pdf", False
                        ),
                        "financial_hold_active": bulletin.get("financial_hold_active", False),
                        "financial_hold_message": bulletin.get("financial_hold_message"),
                    },
                }
            )
        return Response({"enrollments": items})
