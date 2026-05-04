from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.contrib.auth import get_user_model

from accounts.models import Tenant
from courses.models import (
    SchoolYear,
    AcademicPeriod,
    Enrollment,
    Exercise,
    StudentExerciseResult,
)
from courses.models_curriculum import (
    CourseSection,
    GradeLevel,
    Course,
    Curriculum,
    CurriculumSubject,
    CourseSubject,
)
from courses.models import Subject

User = get_user_model()


def _create_active_school_year(tenant, created_by):
    return SchoolYear.objects.create(
        tenant=tenant,
        start_date="2026-01-01",
        end_date="2026-12-31",
        enrollment_open_date="2026-01-10",
        enrollment_close_date="2026-03-10",
        evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
        is_active=True,
        created_by=created_by,
    )


def _create_open_academic_period(tenant, created_by, year=None):
    today = date.today()
    period_year = year or today.year
    return AcademicPeriod.objects.create(
        tenant=tenant,
        year=period_year,
        sequence=1,
        name=f"Periodo {period_year}-1",
        start_date=today - timedelta(days=30),
        end_date=today + timedelta(days=30),
        lock_after_deadline=False,
        created_by=created_by,
    )


@pytest.mark.django_db
class TestCurriculumCatalogAPI:
    def _assign_admin_to_tenant(self, admin_client, admin_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(
            name="Colegio Curriculo",
            slug="colegio-curriculo",
        )
        assign_user_to_tenant(admin_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        return tenant

    def _normalize_results(self, response):
        payload = response.data
        if isinstance(payload, dict) and "results" in payload:
            return payload["results"]
        return payload

    def test_list_grade_levels_includes_entries_without_courses(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        _create_active_school_year(tenant, admin_user)
        grade = GradeLevel.objects.create(tenant=tenant, name="6", order=1)

        response = admin_client.get(reverse("grade-level-list"))

        assert response.status_code == 200
        results = self._normalize_results(response)
        result_ids = {row["id"] for row in results}
        assert grade.id in result_ids

    def test_patch_grade_level_without_courses_succeeds(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        _create_active_school_year(tenant, admin_user)
        grade = GradeLevel.objects.create(tenant=tenant, name="7", order=2)

        response = admin_client.patch(
            reverse("grade-level-detail", kwargs={"pk": grade.pk}),
            {"is_active": False},
            format="json",
        )

        assert response.status_code == 200
        grade.refresh_from_db()
        assert grade.is_active is False

    def test_create_grade_level_auto_assigns_next_order_when_not_provided(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        _create_active_school_year(tenant, admin_user)
        GradeLevel.objects.create(tenant=tenant, name="6", order=1)
        GradeLevel.objects.create(tenant=tenant, name="7", order=4)

        response = admin_client.post(
            reverse("grade-level-list"),
            {"name": "8", "is_active": True},
            format="json",
        )

        assert response.status_code == 201
        created_id = response.data["id"]
        created_grade = GradeLevel.objects.get(pk=created_id)
        assert created_grade.order == 5

    def test_list_course_sections_includes_entries_without_courses(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        _create_active_school_year(tenant, admin_user)
        section = CourseSection.objects.create(tenant=tenant, name="A")

        response = admin_client.get(reverse("course-section-list"))

        assert response.status_code == 200
        results = self._normalize_results(response)
        result_ids = {row["id"] for row in results}
        assert section.id in result_ids

    def test_patch_course_section_without_courses_succeeds(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        _create_active_school_year(tenant, admin_user)
        section = CourseSection.objects.create(tenant=tenant, name="B")

        response = admin_client.patch(
            reverse("course-section-detail", kwargs={"pk": section.pk}),
            {"is_active": False},
            format="json",
        )

        assert response.status_code == 200
        section.refresh_from_db()
        assert section.is_active is False

    def test_delete_course_with_associated_subjects_returns_conflict(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        school_year = _create_active_school_year(tenant, admin_user)
        grade_level = GradeLevel.objects.create(tenant=tenant, name="9", order=9)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="9A",
            school_year=school_year,
        )
        Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MAT-9A",
            course=course,
            teacher=admin_user,
        )

        response = admin_client.delete(
            reverse("course-detail", kwargs={"pk": course.pk}),
        )

        assert response.status_code == 409
        assert response.data["error_code"] == "COURSE_HAS_DEPENDENT_RECORDS"
        assert "materias asociadas" in response.data["detail"]
        assert Course.objects.filter(pk=course.pk).exists()

    def test_patch_course_allows_changing_curriculum_when_no_dependencies(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        school_year = _create_active_school_year(tenant, admin_user)
        grade_level = GradeLevel.objects.create(tenant=tenant, name="10", order=10)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="10A",
            school_year=school_year,
        )

        current_curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla actual",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
        )
        current_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=current_curriculum,
            name="Materia actual",
            code="ACT-1",
            order=1,
        )
        CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=current_subject,
            code="ACT-1",
        )

        replacement_curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla nueva",
            scope_type=Curriculum.ScopeType.GRADE,
            grade_level=grade_level,
        )
        CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=replacement_curriculum,
            name="Álgebra",
            code="ALG-10",
            order=1,
        )
        CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=replacement_curriculum,
            name="Geometría",
            code="GEO-10",
            order=2,
        )

        response = admin_client.patch(
            reverse("course-detail", kwargs={"pk": course.pk}),
            {"curriculum_id": replacement_curriculum.id},
            format="json",
        )

        assert response.status_code == 200
        assert Curriculum.objects.filter(
            tenant=tenant,
            course=course,
            scope_type=Curriculum.ScopeType.COURSE,
            name__startswith="Malla nueva",
        ).exists()

        course_subject_names = list(
            CourseSubject.objects.filter(course=course)
            .order_by("curriculum_subject__order")
            .values_list("curriculum_subject__name", flat=True)
        )
        assert course_subject_names == ["Álgebra", "Geometría"]

    def test_patch_course_rejects_curriculum_change_with_existing_enrollments(
        self,
        admin_client,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        assign_user_to_tenant(student_user, tenant)
        school_year = _create_active_school_year(tenant, admin_user)
        grade_level = GradeLevel.objects.create(tenant=tenant, name="11", order=11)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="11A",
            school_year=school_year,
        )

        current_curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla 11 actual",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
        )
        current_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=current_curriculum,
            name="Química",
            code="QUI-11",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=current_subject,
            teacher=admin_user,
            code="QUI-11",
        )
        Enrollment.objects.create(
            tenant=tenant,
            course_subject=course_subject,
            student=student_user,
        )

        replacement_curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla 11 nueva",
            scope_type=Curriculum.ScopeType.GRADE,
            grade_level=grade_level,
        )
        CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=replacement_curriculum,
            name="Física",
            code="FIS-11",
            order=1,
        )

        response = admin_client.patch(
            reverse("course-detail", kwargs={"pk": course.pk}),
            {"curriculum_id": replacement_curriculum.id},
            format="json",
        )

        assert response.status_code == 400
        assert "curriculum_id" in response.data
        assert "matrículas o evaluaciones" in str(response.data["curriculum_id"])

    def test_subject_detail_supports_negative_course_subject_identifier(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        school_year = _create_active_school_year(tenant, admin_user)
        grade_level = GradeLevel.objects.create(tenant=tenant, name="6", order=6)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="6A",
            school_year=school_year,
        )
        curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla Sexto",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
        )
        curriculum_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=curriculum,
            name="Inglés",
            code="ING-6",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=curriculum_subject,
            teacher=admin_user,
            code="ING-6A",
        )

        response = admin_client.get(
            reverse("subject-detail", kwargs={"pk": -course_subject.pk}),
        )

        assert response.status_code == 200
        assert response.data["id"] == course_subject.id
        assert response.data["name"] == "Inglés"
        assert response.data["course"]["display_name"] == "6A"
        assert response.data["teacher"]["email"] == admin_user.email

    def test_results_list_accepts_negative_subject_filter_for_course_subject(
        self,
        admin_client,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        assign_user_to_tenant(student_user, tenant)
        school_year = _create_active_school_year(tenant, admin_user)
        period = _create_open_academic_period(tenant, admin_user)
        grade_level = GradeLevel.objects.create(tenant=tenant, name="7", order=7)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="7A",
            school_year=school_year,
            academic_period=period,
        )
        curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla Séptimo",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
        )
        curriculum_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=curriculum,
            name="Matemáticas",
            code="MAT-7",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=curriculum_subject,
            teacher=admin_user,
            code="MAT-7A",
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            course_subject=course_subject,
            student=student_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            course_subject=course_subject,
            academic_period=period,
            name="Quiz 1",
            order=1,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            score="4.50",
        )

        response = admin_client.get(
            f"{reverse('result-list')}?subject=-{course_subject.pk}"
        )

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["exercise_name"] == "Quiz 1"


