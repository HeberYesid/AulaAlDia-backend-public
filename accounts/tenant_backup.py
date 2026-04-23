from __future__ import annotations

import json
from typing import Iterable

from django.contrib.auth import get_user_model
from django.core.serializers import serialize

from accounts.models import (
    GlobalSupportAccessAudit,
    Tenant,
    TenantAccessAudit,
    TenantCommercialAudit,
)
from courses.models import (
    Absence,
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
    CalendarEvent,
    Enrollment,
    Exercise,
    Notification as CourseNotification,
    Observation,
    StudentExerciseResult,
    Subject,
    SchoolYear,
)
from courses.models_curriculum import (
    Course,
    CourseSection,
    CourseSubject,
    Curriculum,
    CurriculumSubject,
    GradeLevel,
)
from messaging.models import Conversation, Message
from notifications.models import Notification

User = get_user_model()


def _serialize_queryset(queryset) -> list[dict]:
    raw = serialize("json", queryset.order_by("pk"))
    return json.loads(raw)


def _related_user_ids(tenant: Tenant) -> set[int]:
    user_ids = set(User.objects.filter(tenant=tenant).values_list("id", flat=True))

    if tenant.owner_id:
        user_ids.add(tenant.owner_id)

    user_ids.update(
        Subject.objects.filter(tenant=tenant).values_list("teacher_id", flat=True)
    )
    user_ids.update(
        CourseSubject.objects.filter(tenant=tenant).values_list("teacher_id", flat=True)
    )
    user_ids.update(
        Enrollment.objects.filter(tenant=tenant).values_list("student_id", flat=True)
    )
    user_ids.update(
        Observation.objects.filter(tenant=tenant).values_list("teacher_id", flat=True)
    )
    user_ids.update(
        Observation.objects.filter(tenant=tenant).values_list("student_id", flat=True)
    )
    user_ids.update(
        Bulletin.objects.filter(tenant=tenant).values_list("student_id", flat=True)
    )
    user_ids.update(
        CourseNotification.objects.filter(tenant=tenant).values_list(
            "user_id", flat=True
        )
    )
    user_ids.update(
        Absence.objects.filter(tenant=tenant).values_list("recorded_by_id", flat=True)
    )

    conversation_ids = Conversation.objects.filter(tenant=tenant).values_list(
        "id", flat=True
    )
    user_ids.update(
        Message.objects.filter(conversation_id__in=conversation_ids).values_list(
            "sender_id", flat=True
        )
    )
    user_ids.update(
        Conversation.objects.filter(id__in=conversation_ids)
        .values_list("participants__id", flat=True)
        .distinct()
    )

    user_ids.discard(None)
    return user_ids


def build_tenant_backup_fixture(tenant: Tenant) -> list[dict]:
    user_ids = _related_user_ids(tenant)

    subjects_qs = Subject.objects.filter(tenant=tenant)
    grade_levels_qs = GradeLevel.objects.filter(tenant=tenant)
    course_sections_qs = CourseSection.objects.filter(tenant=tenant)
    school_years_qs = SchoolYear.objects.filter(tenant=tenant)
    courses_qs = Course.objects.filter(tenant=tenant)
    curriculums_qs = Curriculum.objects.filter(tenant=tenant)
    curriculum_subjects_qs = CurriculumSubject.objects.filter(tenant=tenant)
    course_subjects_qs = CourseSubject.objects.filter(tenant=tenant)
    enrollments_qs = Enrollment.objects.filter(tenant=tenant)
    exercises_qs = Exercise.objects.filter(tenant=tenant)
    results_qs = StudentExerciseResult.objects.filter(tenant=tenant)
    bulletins_qs = Bulletin.objects.filter(tenant=tenant)

    fixture_entries: list[dict] = []

    ordered_querysets: Iterable = [
        User.objects.filter(id__in=user_ids),
        Tenant.objects.filter(id=tenant.id),
        school_years_qs,
        AcademicPeriod.objects.filter(tenant=tenant),
        grade_levels_qs,
        course_sections_qs,
        courses_qs,
        curriculums_qs,
        curriculum_subjects_qs,
        course_subjects_qs,
        subjects_qs,
        enrollments_qs,
        exercises_qs,
        results_qs,
        CalendarEvent.objects.filter(tenant=tenant),
        Observation.objects.filter(tenant=tenant),
        Absence.objects.filter(tenant=tenant),
        CourseNotification.objects.filter(tenant=tenant),
        bulletins_qs,
        BulletinEntry.objects.filter(tenant=tenant),
        Conversation.objects.filter(tenant=tenant),
        Message.objects.filter(conversation__tenant=tenant),
        Notification.objects.filter(recipient_id__in=user_ids),
        TenantAccessAudit.objects.filter(tenant=tenant),
        TenantCommercialAudit.objects.filter(tenant=tenant),
        GlobalSupportAccessAudit.objects.filter(user_id__in=user_ids),
    ]

    for queryset in ordered_querysets:
        if queryset.exists():
            fixture_entries.extend(_serialize_queryset(queryset))

    return fixture_entries
