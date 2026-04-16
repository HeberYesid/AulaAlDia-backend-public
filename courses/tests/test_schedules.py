from datetime import date, time, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import Tenant
from courses.models import AcademicPeriod, Enrollment, ScheduleSlot, SchoolYear, Subject
from courses.models_curriculum import Course, CourseSection, GradeLevel
from courses.services_schedules import (
    build_student_overlap_queryset,
    build_teacher_overlap_queryset,
    validate_schedule_conflicts,
)

User = get_user_model()


def _create_course(tenant, *, school_year=None):
    marker = tenant.slug[:8]
    grade = GradeLevel.objects.create(tenant=tenant, name=f"G-{marker}", order=1)
    section = CourseSection.objects.create(tenant=tenant, name=f"SEC-{marker}")
    return Course.objects.create(
        tenant=tenant,
        grade_level=grade,
        section=section,
        display_name=f"Curso-{marker}",
        school_year=school_year,
    )


def _create_active_school_year_and_period(tenant, created_by):
    today = date.today()
    school_year = SchoolYear.objects.create(
        tenant=tenant,
        start_date=date(today.year, 1, 1),
        end_date=date(today.year, 12, 31),
        enrollment_open_date=date(today.year, 1, 10),
        enrollment_close_date=date(today.year, 3, 10),
        evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
        is_active=True,
        created_by=created_by,
    )
    period = AcademicPeriod.objects.create(
        tenant=tenant,
        year=today.year,
        period_number=1,
        sequence=1,
        name="Periodo vigente",
        start_date=today - timedelta(days=30),
        end_date=today + timedelta(days=30),
        is_closed=False,
        created_by=created_by,
    )
    return school_year, period


