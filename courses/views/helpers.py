"""Shared helper functions for courses views."""

import os
from urllib.parse import parse_qs, urlparse

from django.http import HttpResponseRedirect
from django.contrib.auth import get_user_model
from rest_framework import serializers
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied, APIException

from accounts.tenant_context import resolve_active_tenant
from courses.models import AcademicPeriod, SchoolYear

User = get_user_model()


class NoActiveSchoolYear(APIException):
    status_code = 409
    default_code = "no_active_school_year"
    default_detail = {
        "detail": "No hay un año escolar activo para esta institución.",
        "error_code": "NO_ACTIVE_SCHOOL_YEAR",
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
        user
        and getattr(user, "is_global_admin", False)
        and user.has_active_support_access()
    )


def _active_tenant_for_request(request):
    return resolve_active_tenant(request, request.user)


def _active_school_year_for_request(request, *, require_active_school_year=False):
    active_tenant = _active_tenant_for_request(request)

    if active_tenant is None:
        if require_active_school_year and not _is_global_support_user(request.user):
            raise PermissionDenied(
                "Access denied. You do not have access to this institution."
            )
        return None

    school_year = (
        SchoolYear.objects.filter(tenant=active_tenant, is_active=True)
        .order_by("-start_date")
        .first()
    )

    if (
        school_year is None
        and require_active_school_year
        and not _is_global_support_user(request.user)
    ):
        raise NoActiveSchoolYear()

    return school_year


def _filter_queryset_by_school_year_period(
    queryset, school_year, *, period_year_lookup="academic_period__year"
):
    if school_year is None:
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
    if school_year is None:
        return queryset

    return queryset.filter(
        **{
            f"{date_lookup}__gte": school_year.start_date,
            f"{date_lookup}__lte": school_year.end_date,
        }
    )


def _filter_queryset_by_school_year_datetime(queryset, school_year, *, datetime_lookup):
    if school_year is None:
        return queryset

    return queryset.filter(
        **{
            f"{datetime_lookup}__date__gte": school_year.start_date,
            f"{datetime_lookup}__date__lte": school_year.end_date,
        }
    )


def _filter_queryset_by_school_year_overlap(
    queryset,
    school_year,
    *,
    start_datetime_lookup,
    end_datetime_lookup,
):
    if school_year is None:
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
    require_active_tenant=False,
    require_active_school_year=False,
):
    active_tenant = _active_tenant_for_request(request)

    if active_tenant:
        if require_active_school_year:
            _active_school_year_for_request(request, require_active_school_year=True)
        return queryset.filter(
            Q(**{tenant_lookup: active_tenant})
            | Q(**{f"{tenant_lookup}__isnull": True})
        ).distinct()
    if _is_global_support_user(request.user):
        return queryset

    if require_active_tenant:
        raise PermissionDenied(
            "Access denied. You do not have access to this institution."
        )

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
