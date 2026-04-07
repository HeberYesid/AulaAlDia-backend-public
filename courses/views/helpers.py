"""Shared helper functions for courses views."""

import os
from datetime import date
from urllib.parse import parse_qs, urlparse

from django.http import HttpResponseRedirect
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import serializers
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied, APIException

from accounts.tenant_context import resolve_active_tenant
from courses.models import AcademicPeriod, SchoolYear

User = get_user_model()


class _LegacySchoolYearWindow:
    """Fallback window used when a tenant has no configured school year yet."""

    start_date = date(1900, 1, 1)
    end_date = date(2999, 12, 31)


def _is_legacy_school_year_window(school_year):
    return isinstance(school_year, _LegacySchoolYearWindow)


class NoActiveSchoolYear(APIException):
    status_code = 409
    default_code = "no_active_school_year"
    default_detail = {
        "detail": "No hay un año escolar activo para esta institución.",
        "error_code": "NO_ACTIVE_SCHOOL_YEAR",
    }


class NoActiveAcademicPeriod(APIException):
    status_code = 409
    default_code = "no_active_academic_period"
    default_detail = {
        "detail": "No hay un periodo académico vigente para esta institución.",
        "error_code": "NO_ACTIVE_ACADEMIC_PERIOD",
    }


def _file_belongs_to_tenant(file_name: str, tenant_public_id: str) -> bool:
    prefix = f"tenants/{tenant_public_id}/"
    return file_name.startswith(prefix)


def _build_signed_download_redirect(field_file):
    """Return a redirect response only for externally signed URLs."""
    if not field_file or not getattr(field_file, "name", None):
        return None

    try:
        direct_url = field_file.storage.url(field_file.name)
    except Exception:
        return None

    if not direct_url:
        return None

    parsed = urlparse(direct_url)
    if not parsed.scheme or not parsed.netloc:
        return None

    query = parse_qs(parsed.query)
    query_keys = {key.lower() for key in query.keys()}
    has_short_lived_signature = (
        "x-amz-signature" in query_keys
        or "x-amz-expires" in query_keys
        or "signature" in query_keys
        or "expires" in query_keys
    )
    if not has_short_lived_signature:
        return None

    return HttpResponseRedirect(direct_url)


def _is_tutor(user):
    return getattr(user, "role", None) == "TUTOR"


def _get_tutor_student_ids(user):
    return User.objects.filter(role="STUDENT", tutor=user).values_list("id", flat=True)


def _is_global_support_user(user):
    return bool(
        user and getattr(user, "is_global_admin", False) and user.has_active_support_access()
    )


def _active_tenant_for_request(request):
    return resolve_active_tenant(request, request.user)


def _active_school_year_for_request(request, *, require_active_school_year=False):
    active_tenant = _active_tenant_for_request(request)

    if active_tenant is None:
        return None

    school_years_qs = SchoolYear.objects.filter(tenant=active_tenant)

    school_year = school_years_qs.filter(is_active=True).order_by("-start_date").first()

    if (
        school_year is None
        and require_active_school_year
        and school_years_qs.exists()
        and not _is_global_support_user(request.user)
    ):
        raise NoActiveSchoolYear()

    if school_year is None:
        return _LegacySchoolYearWindow()

    return school_year


def _active_academic_period_for_request(
    request,
    *,
    require_active_academic_period=False,
):
    active_tenant = _active_tenant_for_request(request)

    if active_tenant is None:
        return None

    active_school_year = _active_school_year_for_request(
        request,
        require_active_school_year=require_active_academic_period,
    )
    if active_school_year is None:
        return None

    periods_in_scope = AcademicPeriod.objects.filter(
        tenant=active_tenant,
        year__gte=active_school_year.start_date.year,
        year__lte=active_school_year.end_date.year,
    )

    today = timezone.localdate()
    period = (
        periods_in_scope.filter(is_closed=False)
        .filter(
            (Q(start_date__isnull=True) | Q(start_date__lte=today))
            & (Q(end_date__isnull=True) | Q(end_date__gte=today))
        )
        .order_by("year", "sequence", "period_number")
        .first()
    )

    if (
        period is None
        and require_active_academic_period
        and periods_in_scope.exists()
        and not _is_global_support_user(request.user)
    ):
        raise NoActiveAcademicPeriod()

    return period


