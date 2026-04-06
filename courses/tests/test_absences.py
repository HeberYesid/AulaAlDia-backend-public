import pytest
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from accounts.models import Tenant

from courses.models import Subject, Enrollment, Absence, SchoolYear
from courses.models import AcademicPeriod
from notifications.models import Notification

User = get_user_model()


def _create_active_school_year(tenant, created_by):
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
    AcademicPeriod.objects.create(
        tenant=tenant,
        year=school_year.start_date.year,
        period_number=1,
        sequence=1,
        start_date=school_year.start_date,
        end_date=school_year.end_date,
        is_closed=False,
        created_by=created_by,
    )
    return school_year


@pytest.fixture
def tutor_user(create_user):
    """Create a tutor user"""
    return create_user(
        email="tutor@example.com",
        username="tutor@example.com",
        role=User.Roles.TUTOR,
        first_name="Tutor",
        last_name="Test",
    )


@pytest.fixture
def student_with_tutor(create_user, tutor_user):
    """Create a student user with a tutor assigned"""
    student = create_user(
        email="student_with_tutor@example.com",
        username="student_with_tutor@example.com",
        role=User.Roles.STUDENT,
        first_name="StudentWithTutor",
        last_name="Test",
    )
    student.tutor = tutor_user
    student.save(update_fields=["tutor"])
    return student


@pytest.fixture
def tutor_client(api_client, tutor_user):
    """API client with authenticated tutor"""
    api_client.force_authenticate(user=tutor_user)
    return api_client


@pytest.fixture
def subject(teacher_user):
    return Subject.objects.create(name="Math", code="MATH-ABS", teacher=teacher_user)


@pytest.fixture
def enrollment(subject, student_user):
    return Enrollment.objects.create(subject=subject, student=student_user)


@pytest.fixture
def enrollment_with_tutor(subject, student_with_tutor):
    return Enrollment.objects.create(subject=subject, student=student_with_tutor)


# ── Model Tests ────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestAbsenceModel:
    """Tests for Absence model"""

    def test_create_absence(self, enrollment, teacher_user):
        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=False,
            recorded_by=teacher_user,
        )
        assert absence.enrollment == enrollment
        assert absence.date == date.today()
        assert absence.justified is False
        assert absence.recorded_by == teacher_user
        assert absence.created_at is not None

    def test_create_justified_absence(self, enrollment, teacher_user):
        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=True,
            reason="Cita médica",
            recorded_by=teacher_user,
        )
        assert absence.justified is True
        assert absence.reason == "Cita médica"

    def test_str_representation(self, enrollment, teacher_user):
        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date(2026, 2, 15),
            justified=False,
            recorded_by=teacher_user,
        )
        s = str(absence)
        assert enrollment.student.email in s
        assert enrollment.subject.code in s
        assert "Injustificada" in s

    def test_str_justified(self, enrollment, teacher_user):
        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date(2026, 2, 15),
            justified=True,
            recorded_by=teacher_user,
        )
        assert "Justificada" in str(absence)

    def test_unique_together_constraint(self, enrollment, teacher_user):
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        with pytest.raises(Exception):
            Absence.objects.create(
                enrollment=enrollment,
                date=date.today(),
                recorded_by=teacher_user,
            )

    def test_ordering_newest_first(self, enrollment, teacher_user):
        a1 = Absence.objects.create(
            enrollment=enrollment,
            date=date.today() - timedelta(days=2),
            recorded_by=teacher_user,
        )
        a2 = Absence.objects.create(
            enrollment=enrollment,
            date=date.today() - timedelta(days=1),
            recorded_by=teacher_user,
        )
        a3 = Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        qs = Absence.objects.all()
        assert qs[0].id == a3.id
        assert qs[1].id == a2.id
        assert qs[2].id == a1.id


# ── Stats Integration Tests ───────────────────────────────────────────────


