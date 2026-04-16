from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from rest_framework.exceptions import APIException, ValidationError

from courses.models import AcademicPeriod, Enrollment, ScheduleSlot, Subject

User = get_user_model()


class ScheduleOverlapTeacher(APIException):
    status_code = 409
    default_code = "schedule_overlap_teacher"
    default_detail = {
        "detail": "El docente ya tiene una franja horaria superpuesta en ese horario.",
        "error_code": "SCHEDULE_OVERLAP_TEACHER",
    }


class ScheduleOverlapStudent(APIException):
    status_code = 409
    default_code = "schedule_overlap_student"
    default_detail = {
        "detail": "Hay estudiantes con horario superpuesto en ese bloque.",
        "error_code": "SCHEDULE_OVERLAP_STUDENT",
    }


class AcademicPeriodRequired(APIException):
    status_code = 400
    default_code = "academic_period_required"
    default_detail = {
        "detail": "Debes seleccionar un período académico para guardar el horario.",
        "error_code": "ACADEMIC_PERIOD_REQUIRED",
    }


class InvalidTimeRange(APIException):
    status_code = 400
    default_code = "invalid_time_range"
    default_detail = {
        "detail": "La hora de inicio debe ser menor que la hora de fin.",
        "error_code": "INVALID_TIME_RANGE",
    }


def ensure_academic_period_required(academic_period: AcademicPeriod | None):
    if academic_period is None:
        raise AcademicPeriodRequired()


def ensure_valid_time_range(start_time, end_time):
    if start_time is None or end_time is None or start_time >= end_time:
        raise InvalidTimeRange()


def validate_schedule_conflicts(
    *,
    tenant,
    subject: Subject,
    academic_period: AcademicPeriod,
    day_of_week: int,
    start_time,
    end_time,
    exclude_schedule_slot_id: int | None = None,
):
    ensure_academic_period_required(academic_period)
    ensure_valid_time_range(start_time, end_time)

    base_qs = ScheduleSlot.objects.filter(
        tenant=tenant,
        academic_period=academic_period,
        day_of_week=day_of_week,
        start_time__lt=end_time,
        end_time__gt=start_time,
    )
    if exclude_schedule_slot_id:
        base_qs = base_qs.exclude(id=exclude_schedule_slot_id)

    teacher_conflict = build_teacher_overlap_queryset(
        base_qs=base_qs,
        teacher_id=subject.teacher_id,
    ).exists()
    if teacher_conflict:
        raise ScheduleOverlapTeacher()

    student_ids = Enrollment.objects.filter(
        tenant=tenant,
        subject=subject,
    ).values_list("student_id", flat=True)

    student_conflict = build_student_overlap_queryset(
        base_qs=base_qs,
        student_ids=student_ids,
    ).exists()
    if student_conflict:
        raise ScheduleOverlapStudent()


def build_teacher_overlap_queryset(*, base_qs, teacher_id: int):
    return base_qs.filter(subject__teacher_id=teacher_id)


def build_student_overlap_queryset(*, base_qs, student_ids):
    return base_qs.filter(subject__enrollments__student_id__in=student_ids)


def resolve_tutor_student(*, user, tenant, requested_student_id: int | None):
    linked_students_qs = User.objects.filter(
        role=User.Roles.STUDENT,
        tutor=user,
        tenant=tenant,
    ).order_by("first_name", "last_name", "id")

    linked_students = list(linked_students_qs)
    if not linked_students:
        return None, []

    if requested_student_id is None:
        return linked_students[0], linked_students

    student = next((item for item in linked_students if item.id == requested_student_id), None)
    if student is None:
        raise ValidationError(
            {
                "detail": "No puedes consultar horarios de un estudiante no vinculado.",
                "error_code": "FORBIDDEN_STUDENT_SCOPE",
            }
        )

    return student, linked_students


def list_student_weekly_slots(*, tenant, student, academic_period: AcademicPeriod | None):
    if student is None or academic_period is None:
        return ScheduleSlot.objects.none()

    return (
        ScheduleSlot.objects.select_related(
            "subject",
            "subject__teacher",
            "academic_period",
            "tenant",
        )
        .filter(
            tenant=tenant,
            academic_period=academic_period,
            subject__enrollments__student=student,
        )
        .prefetch_related("subject__enrollments")
        .order_by("day_of_week", "start_time", "id")
        .distinct()
    )


def list_teacher_daily_slots(
    *, tenant, teacher, target_date: date, academic_period: AcademicPeriod | None
):
    if academic_period is None:
        return ScheduleSlot.objects.none()

    return (
        ScheduleSlot.objects.select_related(
            "subject",
            "subject__teacher",
            "academic_period",
            "tenant",
        )
        .filter(
            tenant=tenant,
            academic_period=academic_period,
            subject__teacher=teacher,
            day_of_week=target_date.weekday(),
        )
        .order_by("start_time", "id")
    )


def resolve_academic_period_for_query(*, tenant, requested_period_id: int | None, active_period):
    if requested_period_id is not None:
        return AcademicPeriod.objects.filter(tenant=tenant, id=requested_period_id).first()
    return active_period


def build_empty_state_payload(*, role: str):
    if role == User.Roles.TEACHER:
        return {
            "title": "No hay horario cargado",
            "message": "Aún no hay franjas horarias configuradas para tu vista diaria.",
        }

    return {
        "title": "No hay horario cargado",
        "message": "Aún no hay franjas horarias configuradas para esta vista semanal.",
    }
