import pytest
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Tenant
from courses.models import Subject, Observation
from notifications.models import Notification

User = get_user_model()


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
    return Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)


# ── Model Tests ────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestObservationModel:
    """Tests for Observation model"""

    def test_create_observation(self, teacher_user, student_user, subject):
        obs = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="MISBEHAVIOR",
            title="Disrupting class",
            description="Student was disrupting class during the lesson.",
        )
        assert obs.teacher == teacher_user
        assert obs.student == student_user
        assert obs.subject == subject
        assert obs.category == "MISBEHAVIOR"
        assert obs.title == "Disrupting class"
        assert obs.created_at is not None

    def test_create_observation_without_subject(
        self, teacher_user, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Observaciones Modelo", slug="observaciones-modelo")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        obs = Observation.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            student=student_user,
            category="TARDINESS",
            title="Late arrival",
            description="Arrived 15 minutes late.",
        )
        assert obs.subject is None

    def test_str_representation(self, teacher_user, student_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Observaciones Str", slug="observaciones-str")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        obs = Observation.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            student=student_user,
            category="POSITIVE",
            title="Great participation",
            description="Excellent contribution to the discussion.",
        )
        assert student_user.email in str(obs)
        assert "Positivo" in str(obs)
        assert "Great participation" in str(obs)

    def test_ordering_newest_first(self, teacher_user, student_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Observaciones Orden", slug="observaciones-orden")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        obs1 = Observation.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            student=student_user,
            category="OTHER",
            title="First",
            description="First observation",
        )
        obs2 = Observation.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            student=student_user,
            category="OTHER",
            title="Second",
            description="Second observation",
        )
        qs = Observation.objects.all()
        assert qs[0].id == obs2.id
        assert qs[1].id == obs1.id

    def test_category_choices(self, teacher_user, student_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Observaciones Cat", slug="observaciones-cat")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        valid_categories = ["MISBEHAVIOR", "TARDINESS", "ABSENCE", "POSITIVE", "OTHER"]
        for cat in valid_categories:
            obs = Observation.objects.create(
                tenant=tenant,
                teacher=teacher_user,
                student=student_user,
                category=cat,
                title=f"Test {cat}",
                description="Testing category.",
            )
            assert obs.category == cat


# ── Signal Tests ───────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestObservationSignals:
    """Tests for observation notification signals"""

    def test_notification_sent_to_student(self, teacher_user, student_user, subject):
        Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="MISBEHAVIOR",
            title="Disrupting class",
            description="Student was disrupting class.",
        )
        notif = Notification.objects.filter(
            recipient=student_user,
            type=Notification.Type.OBSERVATION_CREATED,
        )
        assert notif.exists()
        assert "Disrupting class" in notif.first().message

    def test_notification_sent_to_tutor(
        self, teacher_user, student_with_tutor, tutor_user, subject
    ):
        Observation.objects.create(
            teacher=teacher_user,
            student=student_with_tutor,
            subject=subject,
            category="ABSENCE",
            title="Absent today",
            description="Student was absent from all classes.",
        )
        notif = Notification.objects.filter(
            recipient=tutor_user,
            type=Notification.Type.OBSERVATION_CREATED,
        )
        assert notif.exists()
        assert "StudentWithTutor" in notif.first().message

    def test_no_tutor_notification_when_no_tutor(self, teacher_user, student_user, subject):
        Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="TARDINESS",
            title="Late",
            description="Arrived late.",
        )
        # Only student should get a notification (no tutor)
        notifs = Notification.objects.filter(type=Notification.Type.OBSERVATION_CREATED)
        assert notifs.count() == 1
        assert notifs.first().recipient == student_user

    def test_notification_link_points_to_observer(
        self, teacher_user, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Observaciones Link", slug="observaciones-link")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        Observation.objects.create(
            tenant=tenant,
            teacher=teacher_user,
            student=student_user,
            category="POSITIVE",
            title="Good job",
            description="Great work today.",
        )
        notif = Notification.objects.filter(
            recipient=student_user,
            type=Notification.Type.OBSERVATION_CREATED,
        ).first()
        assert notif.link_url == "/observer"


