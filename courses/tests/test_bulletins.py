import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Tenant
from courses.models import (
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
    StudentFinancialHold,
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Observation,
    SchoolYear,
)
from courses.models_curriculum import (
    Course,
    CourseSubject,
    Curriculum,
    CurriculumSubject,
    GradeLevel,
)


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
class TestAcademicPeriodModel:
    """Tests for the AcademicPeriod model."""

    def test_create_academic_period(self, admin_user):
        tenant = Tenant.objects.create(name="Colegio Modelo", slug="colegio-modelo")
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        assert period.year == 2026
        assert period.sequence == 1
        assert period.is_closed is False
        assert period.closed_at is None
        assert str(period) == "2026 - Periodo 1"

    def test_unique_year_period(self, admin_user):
        tenant = Tenant.objects.create(name="Colegio Unique", slug="colegio-unique")
        AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        with pytest.raises(Exception):
            AcademicPeriod.objects.create(
                tenant=tenant,
                year=2026,
                sequence=1,
                created_by=admin_user,
            )

    def test_str_closed(self, admin_user):
        tenant = Tenant.objects.create(name="Colegio Cerrado", slug="colegio-cerrado")
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=2,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )
        assert "(Cerrado)" in str(period)


@pytest.mark.django_db
class TestEnrollmentStatsWithPeriod:
    """Tests for Enrollment.stats() with academic_period filtering."""

    def test_stats_without_period_returns_all(self, teacher_user, student_user):
        subject = Subject.objects.create(name="Math", code="MATH-TEST", teacher=teacher_user)
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        ex1 = Exercise.objects.create(subject=subject, name="Ex1", order=1)
        ex2 = Exercise.objects.create(subject=subject, name="Ex2", order=2)
        StudentExerciseResult.objects.create(
            enrollment=enrollment, exercise=ex1, score=4.5, status=None
        )
        StudentExerciseResult.objects.create(
            enrollment=enrollment, exercise=ex2, score=3.0, status=None
        )

        stats = enrollment.stats()
        assert stats["total_exercises"] == 2
        assert stats["graded_count"] == 2
        assert stats["average_score"] == 3.75

    def test_stats_with_period_filters_correctly(self, admin_user, teacher_user, student_user):
        tenant = Tenant.objects.create(name="Colegio Stats", slug="colegio-stats")
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        subject = Subject.objects.create(name="Physics", code="PHY-TEST", teacher=teacher_user)
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        # Exercise WITH period
        ex_period = Exercise.objects.create(
            subject=subject, name="Period Ex", order=1, academic_period=period
        )
        # Exercise WITHOUT period
        ex_no_period = Exercise.objects.create(subject=subject, name="No Period Ex", order=2)

        StudentExerciseResult.objects.create(
            enrollment=enrollment, exercise=ex_period, score=5.0, status=None
        )
        StudentExerciseResult.objects.create(
            enrollment=enrollment, exercise=ex_no_period, score=2.0, status=None
        )

        # Without period — all results
        all_stats = enrollment.stats()
        assert all_stats["total_exercises"] == 2

        # With period — only the period exercise
        period_stats = enrollment.stats(academic_period=period)
        assert period_stats["total_exercises"] == 1
        assert period_stats["graded_count"] == 1
        assert period_stats["average_score"] == 5.0
        assert period_stats["grade"] == 0.0


