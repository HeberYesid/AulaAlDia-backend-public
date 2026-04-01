import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from accounts.models import Tenant
from courses.models import (
    AcademicPeriod,
    Enrollment,
    SchoolYear,
    Subject,
    TeacherEvaluation,
)

User = get_user_model()


def _create_active_school_year_and_period(tenant, created_by):
    school_year = SchoolYear.objects.create(
        tenant=tenant,
        start_date="2026-01-01",
        end_date="2026-12-31",
        enrollment_open_date="2026-01-10",
        enrollment_close_date="2026-03-10",
        evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
        is_active=True,
        created_by=created_by,
    )
    period = AcademicPeriod.objects.create(
        tenant=tenant,
        year=school_year.start_date.year,
        period_number=1,
        sequence=1,
        start_date=school_year.start_date,
        end_date=school_year.end_date,
        is_closed=False,
        created_by=created_by,
    )
    return school_year, period


def _tenant_client(user, tenant):
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
    return client


@pytest.mark.django_db
class TestTeacherEvaluationAPI:
    URL = "/api/v1/courses/teacher-evaluations/"

    def _build_context(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
        *,
        slug,
    ):
        tenant = Tenant.objects.create(name=f"Evaluaciones {slug}", slug=f"eval-{slug}")

        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(admin_user, tenant)

        school_year, period = _create_active_school_year_and_period(tenant, admin_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code=f"MAT-{slug.upper()}",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_user,
        )

        other_student = create_user(
            email=f"other-{slug}@example.com",
            username=f"other-{slug}@example.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(other_student, tenant)
        other_enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=other_student,
        )

        return {
            "tenant": tenant,
            "school_year": school_year,
            "period": period,
            "subject": subject,
            "enrollment": enrollment,
            "other_enrollment": other_enrollment,
        }

    def test_student_can_create_evaluation(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="create",
        )
        client = _tenant_client(student_user, context["tenant"])

        response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "clarity_score": 5,
                "methodology_score": 4,
                "engagement_score": 5,
                "respect_score": 5,
                "comment": "Muy buena clase.",
            },
            format="json",
        )

        assert response.status_code == 201
        assert response.data["teacher_id"] == teacher_user.id
        assert response.data["subject_id"] == context["subject"].id
        assert response.data["overall_score"] == 4.75

        evaluation = TeacherEvaluation.objects.get(id=response.data["id"])
        assert evaluation.tenant_id == context["tenant"].id
        assert evaluation.academic_period_id == context["period"].id

    def test_student_cannot_evaluate_other_student_enrollment(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="ownership",
        )
        client = _tenant_client(student_user, context["tenant"])

        response = client.post(
            self.URL,
            {
                "enrollment_id": context["other_enrollment"].id,
                "clarity_score": 4,
                "methodology_score": 4,
                "engagement_score": 4,
                "respect_score": 4,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "Solo puedes evaluar materias" in str(response.data)

    def test_student_cannot_submit_duplicate_evaluation_same_period(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="duplicate",
        )
        client = _tenant_client(student_user, context["tenant"])
        payload = {
            "enrollment_id": context["enrollment"].id,
            "clarity_score": 4,
            "methodology_score": 4,
            "engagement_score": 4,
            "respect_score": 4,
        }

        first_response = client.post(self.URL, payload, format="json")
        second_response = client.post(self.URL, payload, format="json")

        assert first_response.status_code == 201
        assert second_response.status_code == 400
        assert "Ya registraste una evaluación" in str(second_response.data)

    def test_options_returns_only_pending_enrollments(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="options",
        )
        client = _tenant_client(student_user, context["tenant"])

        initial_response = client.get(f"{self.URL}options/")
        assert initial_response.status_code == 200
        assert len(initial_response.data["options"]) == 1
        assert initial_response.data["options"][0]["enrollment_id"] == context["enrollment"].id

        created_response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "clarity_score": 5,
                "methodology_score": 5,
                "engagement_score": 5,
                "respect_score": 5,
            },
            format="json",
        )
        assert created_response.status_code == 201

        after_response = client.get(f"{self.URL}options/")
        assert after_response.status_code == 200
        assert after_response.data["options"] == []

    def test_my_endpoint_returns_student_evaluations(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="my",
        )
        TeacherEvaluation.objects.create(
            tenant=context["tenant"],
            enrollment=context["enrollment"],
            teacher=teacher_user,
            academic_period=context["period"],
            clarity_score=5,
            methodology_score=4,
            engagement_score=4,
            respect_score=5,
            comment="Excelente acompañamiento.",
        )

        client = _tenant_client(student_user, context["tenant"])
        response = client.get(f"{self.URL}my/")

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["subject_name"] == context["subject"].name
        assert "student" not in response.data[0]

    def test_teacher_report_is_aggregated_and_anonymous(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="report",
        )

        TeacherEvaluation.objects.create(
            tenant=context["tenant"],
            enrollment=context["enrollment"],
            teacher=teacher_user,
            academic_period=context["period"],
            clarity_score=5,
            methodology_score=4,
            engagement_score=5,
            respect_score=5,
            comment="Muy buen profesor.",
        )
        TeacherEvaluation.objects.create(
            tenant=context["tenant"],
            enrollment=context["other_enrollment"],
            teacher=teacher_user,
            academic_period=context["period"],
            clarity_score=4,
            methodology_score=4,
            engagement_score=4,
            respect_score=4,
            comment="Explica con claridad.",
        )

        teacher_client = _tenant_client(teacher_user, context["tenant"])
        response = teacher_client.get(f"{self.URL}report/")

        assert response.status_code == 200
        assert response.data["summary"]["total_responses"] == 2
        assert len(response.data["results"]) == 1

        result = response.data["results"][0]
        assert result["metrics"]["responses_count"] == 2
        assert result["teacher"]["id"] == teacher_user.id
        assert "student" not in result
        assert all(
            set(comment.keys()) == {"comment", "created_at"} for comment in result["comments"]
        )

    def test_teacher_cannot_use_student_only_endpoints(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="permissions",
        )
        teacher_client = _tenant_client(teacher_user, context["tenant"])

        options_response = teacher_client.get(f"{self.URL}options/")
        my_response = teacher_client.get(f"{self.URL}my/")
        create_response = teacher_client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "clarity_score": 5,
                "methodology_score": 5,
                "engagement_score": 5,
                "respect_score": 5,
            },
            format="json",
        )

        assert options_response.status_code == 403
        assert my_response.status_code == 403
        assert create_response.status_code == 403

    def test_admin_can_view_filtered_report(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_context(
            create_user,
            teacher_user,
            student_user,
            admin_user,
            assign_user_to_tenant,
            slug="admin-filter",
        )

        TeacherEvaluation.objects.create(
            tenant=context["tenant"],
            enrollment=context["enrollment"],
            teacher=teacher_user,
            academic_period=context["period"],
            clarity_score=5,
            methodology_score=4,
            engagement_score=5,
            respect_score=4,
            comment="Buena dinámica.",
        )

        admin_client = _tenant_client(admin_user, context["tenant"])
        response = admin_client.get(f"{self.URL}report/?teacher_id={teacher_user.id}")

        assert response.status_code == 200
        assert response.data["summary"]["total_responses"] == 1
        assert len(response.data["results"]) == 1
