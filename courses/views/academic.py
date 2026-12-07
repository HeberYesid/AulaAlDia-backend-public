"""Academic period and bulletin views."""

import os
from collections import defaultdict

from django.utils import timezone
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse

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
    Absence,
    Bulletin,
    Observation,
    BulletinEntry,
    get_academic_settings_for_tenant,
)
from notifications.models import Notification as NotifModel
from courses.serializers import (
    SchoolYearSerializer,
    AcademicPeriodSerializer,
    AcademicSettingsDetailSerializer,
    BulletinListSerializer,
    BulletinSerializer,
    AdminBulletinListSerializer,
    TutorBulletinListSerializer,
)
from courses.permissions import IsAdmin
from courses.services_bulletins_official import (
    BulletinStateError,
    approve_bulletin,
    build_financial_hold_lookup,
    can_download_official_pdf,
    ensure_official_pdf,
    issue_bulletin,
)

from .helpers import (
    _get_tutor_student_ids,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_period,
    _tenant_scope_or_none,
    _build_signed_download_redirect,
    _file_belongs_to_tenant,
)


class AcademicPeriodViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    """CRUD for academic periods. Only admins can create/update/delete/close."""

    serializer_class = AcademicPeriodSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = AcademicPeriod.objects.all()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy", "close", "reopen"]:
            return [permissions.IsAuthenticated(), IsAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        role = getattr(self.request.user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        qs = _tenant_scope_or_none(
            AcademicPeriod.objects.all(),
            "tenant",
            self.request,
            include_unscoped=False,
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

        # Gather all enrollments that have exercises in this period
        results_qs = StudentExerciseResult.objects.filter(exercise__academic_period=period)
        if active_tenant:
            results_qs = results_qs.filter(tenant=active_tenant)
        elif not _is_global_support_user(request.user):
            results_qs = results_qs.none()

        enrollment_ids = list(results_qs.values_list("enrollment_id", flat=True).distinct())
        enrollments = list(
            Enrollment.objects.filter(id__in=enrollment_ids)
            .select_related("student", "subject", "course_subject")
            .order_by("student_id", "id")
        )

        bulletins_created = 0
        student_ids_with_bulletin = {enrollment.student_id for enrollment in enrollments}

        with transaction.atomic():
            period.is_closed = True
            period.closed_at = timezone.now()
            period.save(update_fields=["is_closed", "closed_at"])

            if enrollments:
                tenant_by_student = {}
                for enrollment in enrollments:
                    tenant_by_student.setdefault(enrollment.student_id, enrollment.tenant)

                bulletin_by_student = {
                    bulletin.student_id: bulletin
                    for bulletin in Bulletin.objects.filter(
                        academic_period=period,
                        student_id__in=student_ids_with_bulletin,
                    )
                }
                missing_student_ids = student_ids_with_bulletin - set(bulletin_by_student.keys())

                if missing_student_ids:
                    missing_bulletins = [
                        Bulletin(
                            student_id=student_id,
                            academic_period=period,
                            tenant=tenant_by_student[student_id],
                        )
                        for student_id in missing_student_ids
                    ]
                    Bulletin.objects.bulk_create(missing_bulletins, ignore_conflicts=True)
                    bulletins_created = len(missing_bulletins)

                    bulletin_by_student.update(
                        {
                            bulletin.student_id: bulletin
                            for bulletin in Bulletin.objects.filter(
                                academic_period=period,
                                student_id__in=missing_student_ids,
                            )
                        }
                    )

                result_rows = StudentExerciseResult.objects.filter(
                    exercise__academic_period=period,
                    enrollment_id__in=enrollment_ids,
                ).values("enrollment_id").annotate(
                    graded_count=Count("id", filter=Q(score__isnull=False)),
                    submitted_count=Count(
                        "id",
                        filter=Q(status=StudentExerciseResult.Status.SUBMITTED),
                    ),
                    score_sum=Sum("score", filter=Q(score__isnull=False)),
                )
                result_stats_by_enrollment = {
                    row["enrollment_id"]: row for row in result_rows
                }

                absence_rows_qs = Absence.objects.filter(enrollment_id__in=enrollment_ids)
                if period.start_date:
                    absence_rows_qs = absence_rows_qs.filter(date__gte=period.start_date)
                if period.end_date:
                    absence_rows_qs = absence_rows_qs.filter(date__lte=period.end_date)
                elif period.closed_at:
                    absence_rows_qs = absence_rows_qs.filter(date__lte=period.closed_at.date())

                absence_rows = absence_rows_qs.values("enrollment_id").annotate(
                    total_absences=Count("id"),
                    justified_absences=Count("id", filter=Q(justified=True)),
                )
                absence_by_enrollment = {
                    row["enrollment_id"]: row for row in absence_rows
                }

                subject_ids = {enrollment.subject_id for enrollment in enrollments if enrollment.subject_id}
                course_subject_ids = {
                    enrollment.course_subject_id
                    for enrollment in enrollments
                    if enrollment.course_subject_id
                }
                observations_by_scope = defaultdict(list)

                if subject_ids or course_subject_ids:
                    observations_qs = Observation.objects.filter(
                        student_id__in=student_ids_with_bulletin
                    )
                    if subject_ids and course_subject_ids:
                        observations_qs = observations_qs.filter(
                            Q(subject_id__in=subject_ids)
                            | Q(course_subject_id__in=course_subject_ids)
                        )
                    elif subject_ids:
                        observations_qs = observations_qs.filter(subject_id__in=subject_ids)
                    else:
                        observations_qs = observations_qs.filter(
                            course_subject_id__in=course_subject_ids
                        )

                    if period.start_date:
                        observations_qs = observations_qs.filter(occurred_on__gte=period.start_date)
                    else:
                        observations_qs = observations_qs.filter(
                            occurred_on__gte=timezone.localdate(period.created_at)
                        )

                    if period.end_date:
                        observations_qs = observations_qs.filter(occurred_on__lte=period.end_date)
                    elif period.closed_at:
                        observations_qs = observations_qs.filter(
                            occurred_on__lte=period.closed_at.date()
                        )

                    category_labels = dict(Observation.Category.choices)
                    for observation in observations_qs.order_by("created_at"):
                        if observation.subject_id:
                            scope_key = (observation.student_id, observation.subject_id, None)
                        elif observation.course_subject_id:
                            scope_key = (
                                observation.student_id,
                                None,
                                observation.course_subject_id,
                            )
                        else:
                            continue

                        category_label = category_labels.get(
                            observation.category,
                            observation.category,
                        )
                        observations_by_scope[scope_key].append(
                            f"[{category_label}] {observation.title}: {observation.description}"
                        )

                existing_entry_pairs = set(
                    BulletinEntry.objects.filter(
                        bulletin__academic_period=period,
                        enrollment_id__in=enrollment_ids,
                    ).values_list("bulletin_id", "enrollment_id")
                )

                entries_to_create = []
                for enrollment in enrollments:
                    bulletin = bulletin_by_student.get(enrollment.student_id)
                    if bulletin is None:
                        continue

                    entry_pair = (bulletin.id, enrollment.id)
                    if entry_pair in existing_entry_pairs:
                        continue

                    result_stats = result_stats_by_enrollment.get(enrollment.id, {})
                    graded_count = int(result_stats.get("graded_count") or 0)
                    submitted_count = int(result_stats.get("submitted_count") or 0)
                    score_sum = result_stats.get("score_sum")
                    average_score = (
                        round(float(score_sum) / graded_count, 2)
                        if graded_count > 0 and score_sum is not None
                        else 0.0
                    )

                    absence_stats = absence_by_enrollment.get(enrollment.id, {})
                    total_absences = int(absence_stats.get("total_absences") or 0)
                    justified_absences = int(absence_stats.get("justified_absences") or 0)
                    unjustified_absences = max(total_absences - justified_absences, 0)

                    if enrollment.subject_id:
                        observation_key = (enrollment.student_id, enrollment.subject_id, None)
                    elif enrollment.course_subject_id:
                        observation_key = (
                            enrollment.student_id,
                            None,
                            enrollment.course_subject_id,
                        )
                    else:
                        observation_key = (enrollment.student_id, None, None)
                    observations_summary = "\n".join(
                        observations_by_scope.get(observation_key, [])
                    )

                    entries_to_create.append(
                        BulletinEntry(
                            bulletin=bulletin,
                            enrollment=enrollment,
                            tenant=enrollment.tenant,
                            grade=(
                                float(enrollment.manual_final_grade)
                                if enrollment.manual_final_grade is not None
                                else 0.0
                            ),
                            average_score=average_score,
                            graded_count=graded_count,
                            submitted_count=submitted_count,
                            total_exercises=graded_count,
                            observations_summary=observations_summary,
                            absence_count=total_absences,
                            unjustified_absence_count=unjustified_absences,
                        )
                    )

                if entries_to_create:
                    BulletinEntry.objects.bulk_create(entries_to_create, batch_size=500)

            notifs = [
                NotifModel(
                    recipient_id=sid,
                    type=NotifModel.Type.REPORT_READY,
                    title=f"\U0001f4cb Bolet\u00edn {period} disponible",
                    message=f"Tu bolet\u00edn para {period} ya est\u00e1 disponible. Revisa tus notas.",
                    link_url="/my-bulletins",
                )
                for sid in student_ids_with_bulletin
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

    @decorators.action(detail=True, methods=["post"], url_path="reopen")
    def reopen(self, request, pk=None):
        """Reopen a previously closed academic period."""
        period = self.get_object()

        if not period.is_closed:
            return Response(
                {"detail": "Este periodo ya está activo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        active_school_year = (
            SchoolYear.objects.filter(tenant=period.tenant, is_active=True)
            .order_by("-start_date")
            .first()
        )
        if active_school_year is None:
            return Response(
                {
                    "detail": (
                        "Para activar un periodo académico, primero debes activar un año escolar."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        school_year_start = min(
            active_school_year.start_date.year,
            active_school_year.end_date.year,
        )
        school_year_end = max(
            active_school_year.start_date.year,
            active_school_year.end_date.year,
        )
        if period.year < school_year_start or period.year > school_year_end:
            return Response(
                {
                    "detail": (
                        "Solo puedes activar periodos del año escolar activo "
                        f"({active_school_year.label})."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        has_other_open_period = (
            AcademicPeriod.objects.filter(
                tenant=period.tenant,
                is_closed=False,
            )
            .exclude(pk=period.pk)
            .exists()
        )
        if has_other_open_period:
            return Response(
                {
                    "detail": (
                        "Solo puede haber un periodo abierto por institución. "
                        "Cierra el periodo activo antes de reabrir este."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        period.is_closed = False
        period.closed_at = None
        period.save(update_fields=["is_closed", "closed_at"])
        return Response(
            {"detail": "Periodo activado correctamente."},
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

    def _close_open_periods_if_no_active_school_year(self, tenant):
        has_active_school_year = SchoolYear.objects.filter(
            tenant=tenant,
            is_active=True,
        ).exists()
        if has_active_school_year:
            return 0

        return AcademicPeriod.objects.filter(
            tenant=tenant,
            is_closed=False,
        ).update(
            is_closed=True,
            closed_at=timezone.now(),
        )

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
            if school_year.is_active and active_after <= 0:
                warnings.append(
                    "Los periodos académicos abiertos se cerrarán automáticamente al desactivar este año escolar."
                )
            else:
                warnings.append(
                    "Hay periodos académicos abiertos dentro de este rango de años."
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
        was_active = serializer.instance.is_active

        with transaction.atomic():
            if serializer.validated_data.get("is_active"):
                SchoolYear.objects.filter(
                    tenant=serializer.instance.tenant,
                    is_active=True,
                ).exclude(pk=serializer.instance.pk).update(
                    is_active=False,
                    updated_at=timezone.now(),
                )

            school_year = serializer.save()

            if was_active and not school_year.is_active:
                self._close_open_periods_if_no_active_school_year(school_year.tenant)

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

        with transaction.atomic():
            if school_year.is_active:
                school_year.is_active = False
                school_year.save(update_fields=["is_active", "updated_at"])

            self._close_open_periods_if_no_active_school_year(school_year.tenant)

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
                {"detail": "No hay una institución activa para cargar configuración académica."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        settings = get_academic_settings_for_tenant(tenant)
        serializer = AcademicSettingsDetailSerializer(settings, context={"request": request})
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
                {"detail": "No hay una institución activa para consultar el año escolar."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        school_year = _active_school_year_for_request(request)
        has_active_school_year = bool(school_year and getattr(school_year, "id", None))
        payload = {
            "has_active_school_year": has_active_school_year,
            "school_year": None,
        }
        if has_active_school_year:
            payload["school_year"] = {
                "id": school_year.id,
                "label": school_year.label,
                "start_date": school_year.start_date,
                "end_date": school_year.end_date,
            }
        return Response(payload, status=status.HTTP_200_OK)


class AdminBulletinsView(views.APIView):
    """List institution bulletins for admin users in active school year."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if getattr(user, "role", None) != "ADMIN" and not _is_global_support_user(user):
            return Response(
                {"detail": "No tienes permiso para consultar boletines institucionales."},
                status=status.HTTP_403_FORBIDDEN,
            )

        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )

        bulletin_qs = Bulletin.objects.select_related(
            "student", "academic_period"
        ).prefetch_related("entries")

        if _is_global_support_user(user):
            pass
        elif active_tenant:
            bulletin_qs = bulletin_qs.filter(tenant=active_tenant)
        else:
            return Response({"bulletins": []})

        bulletin_qs = _filter_queryset_by_school_year_period(
            bulletin_qs,
            active_school_year,
            period_year_lookup="academic_period__year",
        )

        year = request.query_params.get("year")
        if year:
            bulletin_qs = bulletin_qs.filter(academic_period__year=year)

        sequence = request.query_params.get("sequence")
        if sequence:
            bulletin_qs = bulletin_qs.filter(academic_period__sequence=sequence)

        search = (request.query_params.get("search") or "").strip()
        if search:
            for term in [value for value in search.split() if value]:
                bulletin_qs = bulletin_qs.filter(
                    Q(student__first_name__icontains=term)
                    | Q(student__last_name__icontains=term)
                    | Q(student__email__icontains=term)
                )

        bulletin_qs = bulletin_qs.order_by(
            "-academic_period__year",
            "-academic_period__sequence",
            "student__first_name",
            "student__last_name",
            "student__email",
        ).distinct()

        financial_hold_pairs = build_financial_hold_lookup(bulletins=bulletin_qs)
        serializer = AdminBulletinListSerializer(
            bulletin_qs,
            many=True,
            context={
                "request": request,
                "financial_hold_pairs": financial_hold_pairs,
            },
        )
        return Response({"bulletins": serializer.data})


class AdminBulletinDetailView(views.APIView):
    """Retrieve an institutional bulletin detail for admin users."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        user = request.user
        if getattr(user, "role", None) != "ADMIN" and not _is_global_support_user(user):
            return Response(
                {"detail": "No tienes permiso para consultar boletines institucionales."},
                status=status.HTTP_403_FORBIDDEN,
            )

        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        bulletin_queryset = Bulletin.objects.select_related(
            "student", "academic_period"
        ).prefetch_related("entries__enrollment__subject", "entries__enrollment__student")

        if _is_global_support_user(user):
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
        serializer = BulletinSerializer(bulletin, context={"request": request})
        return Response(serializer.data)

    def _admin_scoped_bulletin(self, request, pk):
        user = request.user
        if getattr(user, "role", None) != "ADMIN" and not _is_global_support_user(user):
            return None

        active_tenant = _active_tenant_for_request(request)
        bulletin_queryset = Bulletin.objects.select_related("student", "academic_period")
        if _is_global_support_user(user):
            pass
        elif active_tenant:
            bulletin_queryset = bulletin_queryset.filter(tenant=active_tenant)
        else:
            bulletin_queryset = bulletin_queryset.none()

        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        bulletin_queryset = _filter_queryset_by_school_year_period(
            bulletin_queryset,
            active_school_year,
            period_year_lookup="academic_period__year",
        )
        return get_object_or_404(bulletin_queryset, pk=pk)

    def post(self, request, pk):
        return Response(status=status.HTTP_405_METHOD_NOT_ALLOWED)


class AdminBulletinApproveView(views.APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        detail_view = AdminBulletinDetailView()
        bulletin = detail_view._admin_scoped_bulletin(request, pk)
        official_comment = request.data.get("official_comment", "")

        try:
            updated = approve_bulletin(
                bulletin,
                actor=request.user,
                official_comment=official_comment,
            )
        except BulletinStateError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = BulletinSerializer(updated, context={"request": request})
        return Response(serializer.data)


class AdminBulletinIssueView(views.APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        detail_view = AdminBulletinDetailView()
        bulletin = detail_view._admin_scoped_bulletin(request, pk)

        try:
            updated = issue_bulletin(bulletin, actor=request.user)
        except BulletinStateError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        serializer = BulletinSerializer(updated, context={"request": request})
        return Response(serializer.data)


class AdminBulletinOfficialPDFView(views.APIView):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]

    def get(self, request, pk):
        detail_view = AdminBulletinDetailView()
        bulletin = detail_view._admin_scoped_bulletin(request, pk)

        allowed, message = can_download_official_pdf(
            user=request.user,
            bulletin=bulletin,
            allow_admin_override=True,
        )
        if not allowed:
            return Response({"detail": message}, status=status.HTTP_403_FORBIDDEN)

        bulletin = ensure_official_pdf(bulletin)
        file_name = bulletin.official_pdf.name

        active_tenant = _active_tenant_for_request(request)
        if (
            active_tenant
            and file_name.startswith("tenants/")
            and not _file_belongs_to_tenant(
                file_name,
                str(active_tenant.public_id),
            )
        ):
            return Response(
                {"detail": "Archivo no disponible para tu institución activa."},
                status=status.HTTP_404_NOT_FOUND,
            )

        signed_redirect = _build_signed_download_redirect(bulletin.official_pdf)
        if signed_redirect:
            return signed_redirect

        try:
            file_handle = bulletin.official_pdf.open("rb")
        except Exception:
            return Response(
                {"detail": "No se pudo abrir el PDF oficial."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(
            file_handle,
            as_attachment=True,
            filename=os.path.basename(file_name),
            content_type="application/pdf",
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

        financial_hold_pairs = build_financial_hold_lookup(bulletins=qs)
        serializer_class = (
            TutorBulletinListSerializer if role == "TUTOR" else BulletinListSerializer
        )
        serializer = serializer_class(
            qs,
            many=True,
            context={
                "request": request,
                "financial_hold_pairs": financial_hold_pairs,
            },
        )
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

        serializer = BulletinSerializer(bulletin, context={"request": request})
        return Response(serializer.data)


class MyBulletinOfficialPDFView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        bulletin_queryset = Bulletin.objects.select_related("student", "academic_period")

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

        role = getattr(request.user, "role", None)
        if role == "STUDENT" and bulletin.student_id != request.user.id:
            return Response(
                {"detail": "No tienes permiso para ver este boletín."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if role == "TUTOR":
            student_ids = list(_get_tutor_student_ids(request.user))
            if bulletin.student_id not in student_ids:
                return Response(
                    {"detail": "No tienes permiso para ver este boletín."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        if role in {"TEACHER", "ADMIN"}:
            return Response(
                {"detail": "No tienes permiso para descargar este boletín oficial."},
                status=status.HTTP_403_FORBIDDEN,
            )

        allowed, message = can_download_official_pdf(
            user=request.user,
            bulletin=bulletin,
            allow_admin_override=False,
        )
        if not allowed:
            return Response({"detail": message}, status=status.HTTP_403_FORBIDDEN)

        bulletin = ensure_official_pdf(bulletin)
        file_name = bulletin.official_pdf.name
        signed_redirect = _build_signed_download_redirect(bulletin.official_pdf)
        if signed_redirect:
            return signed_redirect

        try:
            file_handle = bulletin.official_pdf.open("rb")
        except Exception:
            return Response(
                {"detail": "No se pudo abrir el PDF oficial."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(
            file_handle,
            as_attachment=True,
            filename=os.path.basename(file_name),
            content_type="application/pdf",
        )