@pytest.mark.django_db
class TestAcademicPeriodAPI:
    """Tests for AcademicPeriod API endpoints."""

    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        authenticated_client,
        admin_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Periodos", slug="colegio-periodos")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        self.tenant = tenant

    def test_list_periods_authenticated(self, authenticated_client, admin_user):
        AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        url = reverse("academic-period-list")
        response = authenticated_client.get(url)
        assert response.status_code == 200
        assert len(response.data) >= 1

    def test_list_periods_excludes_unscoped_periods(self, authenticated_client, admin_user):
        AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )

        url = reverse("academic-period-list")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["sequence"] == 1

    def test_create_period_as_admin(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)

        url = reverse("academic-period-list")
        data = {"year": 2026, "sequence": 3}
        response = admin_client.post(url, data, format="json")
        assert response.status_code == 201
        assert AcademicPeriod.objects.filter(
            tenant=self.tenant,
            year=2026,
            sequence=3,
        ).exists()

    def test_create_closed_period_as_admin(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)

        url = reverse("academic-period-list")
        data = {"year": 2026, "sequence": 4, "is_closed": True}
        response = admin_client.post(url, data, format="json")

        assert response.status_code == 201
        period = AcademicPeriod.objects.get(
            tenant=self.tenant,
            year=2026,
            sequence=4,
        )
        assert period.is_closed is True
        assert period.closed_at is not None

    def test_create_period_requires_active_school_year(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        url = reverse("academic-period-list")
        data = {"year": 2026, "sequence": 1}
        response = admin_client.post(url, data, format="json")

        assert response.status_code == 400
        assert "año escolar" in str(response.data.get("detail", "")).lower()

    def test_create_period_year_must_match_active_school_year(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)

        url = reverse("academic-period-list")
        data = {"year": 2028, "sequence": 2}
        response = admin_client.post(url, data, format="json")

        assert response.status_code == 400
        assert "year" in response.data

    def test_create_period_rejects_overlapping_open_period(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)

        url = reverse("academic-period-list")
        first_response = admin_client.post(
            url,
            {
                "year": 2026,
                "sequence": 1,
                "start_date": "2026-01-01",
                "end_date": "2026-03-31",
            },
            format="json",
        )

        assert first_response.status_code == 201

        overlapping_response = admin_client.post(
            url,
            {
                "year": 2026,
                "sequence": 2,
                "start_date": "2026-03-15",
                "end_date": "2026-05-15",
            },
            format="json",
        )

        assert overlapping_response.status_code == 400
        assert "is_closed" in overlapping_response.data

    def test_create_period_as_student_forbidden(self, authenticated_client):
        url = reverse("academic-period-list")
        data = {"year": 2026, "sequence": 1}
        response = authenticated_client.post(url, data, format="json")
        assert response.status_code == 403

    def test_create_period_as_teacher_forbidden(self, teacher_client):
        url = reverse("academic-period-list")
        data = {"year": 2026, "sequence": 1}
        response = teacher_client.post(url, data, format="json")
        assert response.status_code == 403

    def test_filter_periods_by_is_closed(self, authenticated_client, admin_user):
        AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2030,
            sequence=1,
            is_closed=False,
            created_by=admin_user,
        )
        AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2030,
            sequence=2,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )
        url = reverse("academic-period-list")
        response = authenticated_client.get(url, {"is_closed": "false"})
        assert response.status_code == 200
        assert all(not p["is_closed"] for p in response.data)

    def test_reopen_closed_period_as_admin(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )

        url = reverse("academic-period-reopen", kwargs={"pk": period.pk})
        response = admin_client.post(url)

        assert response.status_code == 200
        period.refresh_from_db()
        assert period.is_closed is False
        assert period.closed_at is None

    def test_reopen_rejects_when_other_open_period_exists(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        _create_active_school_year(self.tenant, admin_user)
        closed_period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )
        AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=2,
            is_closed=False,
            created_by=admin_user,
        )

        url = reverse("academic-period-reopen", kwargs={"pk": closed_period.pk})
        response = admin_client.post(url)

        assert response.status_code == 400
        assert "Solo puede haber un periodo abierto" in str(response.data.get("detail", ""))
        closed_period.refresh_from_db()
        assert closed_period.is_closed is True

    def test_reopen_requires_active_school_year(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(admin_user, self.tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )

        url = reverse("academic-period-reopen", kwargs={"pk": period.pk})
        response = admin_client.post(url)

        assert response.status_code == 400
        assert "activar un año escolar" in str(response.data.get("detail", "")).lower()
        period.refresh_from_db()
        assert period.is_closed is True

    def test_reopen_as_student_forbidden(self, authenticated_client, admin_user):
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2033,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )

        url = reverse("academic-period-reopen", kwargs={"pk": period.pk})
        response = authenticated_client.post(url)
        assert response.status_code == 403


