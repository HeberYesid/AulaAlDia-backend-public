import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Tenant
from courses.models import AcademicPeriod, SchoolYear


@pytest.mark.django_db
class TestSchoolYearAPI:
    def _assign_admin_to_tenant(self, admin_client, admin_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Colegio A", slug="colegio-a")
        assign_user_to_tenant(admin_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        return tenant

    def _normalize_results(self, response):
        payload = response.data
        if isinstance(payload, dict) and "results" in payload:
            return payload["results"]
        return payload

    def test_admin_can_create_school_year(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        response = admin_client.post(
            reverse("school-year-list"),
            {
                "start_date": "2026-01-15",
                "end_date": "2026-11-30",
                "enrollment_open_date": "2026-02-01",
                "enrollment_close_date": "2026-03-15",
                "evaluation_type": SchoolYear.EvaluationType.TRIMESTER,
                "is_active": False,
            },
            format="json",
        )

        assert response.status_code == 201
        assert (
            SchoolYear.objects.filter(
                tenant=tenant,
                start_date="2026-01-15",
                end_date="2026-11-30",
            ).count()
            == 1
        )

    def test_admin_can_list_school_years(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        SchoolYear.objects.create(
            tenant=tenant,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.SEMESTER,
            created_by=admin_user,
        )

        response = admin_client.get(reverse("school-year-list"))

        assert response.status_code == 200
        results = self._normalize_results(response)
        assert len(results) == 1
        assert results[0]["evaluation_type"] == SchoolYear.EvaluationType.SEMESTER

    def test_student_cannot_create_or_list_school_years(
        self,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio B", slug="colegio-b")
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        list_response = authenticated_client.get(reverse("school-year-list"))
        create_response = authenticated_client.post(
            reverse("school-year-list"),
            {
                "start_date": "2026-01-15",
                "end_date": "2026-11-30",
                "enrollment_open_date": "2026-02-01",
                "enrollment_close_date": "2026-03-15",
                "evaluation_type": SchoolYear.EvaluationType.TRIMESTER,
            },
            format="json",
        )

        assert list_response.status_code == 403
        assert create_response.status_code == 403

    def test_admin_list_requires_active_tenant(self, admin_client, admin_user):
        response = admin_client.get(reverse("school-year-list"))

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))

    def test_create_active_year_deactivates_previous_active(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        current_year = timezone.localdate().year
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )

        first_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date=f"{current_year - 1}-01-01",
            end_date=f"{current_year - 1}-12-31",
            enrollment_open_date=f"{current_year - 1}-01-10",
            enrollment_close_date=f"{current_year - 1}-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=True,
            created_by=admin_user,
        )

        response = admin_client.post(
            reverse("school-year-list"),
            {
                "start_date": f"{current_year}-01-01",
                "end_date": f"{current_year}-12-31",
                "enrollment_open_date": f"{current_year}-01-05",
                "enrollment_close_date": f"{current_year}-02-05",
                "evaluation_type": SchoolYear.EvaluationType.CYCLES,
                "is_active": True,
            },
            format="json",
        )

        assert response.status_code == 201
        first_year.refresh_from_db()
        assert first_year.is_active is False
        assert SchoolYear.objects.filter(tenant=tenant, is_active=True).count() == 1

    def test_activate_and_deactivate_actions(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        current_year = timezone.localdate().year
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        previous_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date=f"{current_year - 1}-01-01",
            end_date=f"{current_year - 1}-12-31",
            enrollment_open_date=f"{current_year - 1}-01-10",
            enrollment_close_date=f"{current_year - 1}-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=True,
            created_by=admin_user,
        )
        current_year_school = SchoolYear.objects.create(
            tenant=tenant,
            start_date=f"{current_year}-01-01",
            end_date=f"{current_year}-12-31",
            enrollment_open_date=f"{current_year}-01-10",
            enrollment_close_date=f"{current_year}-02-10",
            evaluation_type=SchoolYear.EvaluationType.SEMESTER,
            is_active=False,
            created_by=admin_user,
        )
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=current_year,
            period_number=1,
            is_closed=False,
            created_by=admin_user,
        )

        activate_response = admin_client.post(
            reverse("school-year-activate", kwargs={"pk": current_year_school.pk})
        )

        assert activate_response.status_code == 200
        previous_year.refresh_from_db()
        current_year_school.refresh_from_db()
        assert previous_year.is_active is False
        assert current_year_school.is_active is True

        deactivate_response = admin_client.post(
            reverse("school-year-deactivate", kwargs={"pk": current_year_school.pk})
        )
        assert deactivate_response.status_code == 200

        current_year_school.refresh_from_db()
        period.refresh_from_db()
        assert current_year_school.is_active is False
        assert period.is_closed is True
        assert period.closed_at is not None

    def test_patch_deactivate_closes_open_periods_when_no_active_year_remains(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        current_year = timezone.localdate().year
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        school_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date=f"{current_year}-01-01",
            end_date=f"{current_year}-12-31",
            enrollment_open_date=f"{current_year}-01-10",
            enrollment_close_date=f"{current_year}-02-10",
            evaluation_type=SchoolYear.EvaluationType.SEMESTER,
            is_active=True,
            created_by=admin_user,
        )
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=current_year,
            period_number=1,
            is_closed=False,
            created_by=admin_user,
        )

        response = admin_client.patch(
            reverse("school-year-detail", kwargs={"pk": school_year.pk}),
            {"is_active": False},
            format="json",
        )

        assert response.status_code == 200
        school_year.refresh_from_db()
        period.refresh_from_db()
        assert school_year.is_active is False
        assert period.is_closed is True
        assert period.closed_at is not None

    def test_rejects_creating_active_school_year_outside_current_year(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        current_year = timezone.localdate().year
        self._assign_admin_to_tenant(admin_client, admin_user, assign_user_to_tenant)

        response = admin_client.post(
            reverse("school-year-list"),
            {
                "start_date": f"{current_year + 4}-01-01",
                "end_date": f"{current_year + 4}-12-31",
                "enrollment_open_date": f"{current_year + 4}-01-10",
                "enrollment_close_date": f"{current_year + 4}-02-10",
                "evaluation_type": SchoolYear.EvaluationType.TRIMESTER,
                "is_active": True,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "is_active" in response.data

    def test_rejects_activate_action_for_school_year_outside_current_year(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        current_year = timezone.localdate().year
        tenant = self._assign_admin_to_tenant(
            admin_client,
            admin_user,
            assign_user_to_tenant,
        )
        future_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date=f"{current_year + 3}-01-01",
            end_date=f"{current_year + 3}-12-31",
            enrollment_open_date=f"{current_year + 3}-01-10",
            enrollment_close_date=f"{current_year + 3}-02-10",
            evaluation_type=SchoolYear.EvaluationType.SEMESTER,
            is_active=False,
            created_by=admin_user,
        )

        response = admin_client.post(
            reverse("school-year-activate", kwargs={"pk": future_year.pk})
        )

        assert response.status_code == 400
        assert "año actual" in str(response.data.get("detail", "")).lower()

    def test_deactivation_impact_shows_warning_when_no_active_year_remains(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        active_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=True,
            created_by=admin_user,
        )

        response = admin_client.get(
            reverse("school-year-deactivation-impact", kwargs={"pk": active_year.pk})
        )

        assert response.status_code == 200
        assert response.data["school_year"]["id"] == active_year.id
        impact = response.data["impact"]
        assert impact["active_school_years_before"] == 1
        assert impact["active_school_years_after"] == 0
        assert impact["will_have_active_school_year_after"] is False
        assert "warnings" in response.data
        assert any("sin año escolar activo" in warning for warning in response.data["warnings"])

    def test_tenant_isolation_for_school_year_list(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant_a = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        tenant_b = Tenant.objects.create(name="Colegio C", slug="colegio-c")

        school_year_a = SchoolYear.objects.create(
            tenant=tenant_a,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            created_by=admin_user,
        )
        SchoolYear.objects.create(
            tenant=tenant_b,
            start_date="2028-01-01",
            end_date="2028-12-31",
            enrollment_open_date="2028-01-10",
            enrollment_close_date="2028-02-10",
            evaluation_type=SchoolYear.EvaluationType.CYCLES,
            created_by=admin_user,
        )

        response = admin_client.get(reverse("school-year-list"))

        assert response.status_code == 200
        results = self._normalize_results(response)
        assert len(results) == 1
        assert results[0]["id"] == school_year_a.id

    def test_rejects_overlapping_date_range(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        tenant = self._assign_admin_to_tenant(
            admin_client, admin_user, assign_user_to_tenant
        )
        SchoolYear.objects.create(
            tenant=tenant,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            created_by=admin_user,
        )

        response = admin_client.post(
            reverse("school-year-list"),
            {
                "start_date": "2026-11-01",
                "end_date": "2027-10-31",
                "enrollment_open_date": "2026-11-10",
                "enrollment_close_date": "2026-12-10",
                "evaluation_type": SchoolYear.EvaluationType.SEMESTER,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "solapa" in response.data["start_date"][0]

    def test_rejects_invalid_enrollment_window(
        self, admin_client, admin_user, assign_user_to_tenant
    ):
        self._assign_admin_to_tenant(admin_client, admin_user, assign_user_to_tenant)

        response = admin_client.post(
            reverse("school-year-list"),
            {
                "start_date": "2026-01-01",
                "end_date": "2026-12-31",
                "enrollment_open_date": "2026-06-10",
                "enrollment_close_date": "2026-05-10",
                "evaluation_type": SchoolYear.EvaluationType.TRIMESTER,
            },
            format="json",
        )

        assert response.status_code == 400
        assert "enrollment_close_date" in response.data

    def test_active_school_year_status_returns_active_payload(
        self,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Estado", slug="colegio-estado")
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        school_year = SchoolYear.objects.create(
            tenant=tenant,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=True,
            created_by=student_user,
        )

        response = authenticated_client.get(reverse("active-school-year-status"))

        assert response.status_code == 200
        assert response.data["has_active_school_year"] is True
        assert response.data["school_year"]["id"] == school_year.id

    def test_active_school_year_status_returns_false_without_active_year(
        self,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Estado 2", slug="colegio-estado-2")
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        SchoolYear.objects.create(
            tenant=tenant,
            start_date="2026-01-01",
            end_date="2026-12-31",
            enrollment_open_date="2026-01-10",
            enrollment_close_date="2026-02-10",
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=False,
            created_by=student_user,
        )

        response = authenticated_client.get(reverse("active-school-year-status"))

        assert response.status_code == 200
        assert response.data["has_active_school_year"] is False
        assert response.data["school_year"] is None
