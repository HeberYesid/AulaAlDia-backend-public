from __future__ import annotations
import csv
import io
from typing import Dict, Any, Union
from django.contrib.auth import get_user_model
from rest_framework.exceptions import ValidationError
from .models import (
    Enrollment,
    Exercise,
    StudentExerciseResult,
    get_grade_bounds_for_tenant,
    Subject,
    CourseSubject,
    SchoolYear,
    AcademicPeriod,
)

User = get_user_model()


def _get_active_school_year_for_subject_or_course_subject(
    subject_or_course_subject: Union[Subject, CourseSubject],
):
    tenant = (
        subject_or_course_subject.course.tenant
        if isinstance(subject_or_course_subject, CourseSubject)
        else subject_or_course_subject.tenant
    )

    if tenant is None:
        raise ValidationError(
            {
                "detail": "No se pudo resolver una institución activa para esta operación.",
            }
        )

    school_years_qs = SchoolYear.objects.filter(tenant=tenant)
    school_year = school_years_qs.filter(is_active=True).order_by("-start_date").first()

    if school_year is None and school_years_qs.exists():
        raise ValidationError(
            {
                "detail": "No hay un año escolar activo para esta institución.",
                "error_code": "NO_ACTIVE_SCHOOL_YEAR",
            }
        )

    return tenant, school_year


def process_enrollments_csv(
    subject_or_course_subject: Union[Subject, CourseSubject], file_obj
) -> Dict[str, Any]:
    """
    Process CSV file to enroll students in a subject or course_subject.
    CSV format: email, [first_name], [last_name]
    """
    _get_active_school_year_for_subject_or_course_subject(
        subject_or_course_subject
    )

    decoded = file_obj.read().decode("utf-8", errors="ignore")
    reader = csv.DictReader(io.StringIO(decoded))

    required_cols = {"email"}
    fieldnames = [c.strip().lower() for c in (reader.fieldnames or [])]
    if not required_cols.issubset(set(fieldnames)):
        raise ValidationError(
            {
                "detail": "CSV inválido. Debe tener columnas: email, (opcional) first_name, last_name."
            }
        )

    created, existed, errors = 0, 0, []

    for i, row in enumerate(reader, start=2):
        email = (row.get("email") or "").strip().lower()
        if not email:
            errors.append({"row": i, "error": "Email vacío"})
            continue

        first_name = (row.get("first_name") or "").strip()
        last_name = (row.get("last_name") or "").strip()

        # Create or verify user exists
        student, _ = User.objects.get_or_create(
            email=email,
            defaults={
                "username": email,
                "first_name": first_name,
                "last_name": last_name,
                "role": "STUDENT",
                "is_active": True,
            },
        )

        # update names if provided and different
        update_fields = []
        if first_name and student.first_name != first_name:
            student.first_name = first_name
            update_fields.append("first_name")
        if last_name and student.last_name != last_name:
            student.last_name = last_name
            update_fields.append("last_name")

        if update_fields:
            student.save(update_fields=update_fields)

        # Create enrollment
        enrollment_kwargs = {"student": student}
        if isinstance(subject_or_course_subject, CourseSubject):
            enrollment_kwargs["course_subject"] = subject_or_course_subject
        else:
            enrollment_kwargs["subject"] = subject_or_course_subject

        _, was_created = Enrollment.objects.get_or_create(**enrollment_kwargs)
        if was_created:
            created += 1
        else:
            existed += 1

    return {"created": created, "existed": existed, "errors": errors}


def normalize_result_score(
    val: str, subject_or_course_subject: Union[Subject, CourseSubject]
) -> float | None:
    """Normalize score string to float within the tenant grade range."""
    raw = (val or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        score = float(raw)
    except ValueError:
        return None

    tenant = (
        subject_or_course_subject.tenant
        if hasattr(subject_or_course_subject, "tenant")
        else subject_or_course_subject.course.tenant
    )
    min_grade, max_grade = get_grade_bounds_for_tenant(tenant)
    if float(min_grade) <= score <= float(max_grade):
        return round(score, 2)
    return None


def process_results_csv(
    subject_or_course_subject: Union[Subject, CourseSubject], file_obj
) -> Dict[str, Any]:
    """
    Process CSV file to upload student results.
    CSV format: student_email, exercise_name, score
    """
    tenant, school_year = _get_active_school_year_for_subject_or_course_subject(
        subject_or_course_subject
    )

    active_period = None
    if school_year is not None:
        active_period = (
            AcademicPeriod.objects.filter(
                tenant=tenant,
                year__gte=school_year.start_date.year,
                year__lte=school_year.end_date.year,
                is_closed=False,
            )
            .order_by("year", "sequence")
            .first()
        )
        if active_period is None:
            raise ValidationError(
                {
                    "detail": "No hay periodos académicos abiertos dentro del año escolar activo.",
                }
            )

    decoded = file_obj.read().decode("utf-8", errors="ignore")
    reader = csv.DictReader(io.StringIO(decoded))

    required = {"student_email", "exercise_name", "score"}
    fieldnames = [c.strip().lower() for c in (reader.fieldnames or [])]
    if not required.issubset(set(fieldnames)):
        raise ValidationError(
            {
                "detail": "CSV inválido. Debe tener columnas: student_email, exercise_name, score."
            }
        )

    created, updated, skipped, errors = 0, 0, 0, []

    # Pre-fetch exercises to minimize DB hits
    exercise_cache: Dict[str, Exercise] = {
        ex.name.lower(): ex for ex in subject_or_course_subject.exercises.all()
    }

    is_course_subject = isinstance(subject_or_course_subject, CourseSubject)
    for i, row in enumerate(reader, start=2):
        email = (row.get("student_email") or "").strip().lower()
        ex_name = (row.get("exercise_name") or "").strip()
        score_val = normalize_result_score(row.get("score"), subject_or_course_subject)
        comment = (row.get("comment") or "").strip()

        if not email or not ex_name or score_val is None:
            errors.append({"row": i, "error": "Datos inválidos en columnas requeridas"})
            continue

        try:
            student = User.objects.get(email=email)
        except User.DoesNotExist:
            errors.append({"row": i, "error": f"Estudiante no encontrado: {email}"})
            continue

        try:
            if is_course_subject:
                enrollment = Enrollment.objects.get(
                    course_subject=subject_or_course_subject, student=student
                )
            else:
                enrollment = Enrollment.objects.get(
                    subject=subject_or_course_subject, student=student
                )
        except Enrollment.DoesNotExist:
            errors.append(
                {"row": i, "error": f"Estudiante no inscrito en la materia: {email}"}
            )
            continue

        # Get or create exercise
        exercise = exercise_cache.get(ex_name.lower())
        if not exercise:
            exercise_kwargs = {
                "tenant": tenant,
                "name": ex_name,
                "order": subject_or_course_subject.exercises.count(),
            }
            if active_period is not None:
                exercise_kwargs["academic_period"] = active_period
            if is_course_subject:
                exercise_kwargs["course_subject"] = subject_or_course_subject
            else:
                exercise_kwargs["subject"] = subject_or_course_subject

            exercise = Exercise.objects.create(**exercise_kwargs)
            exercise_cache[ex_name.lower()] = exercise

        # Update or create result
        _, was_created = StudentExerciseResult.objects.update_or_create(
            enrollment=enrollment,
            exercise=exercise,
            defaults={
                "tenant": enrollment.tenant,
                "score": score_val,
                "status": None,
                "comment": comment,
            },
        )

        if was_created:
            created += 1
        else:
            updated += 1

    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
    }