# ── API Tests ──────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestObservationAPI:
    """Tests for observation API endpoints"""

    URL = "/api/v1/courses/observations/"

    def test_teacher_can_create_observation(
        self, teacher_client, teacher_user, student_user, subject
    ):
        occurred_on = timezone.localdate().isoformat()
        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "occurred_on": occurred_on,
                "title": "Disrupting class",
                "description": "Student was disrupting.",
            },
        )
        assert response.status_code == 201
        assert response.data["category"] == "MISBEHAVIOR"
        assert response.data["occurred_on"] == occurred_on
        assert response.data["title"] == "Disrupting class"
        assert response.data["teacher"] == teacher_user.id

    def test_teacher_can_create_without_subject(
        self,
        teacher_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Observaciones Sin Materia", slug="observaciones-sin-materia"
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Seguimiento general",
                "description": "Observación general sin materia asociada.",
            },
        )
        assert response.status_code == 201
        assert response.data["subject"] is None

    def test_teacher_can_create_without_subject_in_active_tenant(
        self, teacher_client, teacher_user, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Observador", slug="observador")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Observación general",
                "description": "Debe quedar visible dentro del tenant activo.",
            },
        )

        assert response.status_code == 201
        assert response.data["subject"] is None
        assert Observation.objects.get(id=response.data["id"]).tenant_id == tenant.id

        list_response = teacher_client.get(self.URL)
        assert list_response.status_code == 200
        assert len(list_response.data) == 1
        assert list_response.data[0]["id"] == response.data["id"]

    def test_student_cannot_create_observation(self, authenticated_client, teacher_user):
        response = authenticated_client.post(
            self.URL,
            {
                "student_email": teacher_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Test",
                "description": "Should fail.",
            },
        )
        assert response.status_code == 403

    def test_student_sees_only_own_observations(
        self,
        student_user,
        teacher_user,
        subject,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Observaciones Student", slug="observaciones-student")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])

        # Use separate clients to avoid shared api_client conflicts
        teacher_cli = APIClient()
        teacher_cli.force_authenticate(user=teacher_user)
        teacher_cli.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        student_cli = APIClient()
        student_cli.force_authenticate(user=student_user)
        student_cli.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        # Create an observation via teacher
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Seguimiento",
                "description": "Observación para el estudiante.",
            },
        )
        # Create another student and observation
        other_student = User.objects.create(
            email="other@example.com",
            username="other@example.com",
            role="STUDENT",
            is_active=True,
            is_email_verified=True,
            tenant=tenant,
            active_tenant=tenant,
        )
        teacher_cli.post(
            self.URL,
            {
                "student_email": other_student.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Other student",
                "description": "Not for me.",
            },
        )
        # Student should only see their own
        response = student_cli.get(self.URL)
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["student_email_display"] == student_user.email

    def test_teacher_sees_all_observations(self, teacher_client, student_user, subject):
        tenant = Tenant.objects.create(name="Observaciones A", slug="observaciones-a")
        teacher_user = subject.teacher
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        student_user.tenant = tenant
        student_user.active_tenant = tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        # Create two observations
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "First",
                "description": "First obs.",
            },
        )
        other_student = User.objects.create(
            email="other2@example.com",
            username="other2@example.com",
            role="STUDENT",
            is_active=True,
            is_email_verified=True,
            tenant=tenant,
            active_tenant=tenant,
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": other_student.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Second",
                "description": "Second obs.",
            },
        )
        response = teacher_client.get(self.URL)
        assert response.status_code == 200
        assert len(response.data) == 2

    def test_tutor_sees_only_their_students_observations(
        self, teacher_user, tutor_user, student_with_tutor, student_user, subject
    ):
        tenant = Tenant.objects.create(name="Observaciones B", slug="observaciones-b")
        for current_user in [teacher_user, tutor_user, student_with_tutor, student_user]:
            current_user.tenant = tenant
            current_user.active_tenant = tenant
            current_user.save(update_fields=["tenant", "active_tenant"])
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])

        teacher_cli = APIClient()
        teacher_cli.force_authenticate(user=teacher_user)
        teacher_cli.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        tutor_cli = APIClient()
        tutor_cli.force_authenticate(user=tutor_user)
        tutor_cli.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        # Observation for tutor's student
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_with_tutor.email,
                "subject": subject.id,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Seguimiento tutor",
                "description": "Observación visible para el acudiente.",
            },
        )
        # Observation for another student (not tutor's)
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Other",
                "description": "Not tutor student.",
            },
        )
        response = tutor_cli.get(self.URL)
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["student_email_display"] == student_with_tutor.email

    def test_author_can_delete_observation(
        self,
        teacher_client,
        teacher_user,
        student_user,
        subject,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Observaciones Delete A", slug="observaciones-delete-a")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "To delete",
                "description": "Will be deleted.",
            },
        )
        obs_id = res.data["id"]
        delete_res = teacher_client.delete(f"{self.URL}{obs_id}/")
        assert delete_res.status_code == 204

    def test_non_author_teacher_cannot_delete(
        self,
        teacher_client,
        teacher_user,
        student_user,
        subject,
        create_user,
        api_client,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Observaciones Delete B", slug="observaciones-delete-b")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        # Create observation by teacher
        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "To delete",
                "description": "Should not be deletable by other teacher.",
            },
        )
        obs_id = res.data["id"]
        # Another teacher tries to delete
        other_teacher = create_user(
            email="teacher2@example.com",
            username="teacher2@example.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(other_teacher, tenant)
        api_client.force_authenticate(user=other_teacher)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        delete_res = api_client.delete(f"{self.URL}{obs_id}/")
        assert delete_res.status_code == 403

    def test_admin_can_delete_any_observation(
        self,
        teacher_client,
        teacher_user,
        admin_client,
        admin_user,
        student_user,
        subject,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Observaciones Delete C", slug="observaciones-delete-c")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Admin delete",
                "description": "Admin should be able to delete.",
            },
        )
        obs_id = res.data["id"]
        delete_res = admin_client.delete(f"{self.URL}{obs_id}/")
        assert delete_res.status_code == 204

    def test_invalid_student_email_returns_error(self, teacher_client):
        response = teacher_client.post(
            self.URL,
            {
                "student_email": "nonexistent@example.com",
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Test",
                "description": "Should fail.",
            },
        )
        assert response.status_code == 400

    def test_removed_category_cannot_be_created(self, teacher_client, student_user):
        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "POSITIVE",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Test",
                "description": "Should fail.",
            },
        )
        assert response.status_code == 400
        assert "category" in response.data

    def test_teacher_can_search_student_options_by_name(
        self, teacher_client, teacher_user, student_user, create_user
    ):
        tenant = Tenant.objects.create(name="Observaciones C", slug="observaciones-c")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        student_user.tenant = tenant
        student_user.active_tenant = tenant
        student_user.save(update_fields=["tenant", "active_tenant"])

        student_user.first_name = "Carlos"
        student_user.last_name = "Ramirez"
        student_user.save(update_fields=["first_name", "last_name", "tenant", "active_tenant"])
        create_user(
            email="ana@example.com",
            username="ana@example.com",
            role=User.Roles.STUDENT,
            first_name="Ana",
            last_name="Lopez",
            tenant=tenant,
            active_tenant=tenant,
        )

        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = teacher_client.get(f"{self.URL}student-options/?search=car")

        assert response.status_code == 200
        assert response.data == [
            {
                "id": student_user.id,
                "email": student_user.email,
                "full_name": "Carlos Ramirez",
            }
        ]

    def test_student_options_requires_minimum_search_length(self, teacher_client, teacher_user):
        tenant = Tenant.objects.create(name="Observaciones D", slug="observaciones-d")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = teacher_client.get(f"{self.URL}student-options/?search=a")

        assert response.status_code == 200
        assert response.data == []

    def test_teacher_list_requires_active_tenant(self, teacher_client, student_user, subject):
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Sin tenant activo",
                "description": "Debe bloquear el listado.",
            },
        )

        response = teacher_client.get(self.URL)

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))

    def test_filter_by_category(self, teacher_client, teacher_user, student_user, subject):
        tenant = Tenant.objects.create(name="Observaciones E", slug="observaciones-e")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        student_user.tenant = tenant
        student_user.active_tenant = tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "MISBEHAVIOR",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Bad",
                "description": "Bad behavior.",
            },
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "Good",
                "description": "Good behavior.",
            },
        )
        response = teacher_client.get(f"{self.URL}?category=OTHER")
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["category"] == "OTHER"

    def test_filter_by_subject(self, teacher_client, teacher_user, student_user, subject):
        tenant = Tenant.objects.create(name="Observaciones F", slug="observaciones-f")
        teacher_user.tenant = tenant
        teacher_user.active_tenant = tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])
        student_user.tenant = tenant
        student_user.active_tenant = tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        subject.tenant = tenant
        subject.save(update_fields=["tenant"])
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "With subject",
                "description": "Has subject.",
            },
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": timezone.localdate().isoformat(),
                "title": "No subject",
                "description": "No subject.",
            },
        )
        response = teacher_client.get(f"{self.URL}?subject={subject.id}")
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["title"] == "With subject"

    def test_unauthenticated_cannot_access(self, api_client):
        response = api_client.get(self.URL)
        assert response.status_code == 401

    def test_teacher_cannot_create_observation_with_future_occurred_on(
        self,
        teacher_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Observaciones Future", slug="observaciones-future")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        future_date = (timezone.localdate() + timedelta(days=1)).isoformat()
        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "occurred_on": future_date,
                "title": "Fecha inválida",
                "description": "No debería permitir fechas futuras.",
            },
        )

        assert response.status_code == 400
        assert "occurred_on" in response.data