@pytest.mark.django_db
class TestClosePeriodAPI:
    """Tests for the close period action that generates bulletins."""

    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Cierre", slug="colegio-cierre")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        self.tenant = tenant

    def _setup(self, admin_user, teacher_user, student_user):
        """Create period, subject, enrollment, exercise, and result."""
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name="Chemistry",
            code="CHEM-T",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=subject,
        )
        exercise = Exercise.objects.create(
            tenant=self.tenant,
            subject=subject,
            name="Ex1",
            order=1,
            academic_period=period,
        )
        StudentExerciseResult.objects.create(
            tenant=self.tenant, enrollment=enrollment, exercise=exercise, score=4.8, status=None
        )
        enrollment.manual_final_grade = 5.0
        enrollment.save(update_fields=["manual_final_grade"])
        return period, subject, enrollment

    def test_close_generates_bulletins(self, admin_client, admin_user, teacher_user, student_user):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, subject, enrollment = self._setup(admin_user, teacher_user, student_user)
        url = reverse("academic-period-close", kwargs={"pk": period.pk})
        response = admin_client.post(url)

        assert response.status_code == 200
        assert response.data["bulletins_created"] == 1

        # Verify bulletin exists
        assert Bulletin.objects.filter(student=student_user, academic_period=period).exists()

        # Verify entry
        bulletin = Bulletin.objects.get(student=student_user, academic_period=period)
        assert bulletin.entries.count() == 1
        entry = bulletin.entries.first()
        assert float(entry.grade) == 5.0
        assert float(entry.average_score) == 4.8
        assert entry.graded_count == 1
        assert entry.submitted_count == 0

    def test_close_already_closed_returns_error(
        self, admin_client, admin_user, teacher_user, student_user
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, _, _ = self._setup(admin_user, teacher_user, student_user)
        url = reverse("academic-period-close", kwargs={"pk": period.pk})

        # Close once
        admin_client.post(url)
        # Close again
        response = admin_client.post(url)
        assert response.status_code == 400
        assert "ya fue cerrado" in response.data["detail"]

    def test_close_as_student_forbidden(
        self, authenticated_client, admin_user, teacher_user, student_user
    ):
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, _, _ = self._setup(admin_user, teacher_user, student_user)
        url = reverse("academic-period-close", kwargs={"pk": period.pk})
        response = authenticated_client.post(url)
        assert response.status_code == 403

    def test_close_includes_observations(
        self, admin_client, admin_user, teacher_user, student_user
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, subject, enrollment = self._setup(admin_user, teacher_user, student_user)
        # Add an observation
        Observation.objects.create(
            tenant=self.tenant,
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="POSITIVE",
            occurred_on=timezone.localdate(),
            title="Excellent work",
            description="Great participation in class.",
        )

        url = reverse("academic-period-close", kwargs={"pk": period.pk})
        response = admin_client.post(url)
        assert response.status_code == 200

        bulletin = Bulletin.objects.get(student=student_user, academic_period=period)
        entry = bulletin.entries.first()
        assert "Excellent work" in entry.observations_summary

    def test_close_prioritizes_subject_observations_when_enrollment_has_both_scopes(
        self, admin_client, admin_user, teacher_user, student_user
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, subject, enrollment = self._setup(admin_user, teacher_user, student_user)

        grade_level = GradeLevel.objects.create(
            tenant=self.tenant,
            name="10",
            order=10,
        )
        course = Course.objects.create(
            tenant=self.tenant,
            grade_level=grade_level,
            display_name="10A",
        )
        curriculum = Curriculum.objects.create(
            tenant=self.tenant,
            name="Curriculo 10A",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
        )
        curriculum_subject = CurriculumSubject.objects.create(
            tenant=self.tenant,
            curriculum=curriculum,
            name="Chemistry Ops",
            code="CHEM-OPS",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=self.tenant,
            course=course,
            curriculum_subject=curriculum_subject,
            teacher=teacher_user,
            code="CHEM-CS",
        )

        enrollment.course_subject = course_subject
        enrollment.save(update_fields=["course_subject"])

        Observation.objects.create(
            tenant=self.tenant,
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="POSITIVE",
            occurred_on=timezone.localdate(),
            title="Subject note",
            description="Expected in summary",
        )
        Observation.objects.create(
            tenant=self.tenant,
            teacher=teacher_user,
            student=student_user,
            course_subject=course_subject,
            category="POSITIVE",
            occurred_on=timezone.localdate(),
            title="Course-subject note",
            description="Should be ignored by precedence",
        )

        url = reverse("academic-period-close", kwargs={"pk": period.pk})
        response = admin_client.post(url)
        assert response.status_code == 200

        bulletin = Bulletin.objects.get(student=student_user, academic_period=period)
        entry = bulletin.entries.first()
        assert "Subject note" in entry.observations_summary
        assert "Course-subject note" not in entry.observations_summary

    def test_close_sends_notifications(self, admin_client, admin_user, teacher_user, student_user):
        from notifications.models import Notification

        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period, _, _ = self._setup(admin_user, teacher_user, student_user)
        url = reverse("academic-period-close", kwargs={"pk": period.pk})
        admin_client.post(url)

        notifs = Notification.objects.filter(
            recipient=student_user, type=Notification.Type.REPORT_READY
        )
        assert notifs.exists()
        assert "/my-bulletins" in notifs.first().link_url


@pytest.mark.django_db
class TestMyBulletinsAPI:
    """Tests for the my-bulletins endpoint."""

    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        authenticated_client,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Boletines", slug="colegio-boletines")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, admin_user)
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        self.tenant = tenant

    def _create_bulletin(self, admin_user, teacher_user, student_user):
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name="Bio",
            code="BIO-T",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=student_user,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            bulletin=bulletin,
            enrollment=enrollment,
            grade=4.50,
            average_score=4.5,
            graded_count=3,
            submitted_count=0,
            total_exercises=3,
        )
        return bulletin

    def test_student_sees_own_bulletins(
        self, authenticated_client, admin_user, teacher_user, student_user
    ):
        self._create_bulletin(admin_user, teacher_user, student_user)
        url = reverse("my-bulletins")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert len(response.data["bulletins"]) == 1
        assert response.data["bulletins"][0]["year"] == 2026
        assert "student_name" not in response.data["bulletins"][0]

    def test_student_cannot_see_other_bulletins(
        self,
        authenticated_client,
        admin_user,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        other_student = create_user(
            email="other@example.com",
            username="other@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_student, self.tenant)
        self._create_bulletin(admin_user, teacher_user, other_student)
        url = reverse("my-bulletins")
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert len(response.data["bulletins"]) == 0

    def test_tutor_list_identifies_each_linked_student_for_the_same_period(
        self,
        authenticated_client,
        admin_user,
        teacher_user,
        tutor_user,
        create_user,
        assign_user_to_tenant,
    ):
        assign_user_to_tenant(tutor_user, self.tenant)
        authenticated_client.force_authenticate(user=tutor_user)
        sofia = create_user(
            email="sofia@example.test",
            username="sofia",
            first_name="Sofía",
            last_name="Martínez",
            role="STUDENT",
            tutor=tutor_user,
        )
        mateo = create_user(
            email="mateo@example.test",
            username="mateo",
            first_name="Mateo",
            last_name="Martínez",
            role="STUDENT",
            tutor=tutor_user,
        )
        unnamed = create_user(
            email="sin-nombre@example.test",
            username="sin-nombre",
            first_name="",
            last_name="",
            role="STUDENT",
            tutor=tutor_user,
        )
        unlinked = create_user(email="unlinked@example.test", username="unlinked", role="STUDENT")
        for student in (sofia, mateo, unnamed, unlinked):
            assign_user_to_tenant(student, self.tenant)

        sofia_bulletin = self._create_bulletin(admin_user, teacher_user, sofia)
        mateo_bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=mateo,
            academic_period=sofia_bulletin.academic_period,
        )
        unnamed_bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=unnamed,
            academic_period=sofia_bulletin.academic_period,
        )
        Bulletin.objects.create(
            tenant=self.tenant,
            student=unlinked,
            academic_period=sofia_bulletin.academic_period,
        )

        response = authenticated_client.get(reverse("my-bulletins"))

        assert response.status_code == 200
        assert {item["id"]: item["student_name"] for item in response.data["bulletins"]} == {
            sofia_bulletin.id: "Sofía Martínez",
            mateo_bulletin.id: "Mateo Martínez",
            unnamed_bulletin.id: "sin-nombre@example.test",
        }

    def test_year_filter(self, authenticated_client, admin_user, teacher_user, student_user):
        self._create_bulletin(admin_user, teacher_user, student_user)
        url = reverse("my-bulletins")

        # Existing year
        response = authenticated_client.get(url, {"year": 2026})
        assert len(response.data["bulletins"]) == 1

        # Non-existent year
        response = authenticated_client.get(url, {"year": 2030})
        assert len(response.data["bulletins"]) == 0


@pytest.mark.django_db
class TestBulletinDetailAPI:
    """Tests for the bulletin detail endpoint."""

    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Detalle Boletin",
            slug="colegio-detalle-boletin",
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, admin_user)
        self.tenant = tenant

    def test_student_can_view_own_bulletin(
        self, authenticated_client, admin_user, teacher_user, student_user
    ):
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name="Art",
            code="ART-T",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=student_user,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            bulletin=bulletin,
            enrollment=enrollment,
            grade=3.50,
            average_score=3.5,
            graded_count=3,
            submitted_count=0,
            total_exercises=3,
            observations_summary="Good performance.",
        )

        url = reverse("bulletin-detail", kwargs={"pk": bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response.data["year"] == 2026
        assert len(response.data["entries"]) == 1
        assert response.data["entries"][0]["subject_code"] == "ART-T"
        assert response.data["entries"][0]["observations_summary"] == "Good performance."

    def test_student_cannot_view_other_bulletin(
        self,
        authenticated_client,
        student_user,
        admin_user,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        other_student = create_user(
            email="other2@example.com",
            username="other2@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_student, self.tenant)
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=2,
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name="Music",
            code="MUS-T",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=other_student,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=other_student,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            bulletin=bulletin,
            enrollment=enrollment,
            grade=2.0,
            average_score=2.0,
            graded_count=3,
            submitted_count=0,
            total_exercises=3,
        )

        url = reverse("bulletin-detail", kwargs={"pk": bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 403

    def test_admin_can_view_any_bulletin(
        self, admin_client, admin_user, teacher_user, student_user
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            sequence=3,
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name="PE",
            code="PE-T",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=student_user,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            bulletin=bulletin,
            enrollment=enrollment,
            grade=4.0,
            average_score=4.0,
            graded_count=3,
            submitted_count=0,
            total_exercises=3,
        )

        url = reverse("bulletin-detail", kwargs={"pk": bulletin.pk})
        response = admin_client.get(url)

        assert response.status_code == 200


@pytest.mark.django_db
class TestMyBulletinOfficialPdfAPI:
    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio PDF Boletines", slug="colegio-pdf-boletines")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, admin_user)

        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
            is_closed=True,
            closed_at=timezone.now(),
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Historia",
            code="HIS-PDF",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            student=student_user,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=tenant,
            student=student_user,
            academic_period=period,
            official_status=Bulletin.OfficialStatus.ISSUED,
            issued_at=timezone.now(),
            approved_at=timezone.now(),
            approved_by=admin_user,
            issued_by=admin_user,
        )
        BulletinEntry.objects.create(
            tenant=tenant,
            bulletin=bulletin,
            enrollment=enrollment,
            grade=4.20,
            average_score=4.0,
            graded_count=2,
            submitted_count=2,
            total_exercises=2,
        )

        self.tenant = tenant
        self.admin_user = admin_user
        self.student_user = student_user
        self.teacher_user = teacher_user
        self.bulletin = bulletin

    def test_student_can_download_official_pdf_when_no_hold(self, authenticated_client):
        authenticated_client.force_authenticate(user=self.student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        url = reverse("my-bulletin-official-pdf", kwargs={"pk": self.bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"

    def test_student_download_is_blocked_by_active_financial_hold(self, authenticated_client):
        authenticated_client.force_authenticate(user=self.student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=self.student_user,
            is_active=True,
            reason="Saldo pendiente",
            amount_due="89000.00",
            starts_at=timezone.now() - timezone.timedelta(days=2),
            created_by=self.admin_user,
        )

        url = reverse("my-bulletin-official-pdf", kwargs={"pk": self.bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 403
        assert "deuda" in str(response.data["detail"]).lower()

    def test_student_cannot_download_official_pdf_when_bulletin_not_issued(
        self,
        authenticated_client,
    ):
        self.bulletin.official_status = Bulletin.OfficialStatus.DRAFT
        self.bulletin.issued_at = None
        self.bulletin.issued_by = None
        self.bulletin.save(update_fields=["official_status", "issued_at", "issued_by"])

        authenticated_client.force_authenticate(user=self.student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        url = reverse("my-bulletin-official-pdf", kwargs={"pk": self.bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 403
        assert "emitido" in str(response.data["detail"]).lower()

    def test_tutor_can_download_student_official_pdf_when_no_hold(
        self,
        authenticated_client,
        create_user,
        assign_user_to_tenant,
    ):
        tutor_user = create_user(
            email="tutor.pdf@example.com",
            username="tutor.pdf@example.com",
            role="TUTOR",
        )
        assign_user_to_tenant(tutor_user, self.tenant)

        self.student_user.tutor = tutor_user
        self.student_user.save(update_fields=["tutor"])

        authenticated_client.force_authenticate(user=tutor_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        url = reverse("my-bulletin-official-pdf", kwargs={"pk": self.bulletin.pk})
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"


@pytest.mark.django_db
class TestBulletinModel:
    """Tests for the Bulletin and BulletinEntry models."""

    def test_average_grade(self, admin_user, teacher_user, student_user):
        tenant = Tenant.objects.create(name="Colegio Boletin", slug="colegio-boletin")
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        s1 = Subject.objects.create(tenant=tenant, name="S1", code="S1-T", teacher=teacher_user)
        s2 = Subject.objects.create(tenant=tenant, name="S2", code="S2-T", teacher=teacher_user)
        e1 = Enrollment.objects.create(tenant=tenant, student=student_user, subject=s1)
        e2 = Enrollment.objects.create(tenant=tenant, student=student_user, subject=s2)

        bulletin = Bulletin.objects.create(
            tenant=tenant,
            student=student_user,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            tenant=tenant,
            bulletin=bulletin,
            enrollment=e1,
            grade=5.0,
            average_score=5.0,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )
        BulletinEntry.objects.create(
            tenant=tenant,
            bulletin=bulletin,
            enrollment=e2,
            grade=3.0,
            average_score=3.0,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )

        assert bulletin.average_grade() == 4.0

    def test_bulletin_unique_constraint(self, admin_user, student_user):
        tenant = Tenant.objects.create(
            name="Colegio Boletin Unique",
            slug="colegio-boletin-unique",
        )
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        Bulletin.objects.create(tenant=tenant, student=student_user, academic_period=period)
        with pytest.raises(Exception):
            Bulletin.objects.create(tenant=tenant, student=student_user, academic_period=period)

    def test_bulletin_str(self, admin_user, student_user):
        tenant = Tenant.objects.create(name="Colegio Boletin Str", slug="colegio-boletin-str")
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            created_by=admin_user,
        )
        bulletin = Bulletin.objects.create(
            tenant=tenant,
            student=student_user,
            academic_period=period,
        )
        assert student_user.email in str(bulletin)
        assert "2026" in str(bulletin)
