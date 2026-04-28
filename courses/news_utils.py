from __future__ import annotations

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework.exceptions import ValidationError


User = get_user_model()

TARGET_SCOPE_ALL = "ALL"
TARGET_SCOPE_ROLES = "ROLES"
TARGET_SCOPE_COURSES = "COURSES"
TARGET_SCOPE_VALUES = {
    TARGET_SCOPE_ALL,
    TARGET_SCOPE_ROLES,
    TARGET_SCOPE_COURSES,
}

ALLOWED_TARGET_ROLES = {
    User.Roles.ADMIN,
    User.Roles.TEACHER,
    User.Roles.TUTOR,
    User.Roles.STUDENT,
}


def normalize_target_scope_value(scope) -> str:
    scope_value = str(scope or TARGET_SCOPE_ALL).upper().strip()
    if scope_value not in TARGET_SCOPE_VALUES:
        raise ValidationError({"target_scope": "Alcance no soportado."})
    return scope_value


def normalize_target_roles(value) -> list[str]:
    if value is None:
        return []

    if not isinstance(value, list):
        raise ValidationError({"target_roles": "Debe ser una lista de roles."})

    normalized: list[str] = []
    for role in value:
        role_value = str(role).upper().strip()
        if role_value not in ALLOWED_TARGET_ROLES:
            raise ValidationError({"target_roles": f"Rol no soportado: {role}"})
        if role_value not in normalized:
            normalized.append(role_value)
    return normalized


def validate_target_scope_payload(
    *,
    scope,
    target_roles=None,
    target_courses=None,
    existing_target_roles=None,
    existing_target_courses=None,
    active_tenant=None,
):
    normalized_scope = normalize_target_scope_value(scope)
    provided_roles = None if target_roles is None else normalize_target_roles(target_roles)
    provided_courses = None if target_courses is None else list(target_courses)
    persisted_roles = list(existing_target_roles or [])
    persisted_courses = list(existing_target_courses or [])

    if normalized_scope == TARGET_SCOPE_ALL:
        validated_roles = []
        validated_courses = []
    elif normalized_scope == TARGET_SCOPE_ROLES:
        validated_roles = provided_roles if provided_roles is not None else persisted_roles
        if not validated_roles:
            raise ValidationError(
                {"target_roles": "Debes seleccionar al menos un rol destinatario."}
            )
        if provided_courses:
            raise ValidationError(
                {
                    "target_courses": (
                        "No puedes seleccionar cursos cuando el alcance es por roles."
                    )
                }
            )
        validated_courses = []
    elif normalized_scope == TARGET_SCOPE_COURSES:
        validated_courses = provided_courses if provided_courses is not None else persisted_courses
        if not validated_courses:
            raise ValidationError(
                {"target_courses": "Debes seleccionar al menos un curso destinatario."}
            )
        if provided_roles:
            raise ValidationError(
                {
                    "target_roles": (
                        "No puedes seleccionar roles cuando el alcance es por cursos."
                    )
                }
            )
        validated_roles = []

    if active_tenant is not None and validated_courses:
        invalid_course = next(
            (
                course
                for course in validated_courses
                if getattr(course, "tenant_id", None) != active_tenant.id
            ),
            None,
        )
        if invalid_course is not None:
            raise ValidationError(
                {
                    "target_courses": (
                        "Todos los cursos seleccionados deben pertenecer a la institución activa."
                    )
                }
            )

    return normalized_scope, validated_roles, validated_courses


def filter_queryset_by_target_scope(queryset, user, active_tenant):
    role = getattr(user, "role", None)
    if role == User.Roles.ADMIN:
        return queryset

    if active_tenant is None:
        return queryset.none()

    Subject = apps.get_model("courses", "Subject")
    CourseSubject = apps.get_model("courses", "CourseSubject")
    Enrollment = apps.get_model("courses", "Enrollment")

    role_target_ids = []
    for item_id, target_roles in queryset.filter(
        target_scope=TARGET_SCOPE_ROLES,
    ).values_list("id", "target_roles"):
        normalized_roles = {
            str(item).upper().strip()
            for item in (target_roles or [])
        }
        if role in normalized_roles:
            role_target_ids.append(item_id)

    if role == User.Roles.TEACHER:
        subject_course_ids = Subject.objects.filter(
            tenant=active_tenant,
            teacher=user,
        ).values_list("course_id", flat=True)
        course_subject_course_ids = CourseSubject.objects.filter(
            tenant=active_tenant,
            teacher=user,
        ).values_list("course_id", flat=True)
        course_ids = set(subject_course_ids) | set(course_subject_course_ids)
    elif role == User.Roles.STUDENT:
        enrollments = Enrollment.objects.filter(tenant=active_tenant, student=user)
        course_ids = set()
        for subject_course_id, course_subject_course_id in enrollments.values_list(
            "subject__course_id",
            "course_subject__course_id",
        ):
            if subject_course_id:
                course_ids.add(subject_course_id)
            if course_subject_course_id:
                course_ids.add(course_subject_course_id)
    elif role == User.Roles.TUTOR:
        enrollments = Enrollment.objects.filter(tenant=active_tenant, student__tutor=user)
        course_ids = set()
        for subject_course_id, course_subject_course_id in enrollments.values_list(
            "subject__course_id",
            "course_subject__course_id",
        ):
            if subject_course_id:
                course_ids.add(subject_course_id)
            if course_subject_course_id:
                course_ids.add(course_subject_course_id)
    else:
        course_ids = set()

    target_filter = Q(target_scope=TARGET_SCOPE_ALL)
    if role_target_ids:
        target_filter = target_filter | Q(id__in=role_target_ids)
    if course_ids:
        target_filter = target_filter | Q(
            target_scope=TARGET_SCOPE_COURSES,
            target_courses__id__in=list(course_ids),
        )

    return queryset.filter(target_filter).distinct()