@pytest.mark.django_db
class TestAbsenceStats:
    """Tests for absence counts in Enrollment.stats()"""

    def test_stats_includes_absence_counts(self, enrollment, teacher_user):
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=False,
            recorded_by=teacher_user,
        )
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today() - timedelta(days=1),
            justified=True,
            reason="Doctor",
            recorded_by=teacher_user,
        )
        stats = enrollment.stats()
        assert stats["total_absences"] == 2
        assert stats["justified_absences"] == 1
        assert stats["unjustified_absences"] == 1

    def test_stats_no_absences(self, enrollment):
        stats = enrollment.stats()
        assert stats["total_absences"] == 0
        assert stats["justified_absences"] == 0
        assert stats["unjustified_absences"] == 0


# ── Signal Tests ───────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestAbsenceSignals:
    """Tests for absence notification signals"""

    def test_notification_sent_to_student(self, enrollment, teacher_user):
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=False,
            recorded_by=teacher_user,
        )
        notif = Notification.objects.filter(
            recipient=enrollment.student,
            type=Notification.Type.ABSENCE_RECORDED,
        )
        assert notif.exists()
        assert enrollment.subject.code in notif.first().title

    def test_notification_sent_to_tutor(
        self, enrollment_with_tutor, teacher_user, tutor_user
    ):
        Absence.objects.create(
            enrollment=enrollment_with_tutor,
            date=date.today(),
            justified=False,
            recorded_by=teacher_user,
        )
        notif = Notification.objects.filter(
            recipient=tutor_user,
            type=Notification.Type.ABSENCE_RECORDED,
        )
        assert notif.exists()


