import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from courses.models import Subject, Observation, Notification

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

    def test_create_observation_without_subject(self, teacher_user, student_user):
        obs = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            category="TARDINESS",
            title="Late arrival",
            description="Arrived 15 minutes late.",
        )
        assert obs.subject is None

    def test_str_representation(self, teacher_user, student_user):
        obs = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            category="POSITIVE",
            title="Great participation",
            description="Excellent contribution to the discussion.",
        )
        assert student_user.email in str(obs)
        assert "Positivo" in str(obs)
        assert "Great participation" in str(obs)

    def test_ordering_newest_first(self, teacher_user, student_user):
        obs1 = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            category="OTHER",
            title="First",
            description="First observation",
        )
        obs2 = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            category="OTHER",
            title="Second",
            description="Second observation",
        )
        qs = Observation.objects.all()
        assert qs[0].id == obs2.id
        assert qs[1].id == obs1.id

    def test_category_choices(self, teacher_user, student_user):
        valid_categories = ["MISBEHAVIOR", "TARDINESS", "ABSENCE", "POSITIVE", "OTHER"]
        for cat in valid_categories:
            obs = Observation.objects.create(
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
            user=student_user,
            notification_type="OBSERVATION_CREATED",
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
            user=tutor_user,
            notification_type="OBSERVATION_CREATED",
        )
        assert notif.exists()
        assert "StudentWithTutor" in notif.first().message

    def test_no_tutor_notification_when_no_tutor(
        self, teacher_user, student_user, subject
    ):
        Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            category="TARDINESS",
            title="Late",
            description="Arrived late.",
        )
        # Only student should get a notification (no tutor)
        notifs = Notification.objects.filter(notification_type="OBSERVATION_CREATED")
        assert notifs.count() == 1
        assert notifs.first().user == student_user

    def test_notification_link_points_to_observer(self, teacher_user, student_user):
        Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            category="POSITIVE",
            title="Good job",
            description="Great work today.",
        )
        notif = Notification.objects.filter(
            user=student_user,
            notification_type="OBSERVATION_CREATED",
        ).first()
        assert notif.link == "/observer"


# ── API Tests ──────────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestObservationAPI:
    """Tests for observation API endpoints"""

    URL = "/api/v1/courses/observations/"

    def test_teacher_can_create_observation(
        self, teacher_client, teacher_user, student_user, subject
    ):
        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "title": "Disrupting class",
                "description": "Student was disrupting.",
            },
        )
        assert response.status_code == 201
        assert response.data["category"] == "MISBEHAVIOR"
        assert response.data["title"] == "Disrupting class"
        assert response.data["teacher"] == teacher_user.id

    def test_teacher_can_create_without_subject(self, teacher_client, student_user):
        response = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "TARDINESS",
                "title": "Late arrival",
                "description": "Arrived late for school.",
            },
        )
        assert response.status_code == 201
        assert response.data["subject"] is None

    def test_student_cannot_create_observation(
        self, authenticated_client, teacher_user
    ):
        response = authenticated_client.post(
            self.URL,
            {
                "student_email": teacher_user.email,
                "category": "OTHER",
                "title": "Test",
                "description": "Should fail.",
            },
        )
        assert response.status_code == 403

    def test_student_sees_only_own_observations(
        self, student_user, teacher_user, subject, create_user
    ):
        # Use separate clients to avoid shared api_client conflicts
        teacher_cli = APIClient()
        teacher_cli.force_authenticate(user=teacher_user)
        student_cli = APIClient()
        student_cli.force_authenticate(user=student_user)

        # Create an observation via teacher
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "ABSENCE",
                "title": "Absent",
                "description": "Was absent.",
            },
        )
        # Create another student and observation
        other_student = User.objects.create(
            email="other@example.com",
            username="other@example.com",
            role="STUDENT",
            is_active=True,
            is_email_verified=True,
        )
        teacher_cli.post(
            self.URL,
            {
                "student_email": other_student.email,
                "category": "OTHER",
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
        # Create two observations
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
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
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": other_student.email,
                "category": "POSITIVE",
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
        teacher_cli = APIClient()
        teacher_cli.force_authenticate(user=teacher_user)
        tutor_cli = APIClient()
        tutor_cli.force_authenticate(user=tutor_user)

        # Observation for tutor's student
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_with_tutor.email,
                "subject": subject.id,
                "category": "TARDINESS",
                "title": "Late",
                "description": "Was late.",
            },
        )
        # Observation for another student (not tutor's)
        teacher_cli.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
                "title": "Other",
                "description": "Not tutor student.",
            },
        )
        response = tutor_cli.get(self.URL)
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["student_email_display"] == student_with_tutor.email

    def test_author_can_delete_observation(self, teacher_client, student_user, subject):
        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "title": "To delete",
                "description": "Will be deleted.",
            },
        )
        obs_id = res.data["id"]
        delete_res = teacher_client.delete(f"{self.URL}{obs_id}/")
        assert delete_res.status_code == 204

    def test_non_author_teacher_cannot_delete(
        self, teacher_client, student_user, subject, create_user, api_client
    ):
        # Create observation by teacher
        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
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
        api_client.force_authenticate(user=other_teacher)
        delete_res = api_client.delete(f"{self.URL}{obs_id}/")
        assert delete_res.status_code == 403

    def test_admin_can_delete_any_observation(
        self, teacher_client, admin_client, student_user, subject
    ):
        res = teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "ABSENCE",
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
                "title": "Test",
                "description": "Should fail.",
            },
        )
        assert response.status_code == 400

    def test_filter_by_category(self, teacher_client, student_user, subject):
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "MISBEHAVIOR",
                "title": "Bad",
                "description": "Bad behavior.",
            },
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "POSITIVE",
                "title": "Good",
                "description": "Good behavior.",
            },
        )
        response = teacher_client.get(f"{self.URL}?category=POSITIVE")
        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["category"] == "POSITIVE"

    def test_filter_by_subject(self, teacher_client, student_user, subject):
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "OTHER",
                "title": "With subject",
                "description": "Has subject.",
            },
        )
        teacher_client.post(
            self.URL,
            {
                "student_email": student_user.email,
                "category": "OTHER",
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
