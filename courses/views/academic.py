"""Academic period and bulletin views."""

from django.utils import timezone
from django.shortcuts import get_object_or_404
from django.db import transaction

from rest_framework import viewsets, permissions, status, decorators, views
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError

from accounts.audit import TenantOperationAuditMixin
from courses.models import (
    SchoolYear,
    AcademicPeriod,
    Exercise,
    StudentExerciseResult,
    Enrollment,
    Bulletin,
    Observation,
    BulletinEntry,
    GradingScale,
    get_academic_settings_for_tenant,
)
from notifications.models import Notification as NotifModel
from courses.serializers import (
    SchoolYearSerializer,
    AcademicPeriodSerializer,
    AcademicSettingsDetailSerializer,
    GradingScaleSerializer,
    BulletinListSerializer,
    BulletinSerializer,
)
from courses.permissions import IsAdmin

from .helpers import (
    _get_tutor_student_ids,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_period,
    _tenant_scope_or_none,
)


class AcademicPeriodViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    """CRUD for academic periods. Only admins can create/update/delete/close."""

    serializer_class = AcademicPeriodSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = AcademicPeriod.objects.all()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy", "close"]:
            return [permissions.IsAuthenticated(), IsAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        role = getattr(self.request.user, "role", None)
        require_active_tenant = (
            role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        )
        qs = _tenant_scope_or_none(
            AcademicPeriod.objects.all(),
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
        )
        is_closed = self.request.query_params.get("is_closed")
        if is_closed is not None:
            qs = qs.filter(is_closed=is_closed.lower() == "true")
        year = self.request.query_params.get("year")
        if year is not None:
            qs = qs.filter(year=year)
        active_only = self.request.query_params.get("active")
        if active_only is not None and active_only.lower() == "true":
            today = timezone.localdate()
            qs = qs.filter(start_date__lte=today, end_date__gte=today)
        return qs

    @decorators.action(detail=True, methods=["post"], url_path="close")
    def close(self, request, pk=None):
        """Close an academic period and generate bulletins for all students."""
        period = self.get_object()
        active_tenant = _active_tenant_for_request(request)

        if period.is_closed:
            return Response(
                {"detail": "Este periodo ya fue cerrado."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        period.is_closed = True
        period.closed_at = timezone.now()
        period.save(update_fields=["is_closed", "closed_at"])

        # Gather all enrollments that have exercises in this period
        results_qs = StudentExerciseResult.objects.filter(
            exercise__academic_period=period
        )
        if active_tenant:
            results_qs = results_qs.filter(tenant=active_tenant)
        elif not _is_global_support_user(request.user):
            results_qs = results_qs.none()

        enrollment_ids = results_qs.values_list("enrollment_id", flat=True).distinct()
        enrollments = Enrollment.objects.filter(id__in=enrollment_ids).select_related(
            "student", "subject"
        )

        bulletins_created = 0

        for enrollment in enrollments:
            student = enrollment.student
            # Create or get bulletin for this student + period
            bulletin, created = Bulletin.objects.get_or_create(
                student=student,
                academic_period=period,
                defaults={"tenant": enrollment.tenant},
            )

            if not created:
                # Bulletin already exists — skip to avoid overwriting
                continue

            # Compute period-scoped stats
            period_stats = enrollment.stats(academic_period=period)

            # Compile observations for this student + subject during the period
            obs_qs = Observation.objects.filter(
                student=student,
                subject=enrollment.subject,
                created_at__gte=period.created_at,
                created_at__lte=period.closed_at,
            ).order_by("created_at")

            obs_lines = []
            for obs in obs_qs:
                obs_lines.append(
                    f"[{obs.get_category_display()}] {obs.title}: {obs.description}"
                )
            observations_summary = "\n".join(obs_lines)

            BulletinEntry.objects.create(
                tenant=enrollment.tenant,
                bulletin=bulletin,
                enrollment=enrollment,
                grade=period_stats["grade"],
                average_score=period_stats["average_score"],
                graded_count=period_stats["graded_count"],
                submitted_count=period_stats["submitted_count"],
                total_exercises=period_stats["total_exercises"],
                observations_summary=observations_summary,
                absence_count=period_stats.get("total_absences", 0),
                unjustified_absence_count=period_stats.get("unjustified_absences", 0),
            )

            bulletins_created += 1

        # Send REPORT_READY notifications to all students who got a bulletin
        bulletin_qs = Bulletin.objects.filter(academic_period=period)
        if active_tenant:
            bulletin_qs = bulletin_qs.filter(tenant=active_tenant)
        elif not _is_global_support_user(request.user):
            bulletin_qs = bulletin_qs.none()

        student_ids = bulletin_qs.values_list("student_id", flat=True).distinct()
        notifs = [
            NotifModel(
                recipient_id=sid,
                type=NotifModel.Type.REPORT_READY,
                title=f"\U0001f4cb Bolet\u00edn {period} disponible",
                message=f"Tu bolet\u00edn para {period} ya est\u00e1 disponible. Revisa tus notas.",
                link_url="/my-bulletins",
            )
            for sid in student_ids
        ]
        if notifs:
            NotifModel.objects.bulk_create(notifs)

        return Response(
            {
                "detail": f"Periodo cerrado. Se generaron {bulletins_created} boletines.",
                "bulletins_created": bulletins_created,
            },
            status=status.HTTP_200_OK,
        )


class SchoolYearViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = SchoolYearSerializer
    permission_classes = [permissions.IsAuthenticated, IsAdmin]
    queryset = SchoolYear.objects.all()

    def get_queryset(self):
        require_active_tenant = self.action == "list"
        qs = _tenant_scope_or_none(
            SchoolYear.objects.select_related("created_by", "tenant"),
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
        )

        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == "true")

        year = self.request.query_params.get("year")
        if year:
            qs = qs.filter(start_date__year=year)

        return qs

    def _deactivate_other_active_years(self, school_year):
        SchoolYear.objects.filter(tenant=school_year.tenant, is_active=True).exclude(
            pk=school_year.pk
        ).update(is_active=False, updated_at=timezone.now())

    def _build_deactivation_impact(self, school_year):
        year_start = school_year.start_date.year
        year_end = school_year.end_date.year

        active_before = SchoolYear.objects.filter(
            tenant=school_year.tenant,
            is_active=True,
        ).count()
        active_after = active_before - 1 if school_year.is_active else active_before

        periods_qs = AcademicPeriod.objects.filter(
            tenant=school_year.tenant,
            year__gte=year_start,
            year__lte=year_end,
        )
        periods_count = periods_qs.count()
        open_periods_count = periods_qs.filter(is_closed=False).count()

        exercises_count = Exercise.objects.filter(
            tenant=school_year.tenant,
            academic_period__in=periods_qs,
        ).count()
        results_count = StudentExerciseResult.objects.filter(
            tenant=school_year.tenant,
            exercise__academic_period__in=periods_qs,
        ).count()
        bulletins_count = Bulletin.objects.filter(
            tenant=school_year.tenant,
            academic_period__in=periods_qs,
        ).count()
        enrollments_in_window = Enrollment.objects.filter(
            tenant=school_year.tenant,
            created_at__date__gte=school_year.start_date,
            created_at__date__lte=school_year.end_date,
        ).count()

        warnings = []
        if school_year.is_active and active_after == 0:
            warnings.append(
                "Tu institución quedará sin año escolar activo hasta que actives o crees uno nuevo."
            )
        if open_periods_count > 0:
            warnings.append(
                "Hay periodos académicos abiertos dentro de este rango de años; seguirán abiertos, pero sin un año escolar activo asociado."
            )
        warnings.append(
            "La ventana de matrícula de este año dejará de ser la referencia activa en la configuración académica."
        )

        return {
            "school_year": {
                "id": school_year.id,
                "label": school_year.label,
                "start_date": school_year.start_date,
                "end_date": school_year.end_date,
                "enrollment_open_date": school_year.enrollment_open_date,
                "enrollment_close_date": school_year.enrollment_close_date,
                "evaluation_type": school_year.evaluation_type,
                "is_active": school_year.is_active,
            },
            "impact": {
                "active_school_years_before": active_before,
                "active_school_years_after": max(active_after, 0),
                "will_have_active_school_year_after": active_after > 0,
                "academic_periods_in_range": periods_count,
                "open_academic_periods_in_range": open_periods_count,
                "closed_academic_periods_in_range": max(
                    periods_count - open_periods_count,
                    0,
                ),
                "exercises_linked_to_periods": exercises_count,
                "student_results_linked_to_periods": results_count,
                "bulletins_linked_to_periods": bulletins_count,
                "enrollments_created_in_window": enrollments_in_window,
            },
            "warnings": warnings,
        }

    def perform_create(self, serializer):
        tenant = _active_tenant_for_request(self.request)
        if tenant is None:
            raise ValidationError(
                {"detail": "No hay una institución activa para crear años escolares."}
            )

        if serializer.validated_data.get("is_active"):
            SchoolYear.objects.filter(tenant=tenant, is_active=True).update(
                is_active=False,
                updated_at=timezone.now(),
            )

        serializer.save()

    def perform_update(self, serializer):
        if serializer.validated_data.get("is_active"):
            SchoolYear.objects.filter(
                tenant=serializer.instance.tenant,
                is_active=True,
            ).exclude(pk=serializer.instance.pk).update(
                is_active=False,
                updated_at=timezone.now(),
            )
        serializer.save()

    @decorators.action(detail=True, methods=["post"], url_path="activate")
    def activate(self, request, pk=None):
        school_year = self.get_object()
        current_year = timezone.localdate().year
        if not (school_year.start_date.year <= current_year <= school_year.end_date.year):
            return Response(
                {
                    "detail": (
                        "Solo puedes activar un año escolar que incluya el año actual "
                        f"({current_year})."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            self._deactivate_other_active_years(school_year)
            if not school_year.is_active:
                school_year.is_active = True
                school_year.save(update_fields=["is_active", "updated_at"])

        serializer = self.get_serializer(school_year)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @decorators.action(detail=True, methods=["post"], url_path="deactivate")
    def deactivate(self, request, pk=None):
        school_year = self.get_object()
        if school_year.is_active:
            school_year.is_active = False
            school_year.save(update_fields=["is_active", "updated_at"])

        serializer = self.get_serializer(school_year)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @decorators.action(detail=True, methods=["get"], url_path="deactivation-impact")
    def deactivation_impact(self, request, pk=None):
        school_year = self.get_object()
        payload = self._build_deactivation_impact(school_year)
        return Response(payload, status=status.HTTP_200_OK)


class AcademicSettingsView(views.APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def get(self, request):
        tenant = _active_tenant_for_request(request)
        if tenant is None:
            return Response(
                {
                    "detail": "No hay una institución activa para cargar configuración académica."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        settings = get_academic_settings_for_tenant(tenant)
        serializer = AcademicSettingsDetailSerializer(
            settings, context={"request": request}
        )
        return Response(serializer.data)

    def patch(self, request):
        tenant = _active_tenant_for_request(request)
        if tenant is None:
            return Response(
                {
                    "detail": "No hay una institución activa para actualizar configuración académica."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        settings = get_academic_settings_for_tenant(tenant)
        serializer = AcademicSettingsDetailSerializer(
            settings,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ActiveSchoolYearStatusView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        tenant = _active_tenant_for_request(request)
        if tenant is None:
            return Response(
                {
                    "detail": "No hay una institución activa para consultar el año escolar."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        school_year = _active_school_year_for_request(request)
        payload = {
            "has_active_school_year": bool(school_year),
            "school_year": None,
        }
        if school_year is not None:
            payload["school_year"] = {
                "id": school_year.id,
                "label": school_year.label,
                "start_date": school_year.start_date,
                "end_date": school_year.end_date,
            }
        return Response(payload, status=status.HTTP_200_OK)


class GradingScaleViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = GradingScaleSerializer
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def get_queryset(self):
        require_active_tenant = self.action == "list"
        return _tenant_scope_or_none(
            GradingScale.objects.prefetch_related("ranges"),
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
        )


class MyBulletinsView(views.APIView):
    """List bulletins for the authenticated student (or tutor's students)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        role = getattr(user, "role", None)
        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )

        if _is_global_support_user(user):
            tenant_filter = {}
        elif active_tenant:
            tenant_filter = {"tenant": active_tenant}
        else:
            return Response({"bulletins": []})

        if role == "STUDENT":
            qs = Bulletin.objects.filter(student=user, **tenant_filter)
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = Bulletin.objects.filter(student_id__in=student_ids, **tenant_filter)
        elif role in ("ADMIN", "TEACHER") or _is_global_support_user(user):
            qs = Bulletin.objects.filter(**tenant_filter)
        else:
            qs = Bulletin.objects.none()

        qs = _filter_queryset_by_school_year_period(
            qs,
            active_school_year,
            period_year_lookup="academic_period__year",
        )
        qs = qs.distinct()

        qs = qs.select_related("student", "academic_period").prefetch_related(
            "entries__enrollment__subject"
        )

        # Optional year filter
        year = request.query_params.get("year")
        if year:
            qs = qs.filter(academic_period__year=year)

        serializer = BulletinListSerializer(qs, many=True)
        return Response({"bulletins": serializer.data})


class BulletinDetailView(views.APIView):
    """Retrieve a single bulletin with all entries."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        bulletin_queryset = Bulletin.objects.select_related(
            "student", "academic_period"
        ).prefetch_related("entries__enrollment__subject", "entries__enrollment__student")
        if _is_global_support_user(request.user):
            pass
        elif active_tenant:
            bulletin_queryset = bulletin_queryset.filter(tenant=active_tenant)
        else:
            bulletin_queryset = bulletin_queryset.none()

        bulletin_queryset = _filter_queryset_by_school_year_period(
            bulletin_queryset,
            active_school_year,
            period_year_lookup="academic_period__year",
        )

        bulletin = get_object_or_404(bulletin_queryset, pk=pk)

        user = request.user
        role = getattr(user, "role", None)

        # Permission check: only owner student, their tutor, or admin/teacher
        if role == "STUDENT" and bulletin.student_id != user.id:
            return Response(
                {"detail": "No tienes permiso para ver este bolet\u00edn."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if role == "TUTOR":
            student_ids = list(_get_tutor_student_ids(user))
            if bulletin.student_id not in student_ids:
                return Response(
                    {"detail": "No tienes permiso para ver este bolet\u00edn."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        serializer = BulletinSerializer(bulletin)
        return Response(serializer.data)
