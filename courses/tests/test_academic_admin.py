import pytest
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile

from accounts.models import Tenant
from courses.models import (
    AcademicSettings,
    AcademicPeriod,
    Enrollment,
    Exercise,
    GradingScale,
    Subject,
)


@pytest.mark.django_db
class TestAcademicSettingsAPI:
    def test_admin_can_get_and_update_academic_settings(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Uno", slug="colegio-uno")
        assign_user_to_tenant(admin_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("academic-settings")
        response = admin_client.get(url)

        assert response.status_code == 200
        assert response.data["period_scheme"] == "TRIMESTER"
        assert response.data["min_grade"] == "1.00"

        patch_response = admin_client.patch(
            url,
            {
                "period_scheme": "SEMESTER",
                "min_grade": "0.00",
                "max_grade": "5.00",
                "passing_grade": "3.00",
                "lock_grades_after_deadline": True,
            },
            format="json",
        )

        assert patch_response.status_code == 200

        settings = AcademicSettings.objects.get(tenant=tenant)
        assert settings.period_scheme == AcademicSettings.PeriodScheme.SEMESTER
        assert str(settings.min_grade) == "0.00"

    def test_creating_active_scale_updates_current_settings(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Dos", slug="colegio-dos")
        assign_user_to_tenant(admin_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        scale_response = admin_client.post(
            reverse("grading-scale-list"),
            {
                "name": "Escala Institucional",
                "description": "Escala cualitativa base",
                "is_active": True,
                "ranges": [
                    {
                        "label": "Superior",
                        "min_value": "4.60",
                        "max_value": "5.00",
                        "order": 1,
                    },
                    {
                        "label": "Alto",
                        "min_value": "4.00",
                        "max_value": "4.59",
                        "order": 2,
                    },
                    {
                        "label": "Básico",
                        "min_value": "3.00",
                        "max_value": "3.99",
                        "order": 3,
                    },
                    {
                        "label": "Bajo",
                        "min_value": "0.00",
                        "max_value": "2.99",
                        "order": 4,
                    },
                ],
            },
            format="json",
        )

        assert scale_response.status_code == 201

        settings_response = admin_client.get(reverse("academic-settings"))

        assert settings_response.status_code == 200
        assert (
            settings_response.data["active_grading_scale"] == scale_response.data["id"]
        )
        assert len(settings_response.data["available_grading_scales"]) == 1


@pytest.mark.django_db
class TestAcademicGradeLocks:
    def test_teacher_cannot_create_exercise_in_locked_period(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Cinco", slug="colegio-cinco")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Ciencias",
            code="CIE-01",
            teacher=teacher_user,
        )
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            period_number=1,
            sequence=1,
            name="Periodo bloqueado",
            grading_deadline=timezone.now() - timezone.timedelta(days=1),
            lock_after_deadline=True,
            created_by=teacher_user,
        )

        response = teacher_client.post(
            reverse("exercise-list"),
            {
                "subject": subject.id,
                "academic_period": period.id,
                "name": "Laboratorio 1",
                "order": 1,
            },
            format="json",
        )

        assert response.status_code == 400
        assert (
            response.data["academic_period"][0]
            == "No puedes asociar ejercicios a un periodo académico bloqueado."
        )

    def test_teacher_cannot_move_exercise_to_locked_period(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Seis", slug="colegio-seis")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Historia",
            code="HIS-01",
            teacher=teacher_user,
        )
        open_period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            period_number=1,
            sequence=1,
            name="Periodo abierto",
            grading_deadline=timezone.now() + timezone.timedelta(days=10),
            lock_after_deadline=True,
            created_by=teacher_user,
        )
        locked_period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            period_number=2,
            sequence=2,
            name="Periodo cerrado",
            grading_deadline=timezone.now() - timezone.timedelta(days=1),
            lock_after_deadline=True,
            created_by=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=open_period,
            name="Ensayo 1",
            order=1,
        )

        response = teacher_client.patch(
            reverse("exercise-detail", kwargs={"pk": exercise.pk}),
            {"academic_period": locked_period.id},
            format="json",
        )

        assert response.status_code == 400
        assert (
            response.data["academic_period"][0]
            == "No puedes asociar ejercicios a un periodo académico bloqueado."
        )

    def test_teacher_cannot_create_result_when_period_is_locked(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Tres", slug="colegio-tres")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MAT-01",
            teacher=teacher_user,
        )
        student = create_user(
            email="student-lock@test.com",
            username="student-lock@test.com",
            role="STUDENT",
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            period_number=1,
            sequence=1,
            name="Trimestre bloqueado",
            start_date=timezone.localdate() - timezone.timedelta(days=30),
            end_date=timezone.localdate() + timezone.timedelta(days=30),
            grading_deadline=timezone.now() - timezone.timedelta(days=1),
            lock_after_deadline=True,
            created_by=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            name="Quiz 1",
            order=1,
        )

        response = teacher_client.post(
            reverse("result-list"),
            {
                "enrollment": enrollment.id,
                "exercise": exercise.id,
                "score": "4.50",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "no permite edición de notas" in response.data["detail"]

    def test_csv_results_accept_zero_score_when_tenant_min_grade_is_zero(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Cuatro", slug="colegio-cuatro")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        AcademicSettings.objects.create(
            tenant=tenant,
            min_grade="0.00",
            max_grade="5.00",
            passing_grade="3.00",
        )

        subject = Subject.objects.create(
            tenant=tenant,
            name="Lenguaje",
            code="LEN-01",
            teacher=teacher_user,
        )
        student = create_user(
            email="student-zero@test.com",
            username="student-zero@test.com",
            role="STUDENT",
        )
        assign_user_to_tenant(student, tenant)
        Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        csv_file = SimpleUploadedFile(
            "results.csv",
            b"student_email,exercise_name,score\nstudent-zero@test.com,Trabajo 1,0.0",
            content_type="text/csv",
        )

        response = teacher_client.post(
            reverse("subject-upload-results-csv", kwargs={"pk": subject.pk}),
            {"file": csv_file},
            format="multipart",
        )

        assert response.status_code == 200
        assert response.data["created"] == 1
        scale = GradingScale.objects.filter(tenant=tenant).first()
        assert scale is None
