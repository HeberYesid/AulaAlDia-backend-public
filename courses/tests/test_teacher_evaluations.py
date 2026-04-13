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
    TeacherEvaluationQuestion,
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

    @staticmethod
    def _answers_for(questions_by_code, *, clarity=5, methodology=4, engagement=5, respect=5):
        return [
            {"question_id": questions_by_code["clarity"].id, "numeric_score": clarity},
            {"question_id": questions_by_code["methodology"].id, "numeric_score": methodology},
            {"question_id": questions_by_code["engagement"].id, "numeric_score": engagement},
            {"question_id": questions_by_code["respect"].id, "numeric_score": respect},
        ]

    def _question_map(self, tenant):
        return {
            question.code: question
            for question in TeacherEvaluationQuestion.objects.filter(tenant=tenant)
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

        options_response = client.get(f"{self.URL}options/")
        assert options_response.status_code == 200
        questions_by_code = self._question_map(context["tenant"])

        response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(questions_by_code),
            },
            format="json",
        )

        assert response.status_code == 201
        assert response.data["teacher_id"] == teacher_user.id
        assert response.data["subject_id"] == context["subject"].id
        assert response.data["overall_score"] == 4.75
        assert len(response.data["responses"]) >= 4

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
        client.get(f"{self.URL}options/")
        questions_by_code = self._question_map(context["tenant"])

        response = client.post(
            self.URL,
            {
                "enrollment_id": context["other_enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code, clarity=4, methodology=4, engagement=4, respect=4
                ),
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
        client.get(f"{self.URL}options/")
        questions_by_code = self._question_map(context["tenant"])

        payload = {
            "enrollment_id": context["enrollment"].id,
            "answers": self._answers_for(
                questions_by_code,
                clarity=4,
                methodology=4,
                engagement=4,
                respect=4,
            ),
        }

        first_response = client.post(self.URL, payload, format="json")
        second_response = client.post(self.URL, payload, format="json")

        assert first_response.status_code == 201
        assert second_response.status_code == 400
        assert "Ya registraste una evaluación" in str(second_response.data)

    def test_options_returns_only_pending_enrollments_and_questions(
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
        option = initial_response.data["options"][0]
        assert option["enrollment_id"] == context["enrollment"].id
        assert len(option["questions"]) >= 4
        assert {item["code"] for item in option["questions"] if item["code"]} >= {
            "clarity",
            "methodology",
            "engagement",
            "respect",
        }

        questions_by_code = self._question_map(context["tenant"])
        created_response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(questions_by_code),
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
        client = _tenant_client(student_user, context["tenant"])

        client.get(f"{self.URL}options/")
        questions_by_code = self._question_map(context["tenant"])
        create_response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code,
                    clarity=5,
                    methodology=4,
                    engagement=4,
                    respect=5,
                )
                + [
                    {
                        "question_id": questions_by_code["respect"].id,
                        "numeric_score": 5,
                    }
                ],
            },
            format="json",
        )

        assert create_response.status_code == 400

        valid_response = client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code,
                    clarity=5,
                    methodology=4,
                    engagement=4,
                    respect=5,
                ),
            },
            format="json",
        )
        assert valid_response.status_code == 201

        response = client.get(f"{self.URL}my/")
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["subject_name"] == context["subject"].name
        assert "student" not in response.data[0]
        assert len(response.data[0]["responses"]) >= 4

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

        student_client = _tenant_client(student_user, context["tenant"])
        student_client.get(f"{self.URL}options/")
        questions_by_code = self._question_map(context["tenant"])

        create_first = student_client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code,
                    clarity=5,
                    methodology=4,
                    engagement=5,
                    respect=5,
                ),
            },
            format="json",
        )
        assert create_first.status_code == 201

        other_student = context["other_enrollment"].student
        other_client = _tenant_client(other_student, context["tenant"])
        other_client.get(f"{self.URL}options/")
        create_second = other_client.post(
            self.URL,
            {
                "enrollment_id": context["other_enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code,
                    clarity=4,
                    methodology=4,
                    engagement=4,
                    respect=4,
                ),
            },
            format="json",
        )
        assert create_second.status_code == 201

        teacher_client = _tenant_client(teacher_user, context["tenant"])
        response = teacher_client.get(f"{self.URL}report/")

        assert response.status_code == 200
        assert response.data["summary"]["total_responses"] == 2
        assert len(response.data["results"]) == 1

        result = response.data["results"][0]
        assert result["metrics"]["responses_count"] == 2
        assert result["teacher"]["id"] == teacher_user.id
        assert "student" not in result
        assert all("prompt" in metric for metric in result["question_metrics"])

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
                "answers": [],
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

        student_client = _tenant_client(student_user, context["tenant"])
        student_client.get(f"{self.URL}options/")
        questions_by_code = self._question_map(context["tenant"])
        create_response = student_client.post(
            self.URL,
            {
                "enrollment_id": context["enrollment"].id,
                "answers": self._answers_for(
                    questions_by_code,
                    clarity=5,
                    methodology=4,
                    engagement=5,
                    respect=4,
                ),
            },
            format="json",
        )
        assert create_response.status_code == 201

        admin_client = _tenant_client(admin_user, context["tenant"])
        response = admin_client.get(f"{self.URL}report/?teacher_id={teacher_user.id}")

        assert response.status_code == 200
        assert response.data["summary"]["total_responses"] == 1
        assert len(response.data["results"]) == 1