def _filter_queryset_by_school_year_period(
    queryset, school_year, *, period_year_lookup="academic_period__year"
):
    if school_year is None or _is_legacy_school_year_window(school_year):
        return queryset

    start_year = school_year.start_date.year
    end_year = school_year.end_date.year
    return queryset.filter(
        **{
            f"{period_year_lookup}__gte": start_year,
            f"{period_year_lookup}__lte": end_year,
        }
    )


def _filter_queryset_by_school_year_date(queryset, school_year, *, date_lookup):
    if school_year is None or _is_legacy_school_year_window(school_year):
        return queryset

    return queryset.filter(
        **{
            f"{date_lookup}__gte": school_year.start_date,
            f"{date_lookup}__lte": school_year.end_date,
        }
    )


def _filter_queryset_by_school_year_datetime(queryset, school_year, *, datetime_lookup):
    if school_year is None or _is_legacy_school_year_window(school_year):
        return queryset

    return queryset.filter(
        **{
            f"{datetime_lookup}__date__gte": school_year.start_date,
            f"{datetime_lookup}__date__lte": school_year.end_date,
        }
    )


def _filter_queryset_by_academic_period(
    queryset,
    academic_period,
    *,
    period_lookup="academic_period",
):
    if academic_period is None:
        return queryset

    return queryset.filter(**{period_lookup: academic_period})


def _filter_queryset_by_academic_period_date(
    queryset,
    academic_period,
    *,
    date_lookup,
):
    if academic_period is None:
        return queryset

    filters = {}
    if academic_period.start_date:
        filters[f"{date_lookup}__gte"] = academic_period.start_date
    if academic_period.end_date:
        filters[f"{date_lookup}__lte"] = academic_period.end_date
    return queryset.filter(**filters)


def _filter_queryset_by_academic_period_datetime(
    queryset,
    academic_period,
    *,
    datetime_lookup,
):
    if academic_period is None:
        return queryset

    filters = {}
    if academic_period.start_date:
        filters[f"{datetime_lookup}__date__gte"] = academic_period.start_date
    if academic_period.end_date:
        filters[f"{datetime_lookup}__date__lte"] = academic_period.end_date
    return queryset.filter(**filters)


def _filter_queryset_by_school_year_overlap(
    queryset,
    school_year,
    *,
    start_datetime_lookup,
    end_datetime_lookup,
):
    if school_year is None or _is_legacy_school_year_window(school_year):
        return queryset

    return queryset.filter(
        Q(**{f"{start_datetime_lookup}__date__lte": school_year.end_date})
        & Q(**{f"{end_datetime_lookup}__date__gte": school_year.start_date})
    )


def _tenant_scope_or_none(
    queryset,
    tenant_lookup,
    request,
    *,
    include_unscoped=True,
    require_active_tenant=False,
    require_active_school_year=False,
    require_active_academic_period=False,
):
    active_tenant = _active_tenant_for_request(request)

    if active_tenant:
        if require_active_school_year:
            _active_school_year_for_request(request, require_active_school_year=True)
        if require_active_academic_period:
            _active_academic_period_for_request(
                request,
                require_active_academic_period=True,
            )
        tenant_filter = Q(**{tenant_lookup: active_tenant})
        if include_unscoped:
            tenant_filter = tenant_filter | Q(**{f"{tenant_lookup}__isnull": True})
        return queryset.filter(tenant_filter).distinct()
    if _is_global_support_user(request.user):
        return queryset

    if require_active_tenant:
        raise PermissionDenied("Access denied. You do not have access to this institution.")

    # No active tenant means no scoped data for regular users.
    return queryset.none()


def _ensure_grade_period_is_editable(period: AcademicPeriod | None):
    if period and period.is_grade_locked():
        raise serializers.ValidationError(
            {
                "detail": (
                    "Este periodo ya no permite edición de notas porque está cerrado "
                    "o superó la fecha límite configurada."
                )
            }
        )