# ── API Tests ──────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestAbsenceAPI:
    """Tests for Absence API endpoints"""

    URL = "/api/v1/courses/absences/"

    def test_teacher_can_create_absence(
        self,
        teacher_client,
        student_user,
        subject,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Ausencias Crear", slug="ausencias-crear")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        payload = {
            "student_id": student_user.id,
            "subject_id": subject.id,
            "date": str(date.today()),
            "justified": False,
        }
        res = teacher_client.post(self.URL, payload)
        assert res.status_code == 201
        assert Absence.objects.filter(enrollment=enrollment).count() == 1

    def test_teacher_can_create_absence_with_email_for_compatibility(
        self,
        teacher_client,
        student_user,
        subject,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Ausencias Crear Email",
            slug="ausencias-crear-email",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        payload = {
            "student_email": student_user.email,
            "subject_id": subject.id,
            "date": str(date.today()),
            "justified": False,
        }
        res = teacher_client.post(self.URL, payload)
        assert res.status_code == 201
        assert Absence.objects.filter(enrollment=enrollment).count() == 1

    def test_teacher_can_create_justified_absence(
        self,
        teacher_client,
        student_user,
        subject,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Ausencias Justificada",
            slug="ausencias-justificada",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        payload = {
            "student_id": student_user.id,
            "subject_id": subject.id,
            "date": str(date.today()),
            "justified": True,
            "reason": "Cita médica",
        }
        res = teacher_client.post(self.URL, payload)
        assert res.status_code == 201
        absence = Absence.objects.get(enrollment=enrollment)
        assert absence.justified is True
        assert absence.reason == "Cita médica"

    def test_student_cannot_create_absence(
        self,
        authenticated_client,
        student_user,
        subject,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Ausencias Student Create",
            slug="ausencias-student-create",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        payload = {
            "student_id": student_user.id,
            "subject_id": subject.id,
            "date": str(date.today()),
            "justified": False,
        }
        res = authenticated_client.post(self.URL, payload)
        assert res.status_code == 403

    def test_student_can_list_own_absences(
        self,
        authenticated_client,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Ausencias Student", slug="ausencias-student")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(enrollment.student, tenant)
        _create_active_school_year(tenant, teacher_user)
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        res = authenticated_client.get(self.URL)
        assert res.status_code == 200
        assert len(res.data) == 1

    def test_teacher_can_list_absences(self, teacher_client, enrollment, teacher_user):
        tenant = Tenant.objects.create(name="Ausencias A", slug="ausencias-a")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        res = teacher_client.get(self.URL)
        assert res.status_code == 200
        assert len(res.data) == 1

    def test_tutor_can_see_student_absences(
        self, tutor_client, tutor_user, enrollment_with_tutor, teacher_user
    ):
        tenant = Tenant.objects.create(name="Ausencias B", slug="ausencias-b")
        tutor_user.tenant = tenant
        tutor_user.active_tenant = tenant
        tutor_user.save(update_fields=["tenant", "active_tenant"])
        enrollment_with_tutor.student.tenant = tenant
        enrollment_with_tutor.student.active_tenant = tenant
        enrollment_with_tutor.student.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        tutor_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment_with_tutor,
            date=date.today(),
            recorded_by=teacher_user,
        )
        res = tutor_client.get(self.URL)
        assert res.status_code == 200
        assert len(res.data) == 1

    def test_duplicate_date_rejected(
        self,
        teacher_client,
        student_user,
        subject,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Ausencias Duplicado",
            slug="ausencias-duplicado",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        today = str(date.today())
        payload = {
            "student_id": student_user.id,
            "subject_id": subject.id,
            "date": today,
            "justified": False,
        }
        res1 = teacher_client.post(self.URL, payload)
        assert res1.status_code == 201
        res2 = teacher_client.post(self.URL, payload)
        assert res2.status_code == 400

    def test_teacher_can_delete_own_absence(
        self,
        teacher_client,
        enrollment,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Ausencias Delete", slug="ausencias-delete")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(enrollment.student, tenant)
        _create_active_school_year(tenant, teacher_user)
        enrollment.tenant = tenant
        enrollment.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        res = teacher_client.delete(f"{self.URL}{absence.id}/")
        assert res.status_code == 204
        assert Absence.objects.count() == 0

    def test_filter_by_subject(self, teacher_client, enrollment, teacher_user, subject):
        tenant = Tenant.objects.create(name="Ausencias C", slug="ausencias-c")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )
        res = teacher_client.get(f"{self.URL}?subject={subject.id}")
        assert res.status_code == 200
        assert len(res.data) == 1

    def test_filter_by_justified(self, teacher_client, enrollment, teacher_user):
        tenant = Tenant.objects.create(name="Ausencias D", slug="ausencias-d")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=True,
            recorded_by=teacher_user,
        )
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today() - timedelta(days=1),
            justified=False,
            recorded_by=teacher_user,
        )
        res = teacher_client.get(f"{self.URL}?justified=true")
        assert res.status_code == 200
        assert len(res.data) == 1
        assert res.data[0]["justified"] is True

    def test_summary_endpoint(self, teacher_client, enrollment, teacher_user, subject):
        tenant = Tenant.objects.create(name="Ausencias E", slug="ausencias-e")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            justified=False,
            recorded_by=teacher_user,
        )
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today() - timedelta(days=1),
            justified=True,
            recorded_by=teacher_user,
        )
        res = teacher_client.get(f"{self.URL}summary/?subject={subject.id}")
        assert res.status_code == 200
        assert len(res.data) == 1
        assert res.data[0]["total"] == 2
        assert res.data[0]["justified"] == 1
        assert res.data[0]["unjustified"] == 1

    def test_summary_requires_subject(self, teacher_client, teacher_user):
        tenant = Tenant.objects.create(name="Ausencias F", slug="ausencias-f")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        _create_active_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        res = teacher_client.get(f"{self.URL}summary/")
        assert res.status_code == 400

    def test_teacher_list_requires_active_tenant(self, teacher_client, enrollment, teacher_user):
        Absence.objects.create(
            enrollment=enrollment,
            date=date.today(),
            recorded_by=teacher_user,
        )

        res = teacher_client.get(self.URL)

        assert res.status_code == 403
        assert "Access denied" in str(res.data.get("detail", ""))

    def test_not_enrolled_student_rejected(
        self,
        teacher_client,
        create_user,
        subject,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Ausencias NoEnroll", slug="ausencias-noenroll")
        assign_user_to_tenant(teacher_user, tenant)
        _create_active_school_year(tenant, teacher_user)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        other = create_user(
            email="other@example.com",
            username="other@example.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(other, tenant)
        payload = {
            "student_id": other.id,
            "subject_id": subject.id,
            "date": str(date.today()),
            "justified": False,
        }
        res = teacher_client.post(self.URL, payload)
        assert res.status_code == 400
