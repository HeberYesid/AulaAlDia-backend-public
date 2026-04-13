from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Tenant
from courses.models import (
    AcademicPeriod,
    Enrollment,
    Exercise,
    SchoolYear,
    StudentExerciseResult,
    Subject,
)


def _create_active_school_year(tenant, created_by):
    current_year = timezone.localdate().year
    return SchoolYear.objects.create(
        tenant=tenant,
        start_date=f"{current_year}-01-01",
        end_date=f"{current_year}-12-31",
        enrollment_open_date=f"{current_year}-01-10",
        enrollment_close_date=f"{current_year}-03-10",
        evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
        is_active=True,
        created_by=created_by,
    )


def _create_period(
    tenant,
    created_by,
    *,
    year,
    sequence,
    start_date,
    end_date,
    is_closed=False,
):
    return AcademicPeriod.objects.create(
        tenant=tenant,
        year=year,
        period_number=sequence,
        sequence=sequence,
        start_date=start_date,
        end_date=end_date,
        is_closed=is_closed,
        created_by=created_by,
    )


@pytest.mark.django_db
class TestActiveAcademicPeriodGate:
    def test_observations_require_active_period_for_read_and_write(
        self,
        teacher_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Periodo Obs", slug="periodo-obs")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        school_year = _create_active_school_year(tenant, teacher_user)
        today = timezone.localdate()
        _create_period(
            tenant,
            teacher_user,
            year=school_year.start_date.year,
            sequence=1,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=10),
            is_closed=True,
        )

        create_response = teacher_client.post(
            reverse("observation-list"),
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Seguimiento",
                "description": "Debe fallar sin periodo vigente.",
            },
            format="json",
        )

        assert create_response.status_code == 409
        assert create_response.data["error_code"] == "NO_ACTIVE_ACADEMIC_PERIOD"

        list_response = teacher_client.get(reverse("observation-list"))
        assert list_response.status_code == 409
        assert list_response.data["error_code"] == "NO_ACTIVE_ACADEMIC_PERIOD"

    def test_absences_block_without_period_and_allow_with_open_period(
        self,
        teacher_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Periodo Abs", slug="periodo-abs")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        school_year = _create_active_school_year(tenant, teacher_user)
        subject = Subject.objects.create(
            tenant=tenant,
            name="Matematicas",
            code="MAT-PER",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_user,
        )

        today = timezone.localdate()
        _create_period(
            tenant,
            teacher_user,
            year=school_year.start_date.year,
            sequence=1,
            start_date=today - timedelta(days=20),
            end_date=today - timedelta(days=10),
            is_closed=True,
        )

        payload = {
            "student_id": student_user.id,
            "subject_id": subject.id,
            "date": str(today),
            "justified": False,
        }

        blocked_response = teacher_client.post(
            reverse("absence-list"),
            payload,
            format="json",
        )

        assert blocked_response.status_code == 409
        assert blocked_response.data["error_code"] == "NO_ACTIVE_ACADEMIC_PERIOD"
        assert Enrollment.objects.filter(id=enrollment.id).exists()

        _create_period(
            tenant,
            teacher_user,
            year=school_year.start_date.year,
            sequence=2,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=5),
            is_closed=False,
        )

        allowed_response = teacher_client.post(
            reverse("absence-list"),
            payload,
            format="json",
        )

        assert allowed_response.status_code == 201

    def test_enrollment_results_only_include_current_period(
        self,
        teacher_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Periodo Notas", slug="periodo-notas")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        school_year = _create_active_school_year(tenant, teacher_user)
        today = timezone.localdate()
        active_period = _create_period(
            tenant,
            teacher_user,
            year=school_year.start_date.year,
            sequence=1,
            start_date=today - timedelta(days=3),
            end_date=today + timedelta(days=3),
            is_closed=False,
        )
        previous_period = _create_period(
            tenant,
            teacher_user,
            year=school_year.start_date.year,
            sequence=2,
            start_date=today - timedelta(days=20),
            end_date=today - timedelta(days=10),
            is_closed=True,
        )

        subject = Subject.objects.create(
            tenant=tenant,
            name="Historia",
            code="HIS-PER",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_user,
        )
        exercise_current = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=active_period,
            name="Quiz actual",
            order=1,
        )
        exercise_old = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=previous_period,
            name="Quiz previo",
            order=2,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise_current,
            score=4.0,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise_old,
            score=3.0,
            status=None,
        )

        response = teacher_client.get(reverse("enrollment-results", kwargs={"pk": enrollment.id}))

        assert response.status_code == 200
        assert len(response.data["results"]) == 1
        assert response.data["results"][0]["exercise_name"] == "Quiz actual"
