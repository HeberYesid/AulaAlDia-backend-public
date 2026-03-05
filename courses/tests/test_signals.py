import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile

from courses.models import Subject, Enrollment, Exercise, StudentExerciseResult
from notifications.models import Notification

User = get_user_model()


@pytest.mark.django_db
class TestEnrollmentSignals:
    """Tests for enrollment-related signals"""

    def test_enrollment_creates_notifications(self, student_user, teacher_user):
        """Test that creating enrollment creates notifications for both student and teacher"""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )

        # Clear any existing notifications
        Notification.objects.all().delete()

        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        # Should create 2 notifications: one for student, one for teacher
        notifications = Notification.objects.all()
        assert notifications.count() == 2

        student_notif = Notification.objects.filter(recipient=student_user).first()
        assert student_notif is not None
        assert (
            "inscrito" in student_notif.title.lower()
            or "enrollment" in student_notif.title.lower()
        )

        teacher_notif = Notification.objects.filter(recipient=teacher_user).first()
        assert teacher_notif is not None


@pytest.mark.django_db
class TestResultSignals:
    """Tests for student result-related signals"""

    def test_result_create_notification(self, student_user, teacher_user):
        """Test that creating a result creates notification"""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)

        # Clear notifications
        Notification.objects.all().delete()

        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.8,
            status=None,
        )

        # Should create notification
        notifications = Notification.objects.filter(recipient=student_user)
        assert notifications.count() > 0

    def test_result_update_notification(self, student_user, teacher_user):
        """Test that updating a result creates notification"""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)

        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=3.0,
            status=None,
        )

        # Clear notifications
        Notification.objects.all().delete()

        # Update result
        result.score = 4.5
        result.status = None
        result.save()

        # Should create notification
        notifications = Notification.objects.filter(recipient=student_user)
        assert notifications.count() > 0


@pytest.mark.django_db
class TestSubjectSignals:
    """Tests for subject-related signals"""

    def test_subject_delete_cascades(self, student_user, teacher_user):
        """Test that deleting subject deletes related enrollments and results"""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(subject=subject, name="Exercise 1", order=1)
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.2,
            status=None,
        )

        result_id = result.id
        enrollment_id = enrollment.id

        # Delete subject
        subject.delete()

        # Enrollment and result should be deleted
        assert not Enrollment.objects.filter(id=enrollment_id).exists()
        assert not StudentExerciseResult.objects.filter(id=result_id).exists()


@pytest.mark.django_db
class TestFileLifecycleSignals:
    def test_replacing_exercise_attachment_deletes_previous_file(
        self, settings, tmp_path, teacher_user
    ):
        settings.MEDIA_ROOT = str(tmp_path)

        subject = Subject.objects.create(
            name="Storage Math", code="STR101", teacher=teacher_user
        )
        exercise = Exercise.objects.create(
            subject=subject,
            name="Guide",
            order=1,
            attachment=SimpleUploadedFile(
                "guide-v1.pdf", b"old-content", content_type="application/pdf"
            ),
        )

        old_name = exercise.attachment.name
        assert exercise.attachment.storage.exists(old_name)

        exercise.attachment = SimpleUploadedFile(
            "guide-v2.pdf", b"new-content", content_type="application/pdf"
        )
        exercise.save()

        assert not exercise.attachment.storage.exists(old_name)
        assert exercise.attachment.storage.exists(exercise.attachment.name)

    def test_deleting_submission_result_removes_submission_file(
        self, settings, tmp_path, teacher_user, student_user
    ):
        settings.MEDIA_ROOT = str(tmp_path)

        subject = Subject.objects.create(
            name="Storage Physics", code="STR201", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)
        exercise = Exercise.objects.create(subject=subject, name="Lab", order=1)

        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            status="SUBMITTED",
            submission_file=SimpleUploadedFile(
                "lab.pdf", b"submission-content", content_type="application/pdf"
            ),
        )

        file_name = result.submission_file.name
        storage = result.submission_file.storage
        assert storage.exists(file_name)

        result.delete()

        assert not storage.exists(file_name)