@pytest.mark.django_db
class TestCurriculumCatalogPermissions:
    def _assign_user_to_tenant_and_client(self, user, client, tenant, assign_user_to_tenant):
        assign_user_to_tenant(user, tenant)
        client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

    def _build_course_subject_fixture(
        self,
        *,
        tenant,
        owner_teacher,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(owner_teacher, tenant)
        assign_user_to_tenant(student_user, tenant)

        _create_active_school_year(tenant, admin_user)
        period = _create_open_academic_period(tenant, admin_user)

        grade_level = GradeLevel.objects.create(tenant=tenant, name="8", order=8)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            display_name="8A",
            academic_period=period,
        )
        curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla Octavo",
            scope_type=Curriculum.ScopeType.GRADE,
            grade_level=grade_level,
        )
        curriculum_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=curriculum,
            name="Matemáticas",
            code="MAT8",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=curriculum_subject,
            teacher=owner_teacher,
            code="MAT8A",
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            course_subject=course_subject,
            student=student_user,
        )
        return course_subject, enrollment

    def test_student_cannot_create_grade_level(
        self,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Permisos", slug="colegio-permisos")
        self._assign_user_to_tenant_and_client(
            student_user,
            authenticated_client,
            tenant,
            assign_user_to_tenant,
        )

        response = authenticated_client.post(
            reverse("grade-level-list"),
            {"name": "6", "order": 1},
            format="json",
        )

        assert response.status_code == 403

    def test_teacher_cannot_update_grade_level(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Permisos Teacher",
            slug="colegio-permisos-teacher",
        )
        self._assign_user_to_tenant_and_client(
            teacher_user,
            teacher_client,
            tenant,
            assign_user_to_tenant,
        )
        grade = GradeLevel.objects.create(tenant=tenant, name="7", order=7)

        response = teacher_client.patch(
            reverse("grade-level-detail", kwargs={"pk": grade.pk}),
            {"is_active": False},
            format="json",
        )

        assert response.status_code == 403

    def test_teacher_cannot_patch_enrollment_grade_for_other_teacher_course_subject(
        self,
        teacher_client,
        teacher_user,
        admin_user,
        student_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Materias Teacher",
            slug="colegio-materias-teacher",
        )
        self._assign_user_to_tenant_and_client(
            teacher_user,
            teacher_client,
            tenant,
            assign_user_to_tenant,
        )

        owner_teacher = create_user(
            email="owner.teacher@example.com",
            username="owner.teacher@example.com",
            role=User.Roles.TEACHER,
        )
        course_subject, enrollment = self._build_course_subject_fixture(
            tenant=tenant,
            owner_teacher=owner_teacher,
            admin_user=admin_user,
            student_user=student_user,
            assign_user_to_tenant=assign_user_to_tenant,
        )

        response = teacher_client.patch(
            reverse("course-subject-enrollments", kwargs={"pk": course_subject.pk}),
            {
                "enrollment_id": enrollment.id,
                "manual_final_grade": "4.20",
            },
            format="json",
        )

        enrollment.refresh_from_db()
        assert response.status_code == 404
        assert enrollment.manual_final_grade is None

    def test_owner_teacher_can_patch_enrollment_grade_for_course_subject(
        self,
        teacher_client,
        teacher_user,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Owner", slug="colegio-owner")
        self._assign_user_to_tenant_and_client(
            teacher_user,
            teacher_client,
            tenant,
            assign_user_to_tenant,
        )

        course_subject, enrollment = self._build_course_subject_fixture(
            tenant=tenant,
            owner_teacher=teacher_user,
            admin_user=admin_user,
            student_user=student_user,
            assign_user_to_tenant=assign_user_to_tenant,
        )

        response = teacher_client.patch(
            reverse("course-subject-enrollments", kwargs={"pk": course_subject.pk}),
            {
                "enrollment_id": enrollment.id,
                "manual_final_grade": "4.20",
            },
            format="json",
        )

        enrollment.refresh_from_db()
        assert response.status_code == 200
        assert float(enrollment.manual_final_grade) == 4.2

    def test_patch_enrollment_rejects_other_tenant_academic_period(
        self,
        teacher_client,
        teacher_user,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Scope", slug="colegio-scope")
        self._assign_user_to_tenant_and_client(
            teacher_user,
            teacher_client,
            tenant,
            assign_user_to_tenant,
        )

        course_subject, enrollment = self._build_course_subject_fixture(
            tenant=tenant,
            owner_teacher=teacher_user,
            admin_user=admin_user,
            student_user=student_user,
            assign_user_to_tenant=assign_user_to_tenant,
        )

        other_tenant = Tenant.objects.create(
            name="Colegio Scope Externo",
            slug="colegio-scope-externo",
        )
        unscoped_period = AcademicPeriod.objects.create(
            tenant=other_tenant,
            year=2026,
            sequence=2,
            created_by=admin_user,
        )
        Exercise.objects.create(
            tenant=tenant,
            course_subject=course_subject,
            name="Parcial 1",
            order=1,
        )

        response = teacher_client.patch(
            reverse("course-subject-enrollments", kwargs={"pk": course_subject.pk}),
            {
                "enrollment_id": enrollment.id,
                "manual_final_grade": "4.20",
                "academic_period_id": unscoped_period.id,
            },
            format="json",
        )

        enrollment.refresh_from_db()
        assert response.status_code == 404
        assert enrollment.manual_final_grade is None
