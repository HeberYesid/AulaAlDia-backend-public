import pytest
from django.urls import reverse

from accounts.models import Tenant
from courses.models import SchoolYear
from courses.models_curriculum import CourseSection, GradeLevel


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