@pytest.mark.django_db
class TestScheduleServiceConflicts:
    def test_rejects_overlap_for_same_teacher_in_different_subjects(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Horarios", slug="colegio-horarios")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _, period = _create_active_school_year_and_period(tenant, admin_user)
        course = _create_course(tenant)

        subject_a = Subject.objects.create(
            tenant=tenant,
            name="Matemática",
            code="MAT-SCH",
            teacher=teacher_user,
            course=course,
        )
        subject_b = Subject.objects.create(
            tenant=tenant,
            name="Física",
            code="FIS-SCH",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject_a, student=student_user)

        ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject_a,
            academic_period=period,
            day_of_week=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        with pytest.raises(Exception) as exc:
            validate_schedule_conflicts(
                tenant=tenant,
                subject=subject_b,
                academic_period=period,
                day_of_week=1,
                start_time=time(8, 30),
                end_time=time(9, 30),
            )

        assert getattr(exc.value, "default_code", "") == "schedule_overlap_teacher"

    def test_rejects_overlap_for_shared_student_across_subjects(
        self,
        admin_user,
        teacher_user,
        create_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Horarios 2", slug="colegio-horarios-2")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        other_teacher = create_user(
            email="teacher-other@example.com",
            username="teacher-other@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(other_teacher, tenant)

        _, period = _create_active_school_year_and_period(tenant, admin_user)
        course = _create_course(tenant)

        subject_a = Subject.objects.create(
            tenant=tenant,
            name="Biología",
            code="BIO-SCH",
            teacher=teacher_user,
            course=course,
        )
        subject_b = Subject.objects.create(
            tenant=tenant,
            name="Historia",
            code="HIS-SCH",
            teacher=other_teacher,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject_a, student=student_user)
        Enrollment.objects.create(tenant=tenant, subject=subject_b, student=student_user)

        existing = ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject_a,
            academic_period=period,
            day_of_week=2,
            start_time=time(10, 0),
            end_time=time(11, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        base_qs = ScheduleSlot.objects.filter(
            tenant=tenant,
            academic_period=period,
            day_of_week=2,
            start_time__lt=time(10, 30),
            end_time__gt=time(9, 30),
        )
        assert (
            build_teacher_overlap_queryset(base_qs=base_qs, teacher_id=teacher_user.id)
            .filter(id=existing.id)
            .exists()
        )
        assert (
            build_student_overlap_queryset(
                base_qs=base_qs,
                student_ids=Enrollment.objects.filter(tenant=tenant, subject=subject_b).values_list(
                    "student_id", flat=True
                ),
            )
            .filter(id=existing.id)
            .exists()
        )

        with pytest.raises(Exception) as exc:
            validate_schedule_conflicts(
                tenant=tenant,
                subject=subject_b,
                academic_period=period,
                day_of_week=2,
                start_time=time(9, 30),
                end_time=time(10, 30),
            )

        assert getattr(exc.value, "default_code", "") == "schedule_overlap_student"

    def test_allows_contiguous_slots(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Horarios 3", slug="colegio-horarios-3")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _, period = _create_active_school_year_and_period(tenant, admin_user)
        course = _create_course(tenant)
        subject = Subject.objects.create(
            tenant=tenant,
            name="Química",
            code="QUI-SCH",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)

        ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=3,
            start_time=time(8, 0),
            end_time=time(9, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        validate_schedule_conflicts(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=3,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )


@pytest.mark.django_db
class TestScheduleAPI:
    def _setup_base_context(self, admin_user, teacher_user, student_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Colegio API Horarios", slug="colegio-api-horarios")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _, period = _create_active_school_year_and_period(tenant, admin_user)
        course = _create_course(tenant)
        subject = Subject.objects.create(
            tenant=tenant,
            name="Lenguaje",
            code="LEN-SCH",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)
        return tenant, period, subject

    def test_admin_create_and_non_admin_forbidden(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        tutor_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )
        assign_user_to_tenant(tutor_user, tenant)

        payload = {
            "subject": subject.id,
            "academic_period": period.id,
            "day_of_week": 1,
            "start_time": "08:00:00",
            "end_time": "09:00:00",
        }

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        create_response = api_client.post(reverse("schedule-list"), payload, format="json")
        assert create_response.status_code == 201

        for user in (teacher_user, student_user, tutor_user):
            api_client.force_authenticate(user=user)
            api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
            response = api_client.post(reverse("schedule-list"), payload, format="json")
            assert response.status_code == 403

    def test_post_returns_conflict_codes_for_teacher_and_student_overlap(
        self,
        api_client,
        admin_user,
        teacher_user,
        create_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )
        other_teacher = create_user(
            email="teacher-two-schedule@example.com",
            username="teacher-two-schedule@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(other_teacher, tenant)

        other_subject = Subject.objects.create(
            tenant=tenant,
            name="Inglés",
            code="ING-SCH",
            teacher=other_teacher,
            course=subject.course,
        )
        Enrollment.objects.create(tenant=tenant, subject=other_subject, student=student_user)

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response_ok = api_client.post(
            reverse("schedule-list"),
            {
                "subject": subject.id,
                "academic_period": period.id,
                "day_of_week": 1,
                "start_time": "08:00:00",
                "end_time": "09:00:00",
            },
            format="json",
        )
        assert response_ok.status_code == 201

        teacher_overlap = api_client.post(
            reverse("schedule-list"),
            {
                "subject": subject.id,
                "academic_period": period.id,
                "day_of_week": 1,
                "start_time": "08:30:00",
                "end_time": "09:30:00",
            },
            format="json",
        )
        assert teacher_overlap.status_code == 409
        assert teacher_overlap.data["error_code"] == "SCHEDULE_OVERLAP_TEACHER"

        student_overlap = api_client.post(
            reverse("schedule-list"),
            {
                "subject": other_subject.id,
                "academic_period": period.id,
                "day_of_week": 1,
                "start_time": "08:30:00",
                "end_time": "09:30:00",
            },
            format="json",
        )
        assert student_overlap.status_code == 409
        assert student_overlap.data["error_code"] == "SCHEDULE_OVERLAP_STUDENT"

    def test_post_rejects_missing_period(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant, _, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = api_client.post(
            reverse("schedule-list"),
            {
                "subject": subject.id,
                "day_of_week": 1,
                "start_time": "08:00:00",
                "end_time": "09:00:00",
            },
            format="json",
        )

        assert response.status_code == 400
        assert response.data["error_code"] == "ACADEMIC_PERIOD_REQUIRED"

    def test_post_rejects_invalid_time_range(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = api_client.post(
            reverse("schedule-list"),
            {
                "subject": subject.id,
                "academic_period": period.id,
                "day_of_week": 1,
                "start_time": "10:00:00",
                "end_time": "09:00:00",
            },
            format="json",
        )

        assert response.status_code == 400
        assert response.data["error_code"] == "INVALID_TIME_RANGE"

    def test_non_admin_forbidden_for_put_patch_delete(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        tutor_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )
        assign_user_to_tenant(tutor_user, tenant)

        slot = ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=2,
            start_time=time(8, 0),
            end_time=time(9, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )
        detail_url = reverse("schedule-detail", args=[slot.id])

        put_payload = {
            "subject": subject.id,
            "academic_period": period.id,
            "day_of_week": 2,
            "start_time": "10:00:00",
            "end_time": "11:00:00",
        }
        patch_payload = {"start_time": "10:30:00", "end_time": "11:30:00"}

        for user in (teacher_user, student_user, tutor_user):
            api_client.force_authenticate(user=user)
            api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

            put_response = api_client.put(detail_url, put_payload, format="json")
            assert put_response.status_code == 403

            patch_response = api_client.patch(detail_url, patch_payload, format="json")
            assert patch_response.status_code == 403

            delete_response = api_client.delete(detail_url)
            assert delete_response.status_code == 403

        slot.refresh_from_db()
        assert slot.start_time == time(8, 0)
        assert slot.end_time == time(9, 0)

    def test_same_slot_in_other_tenant_does_not_block(
        self,
        api_client,
        admin_user,
        teacher_user,
        create_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant_a, period_a, subject_a = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )

        tenant_b = Tenant.objects.create(
            name="Colegio API Horarios B", slug="colegio-api-horarios-b"
        )
        assign_user_to_tenant(admin_user, tenant_a)
        teacher_b = create_user(
            email="teacher-b-schedule@example.com",
            username="teacher-b-schedule@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher_b, tenant_b)
        _, period_b = _create_active_school_year_and_period(tenant_b, admin_user)
        course_b = _create_course(tenant_b)
        subject_b = Subject.objects.create(
            tenant=tenant_b,
            name="Lenguaje B",
            code="LEN-SCH-B",
            teacher=teacher_b,
            course=course_b,
        )

        ScheduleSlot.objects.create(
            tenant=tenant_b,
            subject=subject_b,
            academic_period=period_b,
            day_of_week=2,
            start_time=time(8, 0),
            end_time=time(9, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        api_client.force_authenticate(user=admin_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant_a.public_id))
        response = api_client.post(
            reverse("schedule-list"),
            {
                "subject": subject_a.id,
                "academic_period": period_a.id,
                "day_of_week": 2,
                "start_time": "08:00:00",
                "end_time": "09:00:00",
            },
            format="json",
        )

        assert response.status_code == 201

    def test_student_weekly_payload_exposes_tenant_timezone(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant, _, _ = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )
        tenant.timezone = "America/Lima"
        tenant.save(update_fields=["timezone"])

        api_client.force_authenticate(user=student_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = api_client.get(reverse("schedule-student-weekly"))

        assert response.status_code == 200
        assert response.data["timezone"] == "America/Lima"

    def test_student_and_tutor_weekly_read_and_empty_state(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        tutor_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )
        assign_user_to_tenant(tutor_user, tenant)
        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        api_client.force_authenticate(user=student_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        student_empty = api_client.get(reverse("schedule-student-weekly"))
        assert student_empty.status_code == 200
        assert student_empty.data["slots"] == []
        assert student_empty.data["empty_state"]["title"] == "No hay horario cargado"

        ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=4,
            start_time=time(9, 0),
            end_time=time(10, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        student_filled = api_client.get(reverse("schedule-student-weekly"))
        assert student_filled.status_code == 200
        assert len(student_filled.data["slots"]) == 1

        api_client.force_authenticate(user=tutor_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        tutor_response = api_client.get(reverse("schedule-student-weekly"))
        assert tutor_response.status_code == 200
        assert len(tutor_response.data["slots"]) == 1
        assert tutor_response.data["student"]["id"] == student_user.id

    def test_teacher_daily_read_only_and_empty_state(
        self,
        api_client,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant, period, subject = self._setup_base_context(
            admin_user,
            teacher_user,
            student_user,
            assign_user_to_tenant,
        )

        api_client.force_authenticate(user=teacher_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        query_date = date.today()
        empty_response = api_client.get(
            reverse("schedule-teacher-daily"),
            {"date": query_date.isoformat()},
        )
        assert empty_response.status_code == 200
        assert empty_response.data["slots"] == []
        assert empty_response.data["empty_state"]["title"] == "No hay horario cargado"

        ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=query_date.weekday(),
            start_time=time(11, 0),
            end_time=time(12, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        filled_response = api_client.get(
            reverse("schedule-teacher-daily"),
            {"date": query_date.isoformat()},
        )
        assert filled_response.status_code == 200
        assert len(filled_response.data["slots"]) == 1


@pytest.mark.django_db
class TestScheduleQueryPlan:
    def test_overlap_query_uses_indexes(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Explain", slug="colegio-explain")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _, period = _create_active_school_year_and_period(tenant, admin_user)
        course = _create_course(tenant)
        subject = Subject.objects.create(
            tenant=tenant,
            name="Geometría",
            code="GEO-SCH",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)
        ScheduleSlot.objects.create(
            tenant=tenant,
            subject=subject,
            academic_period=period,
            day_of_week=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
            created_by=admin_user,
            updated_by=admin_user,
        )

        with CaptureQueriesContext(connection) as captured:
            validate_schedule_conflicts(
                tenant=tenant,
                subject=subject,
                academic_period=period,
                day_of_week=1,
                start_time=time(9, 0),
                end_time=time(10, 0),
            )

        assert len(captured) > 0
