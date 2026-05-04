import pytest
from datetime import timedelta, timezone as dt_timezone, datetime, date
from zoneinfo import ZoneInfo
from django.test import override_settings
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from accounts.models import Tenant, TenantOperationAudit
from courses.models import TeacherAttendanceShift


def _set_attendance_service_now(monkeypatch, when):
    monkeypatch.setattr("courses.services_attendance.timezone.now", lambda: when)


@pytest.mark.django_db
class TestTeacherAttendanceModel:
    def test_prevents_second_open_shift_for_same_teacher_and_tenant(
        self,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Turnos", slug="colegio-turnos")
        assign_user_to_tenant(teacher_user, tenant)

        TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )

        with pytest.raises(IntegrityError):
            TeacherAttendanceShift.objects.create(
                tenant=tenant,
                teacher=teacher_user,
                check_in_at=timezone.now(),
                working_date=timezone.localdate(),
            )

    def test_check_out_cannot_be_before_check_in(
        self,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Tiempo", slug="colegio-tiempo")
        assign_user_to_tenant(teacher_user, tenant)
        now = timezone.now()

        with pytest.raises(IntegrityError):
            TeacherAttendanceShift.objects.create(
                tenant=tenant,
                teacher=teacher_user,
                check_in_at=now,
                check_out_at=now - timedelta(hours=1),
                working_date=timezone.localdate(now),
            )

    def test_same_teacher_can_have_open_shift_in_other_tenant(
        self,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Colegio A", slug="colegio-a-att")
        tenant_b = Tenant.objects.create(name="Colegio B", slug="colegio-b-att")
        assign_user_to_tenant(teacher_user, tenant_a)

        shift_a = TeacherAttendanceShift.objects.create(
            tenant=tenant_a,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )
        shift_b = TeacherAttendanceShift.objects.create(
            tenant=tenant_b,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )

        assert shift_a.pk is not None
        assert shift_b.pk is not None


@pytest.mark.django_db
class TestTeacherAttendanceApi:
    def test_teacher_can_check_in_and_current_reflects_open_shift(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        _set_attendance_service_now(
            monkeypatch,
            datetime(2026, 4, 6, 14, 0, tzinfo=dt_timezone.utc),
        )
        tenant = Tenant.objects.create(name="Colegio API In", slug="colegio-api-in")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        check_in_response = api_client.post(
            reverse("teacher-attendance-check-in"), {}, format="json"
        )
        assert check_in_response.status_code == 201
        assert check_in_response.data["result"] == "created"

        current_response = api_client.get(reverse("teacher-attendance-current"))
        assert current_response.status_code == 200
        assert current_response.data["has_open_shift"] is True
        assert current_response.data["shift"]["teacher"]["id"] == teacher_user.id

    def test_duplicate_check_in_is_idempotent(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        _set_attendance_service_now(
            monkeypatch,
            datetime(2026, 4, 6, 14, 0, tzinfo=dt_timezone.utc),
        )
        tenant = Tenant.objects.create(name="Colegio API Retry", slug="colegio-api-retry")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        first = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")
        second = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")

        assert first.status_code == 201
        assert second.status_code == 200
        assert second.data["result"] == "already_open"
        assert second.data["idempotent"] is True
        assert (
            TeacherAttendanceShift.objects.filter(
                tenant=tenant,
                teacher=teacher_user,
                check_out_at__isnull=True,
            ).count()
            == 1
        )

    def test_check_out_is_idempotent_when_no_open_shift(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        _set_attendance_service_now(
            monkeypatch,
            datetime(2026, 4, 6, 14, 0, tzinfo=dt_timezone.utc),
        )
        tenant = Tenant.objects.create(name="Colegio API Out", slug="colegio-api-out")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")
        closed = api_client.post(reverse("teacher-attendance-check-out"), {}, format="json")
        retry = api_client.post(reverse("teacher-attendance-check-out"), {}, format="json")

        assert closed.status_code == 200
        assert closed.data["result"] == "closed"
        assert retry.status_code == 200
        assert retry.data["result"] == "already_closed"
        assert retry.data["idempotent"] is True

    def test_admin_can_list_and_filter_by_teacher_status_and_date(
        self,
        api_client,
        admin_user,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio API Admin", slug="colegio-api-admin")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)

        teacher_two = create_user(
            email="teacher2@example.com",
            username="teacher2@example.com",
            role="TEACHER",
        )
        assign_user_to_tenant(teacher_two, tenant)

        today = timezone.localdate()
        open_shift = TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=today,
        )
        TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=teacher_two,
            check_in_at=timezone.now() - timedelta(hours=3),
            check_out_at=timezone.now() - timedelta(hours=1),
            working_date=today,
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = api_client.get(
            reverse("teacher-attendance-list"),
            {
                "teacher_id": teacher_user.id,
                "status": "open",
                "date_from": str(today),
                "date_to": str(today),
            },
        )

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["id"] == open_shift.id

    def test_cross_tenant_logs_are_isolated_for_admin(
        self,
        api_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Colegio A API", slug="colegio-a-api-att")
        tenant_b = Tenant.objects.create(name="Colegio B API", slug="colegio-b-api-att")
        assign_user_to_tenant(admin_user, tenant_a)
        assign_user_to_tenant(teacher_user, tenant_a)

        TeacherAttendanceShift.objects.create(
            tenant=tenant_a,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )
        TeacherAttendanceShift.objects.create(
            tenant=tenant_b,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant_a.public_id))
        response = api_client.get(reverse("teacher-attendance-list"))

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["tenant"] == str(tenant_a.public_id)

    def test_admin_can_retrieve_detail_for_own_tenant_shift(
        self,
        api_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Detail", slug="colegio-detail-att")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)

        shift = TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = api_client.get(reverse("teacher-attendance-detail", kwargs={"pk": shift.id}))

        assert response.status_code == 200
        assert response.data["id"] == shift.id
        assert response.data["teacher"]["id"] == teacher_user.id

    def test_cross_tenant_id_tampering_on_retrieve_returns_not_found(
        self,
        api_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Colegio A Det", slug="colegio-a-det")
        tenant_b = Tenant.objects.create(name="Colegio B Det", slug="colegio-b-det")
        assign_user_to_tenant(admin_user, tenant_a)
        assign_user_to_tenant(teacher_user, tenant_a)

        foreign_shift = TeacherAttendanceShift.objects.create(
            tenant=tenant_b,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            working_date=timezone.localdate(),
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant_a.public_id))

        response = api_client.get(
            reverse("teacher-attendance-detail", kwargs={"pk": foreign_shift.id})
        )

        assert response.status_code == 404

    def test_non_authorized_roles_are_denied(
        self,
        api_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio API Roles", slug="colegio-api-roles")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=student_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        check_in_response = api_client.post(
            reverse("teacher-attendance-check-in"), {}, format="json"
        )
        list_response = api_client.get(reverse("teacher-attendance-list"))
        my_history_response = api_client.get(reverse("teacher-attendance-my-history"))

        assert check_in_response.status_code == 403
        assert list_response.status_code == 403
        assert my_history_response.status_code == 403

    def test_teacher_can_access_only_own_history(
        self,
        api_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio History", slug="colegio-history")
        assign_user_to_tenant(teacher_user, tenant)

        other_teacher = create_user(
            email="teacher-history-2@example.com",
            username="teacher-history-2@example.com",
            role="TEACHER",
        )
        assign_user_to_tenant(other_teacher, tenant)

        own_shift = TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            check_in_at=timezone.now(),
            check_out_at=timezone.now() + timedelta(hours=6),
            working_date=timezone.localdate(),
        )
        TeacherAttendanceShift.objects.create(
            tenant=tenant,
            teacher=other_teacher,
            check_in_at=timezone.now(),
            check_out_at=timezone.now() + timedelta(hours=6),
            working_date=timezone.localdate(),
        )

        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = api_client.get(reverse("teacher-attendance-my-history"))

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["id"] == own_shift.id
        assert response.data[0]["teacher"]["id"] == teacher_user.id

    def test_admin_cannot_access_teacher_my_history_action(
        self,
        api_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Admin Deny", slug="colegio-admin-deny")
        assign_user_to_tenant(admin_user, tenant)
        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = api_client.get(reverse("teacher-attendance-my-history"))

        assert response.status_code == 403

    def test_successful_check_in_and_out_generate_audit_logs(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        _set_attendance_service_now(
            monkeypatch,
            datetime(2026, 4, 6, 14, 0, tzinfo=dt_timezone.utc),
        )
        tenant = Tenant.objects.create(name="Colegio API Audit", slug="colegio-api-audit")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        check_in = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")
        check_out = api_client.post(reverse("teacher-attendance-check-out"), {}, format="json")

        assert check_in.status_code == 201
        assert check_out.status_code == 200

        check_in_audit = TenantOperationAudit.objects.get(
            tenant=tenant,
            action="TEACHER_ATTENDANCE_CHECKED_IN",
        )
        check_out_audit = TenantOperationAudit.objects.get(
            tenant=tenant,
            action="TEACHER_ATTENDANCE_CHECKED_OUT",
        )

        assert check_in_audit.actor_id == teacher_user.id
        assert check_out_audit.actor_id == teacher_user.id
        assert check_in_audit.actor_email == teacher_user.email
        assert check_out_audit.actor_email == teacher_user.email
        assert check_in_audit.created_at is not None
        assert check_out_audit.created_at is not None
        assert check_in_audit.created_at <= check_out_audit.created_at

        for audit in [check_in_audit, check_out_audit]:
            assert isinstance(audit.metadata, dict)
            assert "payload" in audit.metadata
            assert "query" in audit.metadata
            assert "route_kwargs" in audit.metadata
            assert isinstance(audit.metadata["payload"], dict)
            assert isinstance(audit.metadata["query"], dict)
            assert isinstance(audit.metadata["route_kwargs"], dict)


@pytest.mark.django_db
class TestTeacherAttendanceTimezoneSemantics:
    @override_settings(USE_TZ=True, TIME_ZONE="America/Bogota")
    def test_check_in_computes_working_date_from_local_timezone(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        tenant = Tenant.objects.create(name="Colegio TZ", slug="colegio-tz")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        fixed_now_utc = datetime(2026, 4, 7, 2, 30, tzinfo=dt_timezone.utc)
        monkeypatch.setattr("courses.services_attendance.timezone.now", lambda: fixed_now_utc)

        response = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")

        assert response.status_code == 201
        assert response.data["shift"]["working_date"] == str(date(2026, 4, 6))


@pytest.mark.django_db
class TestTeacherAttendanceWorkingDayRules:
    @override_settings(USE_TZ=True, TIME_ZONE="America/Bogota")
    def test_check_in_is_rejected_on_non_working_day(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        tenant = Tenant.objects.create(name="Colegio Weekend", slug="colegio-weekend")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        sunday_utc = datetime(2026, 4, 5, 15, 0, tzinfo=dt_timezone.utc)
        monkeypatch.setattr("courses.services_attendance.timezone.now", lambda: sunday_utc)

        response = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")

        assert response.status_code == 200
        assert response.data["result"] == "non_working_day"
        assert response.data["idempotent"] is True
        assert response.data["shift"] is None

    @override_settings(USE_TZ=True, TIME_ZONE="America/Bogota")
    def test_teacher_can_only_mark_one_shift_per_working_day(
        self,
        api_client,
        teacher_user,
        assign_user_to_tenant,
        monkeypatch,
    ):
        tenant = Tenant.objects.create(name="Colegio Daily Limit", slug="colegio-daily-limit")
        assign_user_to_tenant(teacher_user, tenant)
        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        bogota = ZoneInfo("America/Bogota")
        morning_local = datetime(2026, 4, 6, 8, 0, tzinfo=bogota)
        afternoon_local = datetime(2026, 4, 6, 15, 0, tzinfo=bogota)

        monkeypatch.setattr(
            "courses.services_attendance.timezone.now",
            lambda: morning_local.astimezone(dt_timezone.utc),
        )
        first_check_in = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")
        check_out = api_client.post(reverse("teacher-attendance-check-out"), {}, format="json")

        monkeypatch.setattr(
            "courses.services_attendance.timezone.now",
            lambda: afternoon_local.astimezone(dt_timezone.utc),
        )
        second_check_in = api_client.post(reverse("teacher-attendance-check-in"), {}, format="json")

        assert first_check_in.status_code == 201
        assert first_check_in.data["result"] == "created"
        assert check_out.status_code == 200
        assert check_out.data["result"] == "closed"
        assert second_check_in.status_code == 200
        assert second_check_in.data["result"] == "already_marked_today"
        assert second_check_in.data["idempotent"] is True
        assert second_check_in.data["shift"] is not None

        assert (
            TeacherAttendanceShift.objects.filter(
                tenant=tenant,
                teacher=teacher_user,
                working_date=date(2026, 4, 6),
            ).count()
            == 1
        )
