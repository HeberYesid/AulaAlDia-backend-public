"""
Comprehensive tests for courses serializers.
Phase 3: Serializer validation testing for courses app.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.exceptions import ValidationError
from unittest.mock import MagicMock

from courses.serializers import (
    SubjectSerializer,
    EnrollmentSerializer,
    ExerciseSerializer,
    StudentExerciseResultSerializer,
    CSVUploadSerializer,
    NotificationSerializer,
    CalendarEventSerializer,
)
from courses.models import (
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    CalendarEvent,
)
from courses.models_curriculum import GradeLevel, CourseSection, Course
from accounts.models import Tenant
from notifications.models import Notification

User = get_user_model()


def _create_course_for_tenant(tenant, *, suffix="base"):
    grade = GradeLevel.objects.create(tenant=tenant, name=f"G-{suffix}", order=1)
    section = CourseSection.objects.create(tenant=tenant, name=f"S-{suffix}")
    return Course.objects.create(
        tenant=tenant,
        grade_level=grade,
        section=section,
        display_name=f"Curso-{suffix}",
    )


@pytest.mark.django_db
class TestSubjectSerializer:
    """Test SubjectSerializer"""

    def test_serialize_subject(self, teacher_user):
        """Test serializing a subject"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        serializer = SubjectSerializer(subject)
        data = serializer.data

        assert data["name"] == "Math"
        assert data["code"] == "MATH101"
        assert data["teacher"]["id"] == teacher_user.id
        assert data["teacher"]["email"] == teacher_user.email
        assert "enrollments_count" in data

    def test_enrollments_count(self, teacher_user, student_user):
        """Test enrollments_count field"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        # Create enrollments
        Enrollment.objects.create(subject=subject, student=student_user)

        serializer = SubjectSerializer(subject)
        assert serializer.data["enrollments_count"] == 1

    def test_create_subject_uses_teacher_id(self, admin_user, teacher_user, assign_user_to_tenant):
        """Test that create requires teacher_id and assigns that teacher."""
        tenant = Tenant.objects.create(name="Tenant Subject Create", slug="tenant-subject-create")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="create")

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        data = {
            "name": "Physics",
            "teacher_id": teacher_user.id,
            "course_id": course.id,
        }

        serializer = SubjectSerializer(data=data, context={"request": request})
        assert serializer.is_valid(), serializer.errors

        subject = serializer.save()
        assert subject.teacher == teacher_user
        assert subject.name == "Physics"
        assert subject.code == Subject.build_internal_code(subject.id)

    def test_teacher_field_is_read_only(self):
        """Test that teacher field cannot be set directly"""
        data = {
            "name": "Chemistry",
            "teacher": 999,  # Should be ignored
        }

        serializer = SubjectSerializer(data=data)
        # teacher remains read_only in output serializer contract.
        assert "teacher" not in serializer.fields or serializer.fields["teacher"].read_only

    def test_create_subject_requires_teacher_id(
        self,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Tenant Subject Teacher Required", slug="tenant-subj-t-required"
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="required")

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = SubjectSerializer(
            data={"name": "Biology", "course_id": course.id},
            context={"request": request},
        )

        assert not serializer.is_valid()
        assert "teacher_id" in serializer.errors

    def test_create_subject_requires_course_id(
        self,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Tenant Subject Course Required", slug="tenant-subj-c-required"
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = SubjectSerializer(
            data={"name": "Biology", "teacher_id": teacher_user.id},
            context={"request": request},
        )

        assert not serializer.is_valid()
        assert "course_id" in serializer.errors

    def test_create_subject_respects_tenant_subject_quota(
        self, admin_user, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Tenant Plan Subject",
            slug="tenant-plan-subject",
            max_subjects=1,
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="quota")
        Subject.objects.create(
            tenant=tenant,
            name="Materia existente",
            code="SUB-001",
            teacher=teacher_user,
        )

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        data = {
            "name": "Nueva materia",
            "teacher_id": teacher_user.id,
            "course_id": course.id,
        }
        serializer = SubjectSerializer(data=data, context={"request": request})
        assert serializer.is_valid(), serializer.errors

        with pytest.raises(ValidationError) as exc_info:
            serializer.save()

        assert "límite de materias" in str(exc_info.value)

    def test_create_subject_rejects_equivalent_name(
        self, admin_user, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Tenant Subject Name",
            slug="tenant-subject-name",
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="name")
        Subject.objects.create(
            tenant=tenant,
            name="Historia",
            teacher=teacher_user,
            course=course,
        )

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = SubjectSerializer(
            data={
                "name": "história",
                "teacher_id": teacher_user.id,
                "course_id": course.id,
            },
            context={"request": request},
        )

        assert not serializer.is_valid()
        assert "nombre igual o muy parecido" in str(serializer.errors)

    def test_create_subject_rejects_close_typo(
        self, admin_user, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Tenant Subject Typo",
            slug="tenant-subject-typo",
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="typo")
        Subject.objects.create(
            tenant=tenant,
            name="Historia",
            teacher=teacher_user,
            course=course,
        )

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = SubjectSerializer(
            data={
                "name": "Histora",
                "teacher_id": teacher_user.id,
                "course_id": course.id,
            },
            context={"request": request},
        )

        assert not serializer.is_valid()
        assert "Historia" in str(serializer.errors)

    def test_create_subject_allows_equivalent_name_in_different_course(
        self, admin_user, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Tenant Subject Duplicate Across Courses",
            slug="tenant-subject-dup-courses",
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)

        first_course = _create_course_for_tenant(tenant, suffix="dup-a")
        second_course = _create_course_for_tenant(tenant, suffix="dup-b")

        Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            teacher=teacher_user,
            course=first_course,
        )

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = SubjectSerializer(
            data={
                "name": "matematicas",
                "teacher_id": teacher_user.id,
                "course_id": second_course.id,
            },
            context={"request": request},
        )

        assert serializer.is_valid(), serializer.errors


@pytest.mark.django_db
class TestEnrollmentSerializer:
    """Test EnrollmentSerializer validation and creation"""

    def test_serialize_enrollment(self, teacher_user, student_user):
        """Test serializing an enrollment"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)

        serializer = EnrollmentSerializer(enrollment)
        data = serializer.data

        assert data["subject"] == subject.id
        assert data["student"]["id"] == student_user.id
        assert data["student"]["email"] == student_user.email

    def test_validate_email_normalization(self, teacher_user):
        """Test that email is normalized to lowercase"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": "TeSt@TeSt.CoM"}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        assert serializer.is_valid(), serializer.errors
        assert serializer.validated_data["student_email"] == "test@test.com"

    def test_validate_empty_email_fails(self, teacher_user):
        """Test that empty email raises validation error"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": ""}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        with pytest.raises(ValidationError) as exc_info:
            serializer.is_valid(raise_exception=True)

        # The actual error message is from DRF's blank validation
        assert "no puede estar en blanco" in str(exc_info.value) or "email" in str(exc_info.value)

    def test_validate_requires_subject_in_context(self, teacher_user):
        """Test that validation fails if subject is not in context"""
        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": "student@test.com"}

        serializer = EnrollmentSerializer(
            data=data,
            context={"request": request},  # No subject
        )

        with pytest.raises(ValidationError) as exc_info:
            serializer.is_valid(raise_exception=True)

        assert "no encontrada" in str(exc_info.value)

    def test_validate_requires_authenticated_user(self, teacher_user):
        """Test that validation fails if user is not authenticated"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        data = {"student_email": "student@test.com"}

        serializer = EnrollmentSerializer(
            data=data,
            context={"subject": subject},  # No request
        )

        with pytest.raises(ValidationError) as exc_info:
            serializer.is_valid(raise_exception=True)

        assert "no autenticado" in str(exc_info.value)

    def test_validate_student_cannot_enroll(self, student_user, teacher_user):
        """Test that students cannot enroll others"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        request = MagicMock()
        request.user = student_user

        data = {"student_email": "other@test.com"}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        with pytest.raises(ValidationError) as exc_info:
            serializer.is_valid(raise_exception=True)

        assert "permisos" in str(exc_info.value).lower()

    def test_validate_teacher_can_only_enroll_in_own_subject(self, create_user):
        """Test that teachers can only enroll students in their own subjects"""
        teacher1 = create_user(email="t1@test.com", username="t1@test.com", role=User.Roles.TEACHER)
        teacher2 = create_user(email="t2@test.com", username="t2@test.com", role=User.Roles.TEACHER)

        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher1)

        request = MagicMock()
        request.user = teacher2  # Different teacher

        data = {"student_email": "student@test.com"}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        with pytest.raises(ValidationError) as exc_info:
            serializer.is_valid(raise_exception=True)

        assert "dueño" in str(exc_info.value)

    def test_create_enrollment_creates_new_user(self, teacher_user):
        """Test creating enrollment with new student"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": "newstudent@test.com"}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        assert serializer.is_valid(), serializer.errors
        enrollment = serializer.save()

        assert enrollment.student.email == "newstudent@test.com"
        assert enrollment.student.role == User.Roles.STUDENT
        assert enrollment.subject == subject

    def test_create_enrollment_existing_user(self, teacher_user, student_user):
        """Test creating enrollment with existing student"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": student_user.email}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        assert serializer.is_valid()
        enrollment = serializer.save()

        assert enrollment.student == student_user

    def test_create_enrollment_duplicate_fails(self, teacher_user, student_user):
        """Test that duplicate enrollment raises error"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        # Create first enrollment
        Enrollment.objects.create(subject=subject, student=student_user)

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": student_user.email}

        serializer = EnrollmentSerializer(
            data=data, context={"request": request, "subject": subject}
        )

        assert serializer.is_valid()

        with pytest.raises(ValidationError) as exc_info:
            serializer.save()

        assert "ya está inscrito" in str(exc_info.value)

    def test_create_enrollment_respects_tenant_student_quota(
        self, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(
            name="Tenant Plan Student",
            slug="tenant-plan-student",
            max_students=1,
        )
        assign_user_to_tenant(teacher_user, tenant)

        existing_student = User.objects.create_user(
            username="existing@student.test",
            email="existing@student.test",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(existing_student, tenant)
        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH-Q1",
            teacher=teacher_user,
        )
        Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=existing_student,
        )

        request = MagicMock()
        request.user = teacher_user

        data = {"student_email": "new.student@test.com"}
        serializer = EnrollmentSerializer(
            data=data,
            context={"request": request, "subject": subject},
        )
        assert serializer.is_valid(), serializer.errors

        with pytest.raises(ValidationError) as exc_info:
            serializer.save()

        assert "límite de estudiantes" in str(exc_info.value)


@pytest.mark.django_db
class TestExerciseSerializer:
    """Test ExerciseSerializer"""

    def test_serialize_exercise(self, teacher_user):
        """Test serializing an exercise"""
        from django.utils import timezone
        from datetime import timedelta

        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(
            subject=subject,
            name="Homework 1",
            order=1,
            deadline=timezone.now() + timedelta(days=7),
        )

        serializer = ExerciseSerializer(exercise)
        data = serializer.data

        assert data["name"] == "Homework 1"
        assert data["order"] == 1
        assert data["subject"] == subject.id
        assert "deadline_status" in data
        assert "days_until_deadline" in data
        assert "is_overdue" in data

    def test_deadline_fields(self, teacher_user):
        """Test computed deadline fields"""
        from django.utils import timezone
        from datetime import timedelta

        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(
            subject=subject,
            name="Homework 1",
            order=1,
            deadline=timezone.now() + timedelta(days=5),
        )

        serializer = ExerciseSerializer(exercise)
        data = serializer.data

        assert data["is_overdue"] is False
        # Days can be 4 or 5 depending on time of execution
        assert data["days_until_deadline"] in [4, 5]
        # Status can be in different cases
        assert data["deadline_status"].upper() in [
            "UPCOMING",
            "SOON",
            "OVERDUE",
            "NO DEADLINE",
        ]


@pytest.mark.django_db
class TestStudentExerciseResultSerializer:
    """Test StudentExerciseResultSerializer"""

    def test_serialize_result(self, teacher_user, student_user):
        """Test serializing a student exercise result"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(subject=subject, name="Homework 1", order=1)
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.7,
            status=None,
        )

        serializer = StudentExerciseResultSerializer(result)
        data = serializer.data

        assert data["student_email"] == student_user.email
        assert data["exercise_name"] == "Homework 1"
        assert data["subject_id"] == subject.id
        assert data["status"] is None
        assert float(data["score"]) == 4.7
        assert "student_name" in data

    def test_student_name_field(self, teacher_user, create_user):
        """Test student_name computed field"""
        student = create_user(
            email="student@test.com",
            username="student@test.com",
            first_name="John",
            last_name="Doe",
            role=User.Roles.STUDENT,
        )

        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(subject=subject, name="Homework 1", order=1)
        enrollment = Enrollment.objects.create(subject=subject, student=student)
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.0,
            status=None,
        )

        serializer = StudentExerciseResultSerializer(result)
        assert serializer.data["student_name"] == "John Doe"

    def test_read_only_fields(self, teacher_user, student_user):
        """Test that certain fields are read-only"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(subject=subject, name="Homework 1", order=1)
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=2.5,
            status=None,
        )

        # Try to update with read-only fields
        data = {
            "score": 4.4,
            "status": None,
            "enrollment": 999,  # Should be ignored
            "exercise": 999,  # Should be ignored
        }

        serializer = StudentExerciseResultSerializer(result, data=data, partial=True)
        assert serializer.is_valid()

        updated_result = serializer.save()
        assert float(updated_result.score) == 4.4
        assert updated_result.enrollment == enrollment  # Not changed
        assert updated_result.exercise == exercise  # Not changed


@pytest.mark.django_db
class TestCSVUploadSerializer:
    """Test CSVUploadSerializer"""

    def test_validate_file_field(self):
        """Test that file field is required"""
        serializer = CSVUploadSerializer(data={})
        assert not serializer.is_valid()
        assert "file" in serializer.errors

    def test_valid_file(self):
        """Test with valid file"""
        from django.core.files.uploadedfile import SimpleUploadedFile

        csv_content = b"email,first_name,last_name\ntest@test.com,Test,User"
        csv_file = SimpleUploadedFile("test.csv", csv_content, content_type="text/csv")

        serializer = CSVUploadSerializer(data={"file": csv_file})
        assert serializer.is_valid(), serializer.errors


@pytest.mark.django_db
class TestNotificationSerializer:
    """Test NotificationSerializer"""

    def test_serialize_notification(self, student_user):
        """Test serializing a notification"""
        notification = Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="Test Notification",
            message="This is a test",
            link_url="/test",
        )

        serializer = NotificationSerializer(notification)
        data = serializer.data

        assert data["title"] == "Test Notification"
        assert data["message"] == "This is a test"
        assert data["notification_type"] == Notification.Type.GENERAL
        assert data["link"] == "/test"
        assert data["is_read"] is False
        assert "time_ago" in data

    def test_time_ago_field_recent(self, student_user):
        """Test time_ago field for recent notification"""
        notification = Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="Recent",
            message="Just now",
        )

        serializer = NotificationSerializer(notification)
        # Should be "Hace un momento" or similar
        assert "Hace" in serializer.data["time_ago"] or "momento" in serializer.data["time_ago"]

    def test_time_ago_field_old(self, student_user):
        """Test time_ago field for old notification"""
        from django.utils import timezone
        from datetime import timedelta

        notification = Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="Old",
            message="Long ago",
        )

        # Manually set created_at to past
        notification.created_at = timezone.now() - timedelta(days=10)
        notification.save()

        serializer = NotificationSerializer(notification)
        # Should show date format
        assert "/" in serializer.data["time_ago"]


@pytest.mark.django_db
class TestCalendarEventSerializer:
    def test_create_institutional_calendar_event_defaults_to_other(self, admin_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(
            name="Tenant Calendar Institutional",
            slug="tenant-calendar-institutional",
        )
        assign_user_to_tenant(admin_user, tenant)

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = CalendarEventSerializer(
            data={
                "title": "Reunión institucional",
                "description": "Agenda",
                "start_time": "2026-06-10T10:00:00Z",
                "end_time": "2026-06-10T11:00:00Z",
                "target_scope": "ALL",
                "target_roles": [],
                "target_courses": [],
            },
            context={"request": request},
        )

        assert serializer.is_valid(), serializer.errors

        event = serializer.save(tenant=tenant)

        assert event.event_type == CalendarEvent.EventType.OTHER
        assert event.target_scope == CalendarEvent.TargetScope.ALL
        assert event.target_roles == []
        assert event.target_courses.count() == 0

    def test_create_calendar_event_with_course_scope(self, admin_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(
            name="Tenant Calendar Serializer",
            slug="tenant-calendar-serializer",
        )
        assign_user_to_tenant(admin_user, tenant)
        course = _create_course_for_tenant(tenant, suffix="calendar")

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = CalendarEventSerializer(
            data={
                "title": "Reunión de curso",
                "description": "Agenda",
                "start_time": "2026-06-10T10:00:00Z",
                "end_time": "2026-06-10T11:00:00Z",
                "target_scope": "COURSES",
                "target_roles": [],
                "target_courses": [course.id],
            },
            context={"request": request},
        )

        assert serializer.is_valid(), serializer.errors

        event = serializer.save(tenant=tenant)

        assert event.target_scope == CalendarEvent.TargetScope.COURSES
        assert list(event.target_courses.values_list("id", flat=True)) == [course.id]

    def test_create_calendar_event_rejects_course_scope_without_courses(
        self,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Tenant Calendar Serializer Fail",
            slug="tenant-calendar-serializer-fail",
        )
        assign_user_to_tenant(admin_user, tenant)

        request = MagicMock()
        request.user = admin_user
        request.headers = {"X-Tenant-ID": str(tenant.public_id)}
        request.query_params = {}

        serializer = CalendarEventSerializer(
            data={
                "title": "Reunión",
                "description": "Agenda",
                "start_time": "2026-06-10T10:00:00Z",
                "end_time": "2026-06-10T11:00:00Z",
                "target_scope": "COURSES",
                "target_roles": [],
                "target_courses": [],
            },
            context={"request": request},
        )

        assert not serializer.is_valid()
        assert "target_courses" in serializer.errors
