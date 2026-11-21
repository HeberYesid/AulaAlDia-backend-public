import pytest
import uuid
from datetime import date, timedelta
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from accounts.models import Tenant
from courses.models import (
    Subject,
    Enrollment,
    Exercise,
    CalendarEvent,
    Announcement,
    Absence,
    AcademicPeriod,
    StudentExerciseResult,
    SchoolYear,
)
from courses.models_curriculum import GradeLevel, CourseSection, Course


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


def _create_course_for_tenant(tenant, *, school_year=None):
    marker = uuid.uuid4().hex[:6]
    grade_level = GradeLevel.objects.create(
        tenant=tenant,
        name=f"Grado-{marker}",
        order=1,
    )
    section = CourseSection.objects.create(
        tenant=tenant,
        name=f"S-{marker}",
    )
    return Course.objects.create(
        tenant=tenant,
        grade_level=grade_level,
        section=section,
        display_name=f"Curso-{marker}",
        school_year=school_year,
    )


@pytest.mark.django_db
class TestSubjectAPI:
    """Tests for Subject API endpoints"""

    def test_list_subjects_as_student(
        self,
        authenticated_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        """Test listing subjects as student"""
        tenant = Tenant.objects.create(name="Colegio Subjects", slug="colegio-subjects")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        s1 = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        s2 = Subject.objects.create(
            tenant=tenant,
            name="Physics",
            code="PHY101",
            teacher=teacher_user,
        )

        # Enroll student in both
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=s1)
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=s2)

        url = reverse("subject-list")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        # Student has the 2 subjects created in this test.
        assert len(response.data) == 2

    def test_list_subjects_unauthenticated(self, api_client, teacher_user):
        """Test listing subjects without authentication"""
        Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        url = reverse("subject-list")
        response = api_client.get(url)

        assert response.status_code == 401

    def test_list_subjects_as_teacher_without_active_tenant_returns_403(
        self, teacher_client, teacher_user
    ):
        """Teachers must have an active tenant context to list subjects."""
        Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        url = reverse("subject-list")
        response = teacher_client.get(url)

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))

    def test_create_subject_as_teacher_is_forbidden(self, teacher_client, teacher_user):
        """Teachers cannot create subjects."""
        url = reverse("subject-list")
        data = {
            "name": "Chemistry",
            "teacher_id": teacher_user.id,
            "description": "Basic Chemistry",
        }
        response = teacher_client.post(url, data, format="json")

        assert response.status_code == 403

    def test_create_subject_as_admin(
        self, admin_client, admin_user, teacher_user, assign_user_to_tenant
    ):
        """Admins can create subjects and assign a teacher."""
        tenant = Tenant.objects.create(name="Colegio Admin", slug="colegio-admin")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        active_school_year = _create_active_school_year(tenant, admin_user)
        course = _create_course_for_tenant(tenant, school_year=active_school_year)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("subject-list")
        data = {
            "name": "Chemistry",
            "teacher_id": teacher_user.id,
            "course_id": course.id,
            "description": "Basic Chemistry",
        }
        response = admin_client.post(url, data, format="json")

        assert response.status_code == 201
        subject = Subject.objects.get(name="Chemistry")
        assert subject.code == Subject.build_internal_code(subject.id)
        assert subject.teacher == teacher_user

    def test_create_subject_rejects_similar_name(
        self,
        admin_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio API", slug="colegio-api")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        active_school_year = _create_active_school_year(tenant, admin_user)
        course = _create_course_for_tenant(tenant, school_year=active_school_year)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        Subject.objects.create(
            name="Historia",
            tenant=tenant,
            teacher=teacher_user,
            course=course,
        )

        url = reverse("subject-list")
        response = admin_client.post(
            url,
            {"name": "Histora", "teacher_id": teacher_user.id, "course_id": course.id},
            format="json",
        )

        assert response.status_code == 400
        assert "name" in response.data
        assert "Historia" in str(response.data["name"][0])

    def test_create_subject_allows_similar_name_in_other_course(
        self,
        admin_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio API Dup", slug="colegio-api-dup")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        active_school_year = _create_active_school_year(tenant, admin_user)

        course_a = _create_course_for_tenant(tenant, school_year=active_school_year)
        course_b = _create_course_for_tenant(tenant, school_year=active_school_year)

        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        Subject.objects.create(
            name="Historia",
            tenant=tenant,
            teacher=teacher_user,
            course=course_a,
        )

        url = reverse("subject-list")
        response = admin_client.post(
            url,
            {"name": "História", "teacher_id": teacher_user.id, "course_id": course_b.id},
            format="json",
        )

        assert response.status_code == 201

    def test_get_subject_detail(self, authenticated_client, teacher_user):
        """Test getting subject detail"""
        tenant = Tenant.objects.create(name="Colegio Detail", slug="colegio-detail")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Biology",
            code="BIO101",
            teacher=teacher_user,
        )

        authenticated_client.force_authenticate(user=teacher_user)
        url = reverse("subject-detail", kwargs={"pk": subject.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response.data["name"] == "Biology"


@pytest.mark.django_db
class TestCalendarTenantIsolationAPI:
    def test_calendar_list_excludes_events_from_other_tenant(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Calendar A", slug="colegio-calendar-a")
        other_tenant = Tenant.objects.create(name="Colegio Calendar B", slug="colegio-calendar-b")
        assign_user_to_tenant(admin_user, tenant)
        _create_active_school_year(tenant, admin_user)
        _create_active_school_year(other_tenant, admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento propio",
            start_time="2026-03-10T10:00:00Z",
            end_time="2026-03-10T11:00:00Z",
        )
        CalendarEvent.objects.create(
            tenant=other_tenant,
            title="Evento ajeno",
            start_time="2026-03-11T10:00:00Z",
            end_time="2026-03-11T11:00:00Z",
        )

        response = admin_client.get(reverse("calendar-list"))

        assert response.status_code == 200
        titles = {item["title"] for item in response.data}
        assert "Evento propio" in titles
        assert "Evento ajeno" not in titles

    def test_calendar_list_filters_targeted_events_for_student(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Targeted Calendar", slug="colegio-targeted-calendar")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        school_year = _create_active_school_year(tenant, teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        course_a = _create_course_for_tenant(tenant, school_year=school_year)
        course_b = _create_course_for_tenant(tenant, school_year=school_year)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MATH-TARGET",
            teacher=teacher_user,
            course=course_a,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)

        visible_all = CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento institucional",
            start_time="2026-04-10T10:00:00Z",
            end_time="2026-04-10T11:00:00Z",
            target_scope=CalendarEvent.TargetScope.ALL,
        )
        visible_all.target_courses.set([])

        visible_course = CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento curso A",
            start_time="2026-04-11T10:00:00Z",
            end_time="2026-04-11T11:00:00Z",
            target_scope=CalendarEvent.TargetScope.COURSES,
        )
        visible_course.target_courses.set([course_a])

        hidden_course = CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento curso B",
            start_time="2026-04-12T10:00:00Z",
            end_time="2026-04-12T11:00:00Z",
            target_scope=CalendarEvent.TargetScope.COURSES,
        )
        hidden_course.target_courses.set([course_b])

        teacher_only = CalendarEvent.objects.create(
            tenant=tenant,
            title="Solo docentes",
            start_time="2026-04-13T10:00:00Z",
            end_time="2026-04-13T11:00:00Z",
            target_scope=CalendarEvent.TargetScope.ROLES,
            target_roles=["TEACHER"],
        )
        teacher_only.target_courses.set([])

        response = authenticated_client.get(reverse("calendar-list"))

        assert response.status_code == 200
        titles = {item["title"] for item in response.data}
        assert "Evento institucional" in titles
        assert "Evento curso A" in titles
        assert "Evento curso B" not in titles
        assert "Solo docentes" not in titles

    def test_news_feed_orders_items_by_relevant_date(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio News Feed", slug="colegio-news-feed")
        assign_user_to_tenant(admin_user, tenant)
        _create_active_school_year(tenant, admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        announcement = Announcement.objects.create(
            tenant=tenant,
            title="Anuncio base",
            content="Contenido",
            target_scope=Announcement.TargetScope.ALL,
            is_active=True,
        )
        event = CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento futuro",
            start_time=announcement.created_at + timedelta(days=1),
            end_time=announcement.created_at + timedelta(days=1, hours=1),
            target_scope=CalendarEvent.TargetScope.ALL,
        )
        event.target_courses.set([])

        response = admin_client.get(reverse("calendar-news-feed"))

        assert response.status_code == 200
        assert response.data[0]["item_type"] == "EVENT"
        assert response.data[1]["item_type"] == "ANNOUNCEMENT"

    def test_calendar_event_is_deleted_when_tenant_is_deleted(
        self,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Delete", slug="colegio-delete")
        assign_user_to_tenant(admin_user, tenant)

        event = CalendarEvent.objects.create(
            tenant=tenant,
            title="Evento institucional",
            start_time="2026-04-01T08:00:00Z",
            end_time="2026-04-01T09:00:00Z",
        )

        tenant.delete()

        assert CalendarEvent.objects.filter(pk=event.pk).exists() is False


@pytest.mark.django_db
class TestEnrollmentAPI:
    """Tests for Enrollment API endpoints"""

    def test_enroll_in_subject(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        """Test enrolling in a subject (by Teacher)"""
        tenant = Tenant.objects.create(name="Colegio Enroll", slug="colegio-enroll")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        # Authenticate as teacher because only teachers can enroll
        authenticated_client.force_authenticate(user=teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("subject-enrollments", args=[subject.id])
        data = {"student_email": student_user.email}

        response = authenticated_client.post(url, data, format="json")

        assert response.status_code == 403
        assert Enrollment.objects.filter(student=student_user, subject=subject).exists() is False

    def test_admin_can_enroll_in_subject(
        self,
        admin_client,
        admin_user,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Enroll Admin", slug="colegio-enroll-admin")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, admin_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("subject-enrollments", args=[subject.id])
        data = {"student_email": student_user.email}

        response = admin_client.post(url, data, format="json")

        assert response.status_code == 201
        assert Enrollment.objects.filter(student=student_user, subject=subject).exists()

    def test_list_my_enrollments(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        """Test listing student's enrollments"""
        tenant = Tenant.objects.create(name="Colegio Enrollments", slug="colegio-enrollments")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)

        subject1 = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        subject2 = Subject.objects.create(
            tenant=tenant,
            name="Physics",
            code="PHY101",
            teacher=teacher_user,
        )

        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject1)
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject2)

        # Authenticate as student
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("my-enrollments")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert len(response.data["enrollments"]) == 2

    def test_list_my_enrollments_includes_stats_counts(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Enrollments Stats", slug="colegio-enrollments-stats"
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            student=student_user,
            subject=subject,
        )

        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Ex 1",
            order=1,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            status=StudentExerciseResult.Status.SUBMITTED,
            score=4.5,
        )
        Absence.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            date="2026-02-10",
            justified=False,
        )

        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = authenticated_client.get(reverse("my-enrollments"))

        assert response.status_code == 200
        assert len(response.data["enrollments"]) == 1

        stats = response.data["enrollments"][0]["stats"]
        assert stats["graded_count"] == 1
        assert stats["submitted_count"] == 1
        assert stats["average_score"] == 4.5
        assert stats["total_absences"] == 1
        assert stats["unjustified_absences"] == 1

    def test_cannot_enroll_twice(
        self,
        admin_client,
        admin_user,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        """Test that student cannot be enrolled twice in same subject"""
        tenant = Tenant.objects.create(name="Colegio Enroll Twice", slug="colegio-enroll-twice")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("subject-enrollments", args=[subject.id])
        data = {"student_email": student_user.email}

        response = admin_client.post(url, data, format="json")
        # Expect 400 because student already enrolled
        assert response.status_code == 400

    def test_list_my_enrollments_without_active_tenant_returns_empty(self, authenticated_client):
        response = authenticated_client.get(reverse("my-enrollments"))

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))


@pytest.mark.django_db
class TestStudentDashboardAPI:
    def _seed_dashboard_dataset(
        self,
        *,
        student_user,
        teacher_user,
        assign_user_to_tenant,
        enrollment_count,
    ):
        tenant = Tenant.objects.create(
            name=f"Colegio Dashboard {enrollment_count}",
            slug=f"colegio-dashboard-{enrollment_count}",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)

        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            name="Periodo 1",
            start_date="2026-01-15",
            end_date="2026-03-15",
            created_by=teacher_user,
        )

        for index in range(enrollment_count):
            subject = Subject.objects.create(
                tenant=tenant,
                name=uuid.uuid4().hex,
                code=f"MDB-{enrollment_count:02d}-{index:03d}",
                teacher=teacher_user,
            )
            enrollment = Enrollment.objects.create(
                tenant=tenant,
                student=student_user,
                subject=subject,
            )
            exercise = Exercise.objects.create(
                tenant=tenant,
                subject=subject,
                academic_period=period,
                name=f"Ejercicio {index}",
                order=1,
            )

            StudentExerciseResult.objects.create(
                tenant=tenant,
                enrollment=enrollment,
                exercise=exercise,
                status=StudentExerciseResult.Status.SUBMITTED,
                score=4.0,
            )
            Absence.objects.create(
                tenant=tenant,
                enrollment=enrollment,
                date=date(2026, 2, 10),
                justified=(index % 2 == 0),
            )

        return tenant

    def _student_dashboard_query_count(
        self,
        authenticated_client,
        student_user,
        tenant,
    ):
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        with CaptureQueriesContext(connection) as context:
            response = authenticated_client.get(reverse("student-dashboard"))

        assert response.status_code == 200
        return len(context.captured_queries), response.data

    def test_student_dashboard_query_count_is_near_constant_when_data_grows(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        small_tenant = self._seed_dashboard_dataset(
            student_user=student_user,
            teacher_user=teacher_user,
            assign_user_to_tenant=assign_user_to_tenant,
            enrollment_count=2,
        )
        small_queries, small_payload = self._student_dashboard_query_count(
            authenticated_client,
            student_user,
            small_tenant,
        )

        large_tenant = self._seed_dashboard_dataset(
            student_user=student_user,
            teacher_user=teacher_user,
            assign_user_to_tenant=assign_user_to_tenant,
            enrollment_count=8,
        )
        large_queries, large_payload = self._student_dashboard_query_count(
            authenticated_client,
            student_user,
            large_tenant,
        )

        assert (
            large_payload["summary"]["total_subjects"] > small_payload["summary"]["total_subjects"]
        )
        # Allow a small constant growth, but block linear growth with enrollments.
        assert large_queries <= small_queries + 4


@pytest.mark.django_db
class TestExerciseAPI:
    """Tests for Exercise API endpoints"""

    def test_list_exercises_for_subject(self, authenticated_client, student_user, teacher_user):
        """Test listing exercises for a subject"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise1 = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)
        exercise2 = Exercise.objects.create(subject=subject, name="Exercise 2", order=2)

        assert Exercise.objects.filter(subject=subject).count() == 2
        assert exercise1.name == "Exercise 1"
        assert exercise2.order == 2


@pytest.mark.django_db
class TestStudentExerciseResultAPI:
    """Tests for StudentExerciseResult API endpoints"""

    def test_create_result(self, authenticated_client, student_user, teacher_user):
        """Test creating an exercise result"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.8,
            status=None,
        )

        assert float(result.score) == 4.8
        assert result.enrollment == enrollment

    def test_list_results_for_enrollment(self, authenticated_client, student_user, teacher_user):
        """Test listing results for an enrollment"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)
        StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=3.5,
            status=None,
        )

        results = StudentExerciseResult.objects.filter(enrollment=enrollment)
        assert results.count() == 1
        assert float(results.first().score) == 3.5
