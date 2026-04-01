"""Teacher evaluation views (anonymous student feedback)."""

from django.db.models import Q
from django.utils.decorators import method_decorator
from rest_framework import decorators, permissions, viewsets
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied

from accounts.audit import TenantOperationAuditMixin
from accounts.ratelimit import ratelimit_api_write
from courses.models import Enrollment, TeacherEvaluation
from courses.permissions import IsStudent, IsTeacherOrAdmin
from courses.serializers import TeacherEvaluationSerializer

from .helpers import (
    _active_academic_period_for_request,
    _active_school_year_for_request,
    _active_tenant_for_request,
    _is_global_support_user,
    _tenant_scope_or_none,
)


class TeacherEvaluationViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = TeacherEvaluationSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get_permissions(self):
        if self.action in {
            "create",
            "list",
            "retrieve",
            "my",
            "evaluation_options",
        }:
            return [permissions.IsAuthenticated(), IsStudent()]
        if self.action == "report":
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)

        qs = TeacherEvaluation.objects.select_related(
            "teacher",
            "enrollment",
            "enrollment__student",
            "enrollment__subject",
            "enrollment__course_subject",
            "enrollment__course_subject__curriculum_subject",
            "academic_period",
        )

        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=True,
            require_active_school_year=True,
            require_active_academic_period=True,
        )

        active_school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        qs = qs.filter(
            Q(
                enrollment__created_at__date__gte=active_school_year.start_date,
                enrollment__created_at__date__lte=active_school_year.end_date,
            )
            | Q(
                enrollment__course_subject__course__academic_period__year__gte=active_school_year.start_date.year,
                enrollment__course_subject__course__academic_period__year__lte=active_school_year.end_date.year,
            )
        )

        if role == "STUDENT":
            qs = qs.filter(enrollment__student=user)
        elif role == "TEACHER":
            qs = qs.filter(teacher=user)
        elif role == "ADMIN" or _is_global_support_user(user):
            pass
        else:
            qs = qs.none()

        return qs.distinct().order_by("-created_at")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["active_tenant"] = _active_tenant_for_request(self.request)
        context["active_school_year"] = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        context["active_period"] = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        return context

    @method_decorator(ratelimit_api_write)
    def create(self, request, *args, **kwargs):
        active_tenant = _active_tenant_for_request(request)
        if active_tenant is None:
            raise PermissionDenied("Access denied. You do not have access to this institution.")
        _active_school_year_for_request(request, require_active_school_year=True)
        _active_academic_period_for_request(request, require_active_academic_period=True)
        return super().create(request, *args, **kwargs)

    @decorators.action(detail=False, methods=["get"], url_path="my")
    def my(self, request):
        serializer = self.get_serializer(self.get_queryset(), many=True)
        return Response(serializer.data)

    @decorators.action(detail=False, methods=["get"], url_path="options")
    def evaluation_options(self, request):
        active_tenant = _active_tenant_for_request(request)
        if active_tenant is None:
            raise PermissionDenied("Access denied. You do not have access to this institution.")
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        active_period = _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )

        enrollments = Enrollment.objects.select_related(
            "subject",
            "subject__teacher",
            "course_subject",
            "course_subject__teacher",
            "course_subject__curriculum_subject",
            "course_subject__course",
            "course_subject__course__academic_period",
        ).filter(student=request.user)

        if active_tenant is not None:
            enrollments = enrollments.filter(tenant=active_tenant)
        elif not _is_global_support_user(request.user):
            enrollments = enrollments.none()

        enrollments = enrollments.filter(
            Q(
                created_at__date__gte=active_school_year.start_date,
                created_at__date__lte=active_school_year.end_date,
            )
            | Q(
                course_subject__course__academic_period__year__gte=active_school_year.start_date.year,
                course_subject__course__academic_period__year__lte=active_school_year.end_date.year,
            )
        ).filter(Q(subject__teacher__isnull=False) | Q(course_subject__teacher__isnull=False))

        existing = TeacherEvaluation.objects.filter(
            enrollment_id__in=enrollments.values_list("id", flat=True)
        )
        if active_tenant is not None:
            existing = existing.filter(tenant=active_tenant)
        else:
            existing = existing.filter(tenant__isnull=True)
        if active_period is not None:
            existing = existing.filter(academic_period=active_period)
        else:
            existing = existing.filter(academic_period__isnull=True)

        evaluated_ids = set(existing.values_list("enrollment_id", flat=True))

        options = []
        for enrollment in enrollments:
            if enrollment.id in evaluated_ids:
                continue

            if enrollment.subject_id and enrollment.subject:
                subject_id = enrollment.subject.id
                course_subject_id = None
                subject_name = enrollment.subject.name
                subject_code = enrollment.subject.code
                teacher = enrollment.subject.teacher
            elif enrollment.course_subject_id and enrollment.course_subject:
                subject_id = None
                course_subject_id = enrollment.course_subject.id
                subject_name = (
                    enrollment.course_subject.curriculum_subject.name
                    if enrollment.course_subject.curriculum_subject
                    else enrollment.course_subject.code
                )
                subject_code = enrollment.course_subject.code
                teacher = enrollment.course_subject.teacher
            else:
                continue

            if teacher is None:
                continue

            teacher_name = f"{teacher.first_name} {teacher.last_name}".strip() or teacher.email
            options.append(
                {
                    "enrollment_id": enrollment.id,
                    "subject_id": subject_id,
                    "course_subject_id": course_subject_id,
                    "subject_name": subject_name,
                    "subject_code": subject_code,
                    "teacher_id": teacher.id,
                    "teacher_name": teacher_name,
                }
            )

        options.sort(key=lambda item: (item["subject_name"], item["teacher_name"]))
        return Response({"options": options})

    @decorators.action(detail=False, methods=["get"], url_path="report")
    def report(self, request):
        user = request.user
        role = getattr(user, "role", None)
        queryset = self.get_queryset()

        teacher_filter = request.query_params.get("teacher_id")
        subject_filter = request.query_params.get("subject_id")
        course_subject_filter = request.query_params.get("course_subject_id")

        if role == "TEACHER":
            queryset = queryset.filter(teacher=user)
        elif role == "ADMIN" or _is_global_support_user(user):
            if teacher_filter:
                queryset = queryset.filter(teacher_id=teacher_filter)

        if subject_filter:
            queryset = queryset.filter(enrollment__subject_id=subject_filter)
        if course_subject_filter:
            queryset = queryset.filter(enrollment__course_subject_id=course_subject_filter)

        grouped_rows = {}

        summary_totals = {
            "total_responses": 0,
            "clarity": 0,
            "methodology": 0,
            "engagement": 0,
            "respect": 0,
            "overall": 0,
        }

        for evaluation in queryset:
            enrollment = evaluation.enrollment
            if enrollment.subject_id and enrollment.subject:
                subject_id = enrollment.subject.id
                course_subject_id = None
                subject_name = enrollment.subject.name
                subject_code = enrollment.subject.code
            elif enrollment.course_subject_id and enrollment.course_subject:
                subject_id = None
                course_subject_id = enrollment.course_subject.id
                subject_name = (
                    enrollment.course_subject.curriculum_subject.name
                    if enrollment.course_subject.curriculum_subject
                    else "Materia no disponible"
                )
                subject_code = enrollment.course_subject.code
            else:
                subject_id = None
                course_subject_id = None
                subject_name = "Materia no disponible"
                subject_code = "SIN_MATERIA"

            key = (evaluation.teacher_id, subject_id, course_subject_id)
            if key not in grouped_rows:
                teacher_name = (
                    f"{evaluation.teacher.first_name} {evaluation.teacher.last_name}".strip()
                    or evaluation.teacher.email
                )
                grouped_rows[key] = {
                    "teacher": {
                        "id": evaluation.teacher_id,
                        "name": teacher_name,
                    },
                    "subject": {
                        "subject_id": subject_id,
                        "course_subject_id": course_subject_id,
                        "name": subject_name,
                        "code": subject_code,
                    },
                    "_totals": {
                        "count": 0,
                        "clarity": 0,
                        "methodology": 0,
                        "engagement": 0,
                        "respect": 0,
                        "overall": 0,
                    },
                    "comments": [],
                }

            bucket = grouped_rows[key]
            bucket_totals = bucket["_totals"]
            bucket_totals["count"] += 1
            bucket_totals["clarity"] += evaluation.clarity_score
            bucket_totals["methodology"] += evaluation.methodology_score
            bucket_totals["engagement"] += evaluation.engagement_score
            bucket_totals["respect"] += evaluation.respect_score
            bucket_totals["overall"] += evaluation.overall_score

            if evaluation.comment and len(bucket["comments"]) < 5:
                bucket["comments"].append(
                    {
                        "comment": evaluation.comment,
                        "created_at": evaluation.created_at,
                    }
                )

            summary_totals["total_responses"] += 1
            summary_totals["clarity"] += evaluation.clarity_score
            summary_totals["methodology"] += evaluation.methodology_score
            summary_totals["engagement"] += evaluation.engagement_score
            summary_totals["respect"] += evaluation.respect_score
            summary_totals["overall"] += evaluation.overall_score

        rows = []
        for bucket in grouped_rows.values():
            count = max(bucket["_totals"]["count"], 1)

            rows.append(
                {
                    "teacher": bucket["teacher"],
                    "subject": bucket["subject"],
                    "metrics": {
                        "responses_count": bucket["_totals"]["count"],
                        "avg_clarity": round(bucket["_totals"]["clarity"] / count, 2),
                        "avg_methodology": round(bucket["_totals"]["methodology"] / count, 2),
                        "avg_engagement": round(
                            bucket["_totals"]["engagement"] / count,
                            2,
                        ),
                        "avg_respect": round(bucket["_totals"]["respect"] / count, 2),
                        "avg_overall": round(bucket["_totals"]["overall"] / count, 2),
                    },
                    "comments": bucket["comments"],
                }
            )

        rows.sort(
            key=lambda item: (
                -item["metrics"]["responses_count"],
                item["teacher"]["name"],
                item["subject"]["name"],
            )
        )

        summary_count = max(summary_totals["total_responses"], 1)

        payload = {
            "summary": {
                "total_responses": summary_totals["total_responses"],
                "avg_clarity": round(
                    summary_totals["clarity"] / summary_count,
                    2,
                )
                if summary_totals["total_responses"]
                else 0,
                "avg_methodology": round(
                    summary_totals["methodology"] / summary_count,
                    2,
                )
                if summary_totals["total_responses"]
                else 0,
                "avg_engagement": round(
                    summary_totals["engagement"] / summary_count,
                    2,
                )
                if summary_totals["total_responses"]
                else 0,
                "avg_respect": round(
                    summary_totals["respect"] / summary_count,
                    2,
                )
                if summary_totals["total_responses"]
                else 0,
                "avg_overall": round(
                    summary_totals["overall"] / summary_count,
                    2,
                )
                if summary_totals["total_responses"]
                else 0,
            },
            "results": rows,
        }
        return Response(payload)