@pytest.mark.django_db
class TestTeacherEvaluationQuestionAPI:
    URL = "/api/v1/courses/teacher-evaluation-questions/"

    def _build_admin_context(self, create_user, admin_user, assign_user_to_tenant, *, slug):
        tenant = Tenant.objects.create(name=f"Preguntas {slug}", slug=f"questions-{slug}")
        assign_user_to_tenant(admin_user, tenant)

        teacher = create_user(
            email=f"teacher-{slug}@example.com",
            username=f"teacher-{slug}@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher, tenant)
        return {"tenant": tenant, "teacher": teacher}

    def test_admin_can_list_and_create_custom_question(
        self,
        create_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_admin_context(
            create_user,
            admin_user,
            assign_user_to_tenant,
            slug="list-create",
        )
        client = _tenant_client(admin_user, context["tenant"])

        list_response = client.get(self.URL)
        assert list_response.status_code == 200
        assert len(list_response.data) >= 4
        assert {item["code"] for item in list_response.data if item["code"]} >= {
            "clarity",
            "methodology",
            "engagement",
            "respect",
        }

        create_response = client.post(
            self.URL,
            {
                "prompt": "¿Recomendarías esta clase a otro estudiante?",
                "help_text": "Comparte tu percepción general.",
                "question_type": TeacherEvaluationQuestion.QuestionType.TEXT,
                "is_required": False,
                "is_active": True,
                "display_order": 10,
            },
            format="json",
        )

        assert create_response.status_code == 201
        assert create_response.data["code"] == ""
        assert create_response.data["question_type"] == TeacherEvaluationQuestion.QuestionType.TEXT

    def test_admin_can_patch_default_question_and_cannot_change_code(
        self,
        create_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_admin_context(
            create_user,
            admin_user,
            assign_user_to_tenant,
            slug="patch-default",
        )
        client = _tenant_client(admin_user, context["tenant"])

        list_response = client.get(self.URL)
        assert list_response.status_code == 200
        clarity_question = next(item for item in list_response.data if item["code"] == "clarity")

        patch_response = client.patch(
            f"{self.URL}{clarity_question['id']}/",
            {
                "prompt": "Claridad para explicar contenidos",
                "is_active": False,
            },
            format="json",
        )
        assert patch_response.status_code == 200
        assert patch_response.data["prompt"] == "Claridad para explicar contenidos"
        assert patch_response.data["is_active"] is False

        patch_code_response = client.patch(
            f"{self.URL}{clarity_question['id']}/",
            {"code": "changed"},
            format="json",
        )
        assert patch_code_response.status_code == 400
        assert "código" in str(patch_code_response.data).lower()

    def test_admin_can_reorder_questions(
        self,
        create_user,
        admin_user,
        assign_user_to_tenant,
    ):
        context = self._build_admin_context(
            create_user,
            admin_user,
            assign_user_to_tenant,
            slug="reorder",
        )
        client = _tenant_client(admin_user, context["tenant"])

        list_response = client.get(self.URL)
        assert list_response.status_code == 200
        first_four_ids = [item["id"] for item in list_response.data[:4]]
        reordered = list(reversed(first_four_ids))

        reorder_response = client.post(
            f"{self.URL}reorder/",
            {"question_ids": reordered},
            format="json",
        )

        assert reorder_response.status_code == 200
        ordered_ids = [item["id"] for item in reorder_response.data[:4]]
        assert ordered_ids == reordered

    def test_non_admin_cannot_manage_questions(
        self,
        create_user,
        teacher_user,
        student_user,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Preguntas permisos", slug="questions-permissions")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        teacher_client = _tenant_client(teacher_user, tenant)
        student_client = _tenant_client(student_user, tenant)

        assert teacher_client.get(self.URL).status_code == 403
        assert student_client.get(self.URL).status_code == 403
