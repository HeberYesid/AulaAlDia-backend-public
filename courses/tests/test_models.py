import pytest
from datetime import datetime, date, timezone
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from courses.models import (
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    CalendarEvent,
    Observation,
    Absence,
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
)
from accounts.models import Tenant

User = get_user_model()


@pytest.mark.django_db
class TestSubjectModel:
    """Tests for Subject model"""

    def test_create_subject(self, teacher_user):
        """Test creating a subject"""
        subject = Subject.objects.create(name="Mathematics", teacher=teacher_user)
        assert subject.name == "Mathematics"
        assert subject.code == Subject.build_internal_code(subject.id)
        assert subject.teacher == teacher_user

    def test_subject_str_representation(self, teacher_user):
        """Test string representation of subject"""
        subject = Subject.objects.create(
            name="Physics", code="PHY101", teacher=teacher_user
        )
        assert str(subject) == "PHY101 - Physics"

    def test_subject_rejects_equivalent_name_same_tenant(
        self, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Central", slug="colegio-central")
        assign_user_to_tenant(teacher_user, tenant)
        Subject.objects.create(name="Historia", tenant=tenant, teacher=teacher_user)

        with pytest.raises(ValidationError) as exc_info:
            Subject.objects.create(
                name="  história  ", tenant=tenant, teacher=teacher_user
            )

        assert "nombre igual o muy parecido" in str(exc_info.value)

    def test_subject_rejects_close_typo_same_tenant(
        self, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Colegio Norte", slug="colegio-norte")
        assign_user_to_tenant(teacher_user, tenant)
        Subject.objects.create(name="Historia", tenant=tenant, teacher=teacher_user)

        with pytest.raises(ValidationError) as exc_info:
            Subject.objects.create(name="Histora", tenant=tenant, teacher=teacher_user)

        assert "Historia" in str(exc_info.value)

    def test_subject_allows_same_name_in_other_tenant(self, teacher_user):
        tenant_one = Tenant.objects.create(name="Colegio Uno", slug="colegio-uno")
        tenant_two = Tenant.objects.create(name="Colegio Dos", slug="colegio-dos")
        Subject.objects.create(name="Historia", tenant=tenant_one, teacher=teacher_user)

        other_subject = Subject.objects.create(
            name="Historia",
            tenant=tenant_two,
            teacher=teacher_user,
        )

        assert other_subject.pk is not None


@pytest.mark.django_db
class TestEnrollmentModel:
    """Tests for Enrollment model"""

    def test_create_enrollment(self, student_user, teacher_user):
        """Test creating an enrollment"""
        subject = Subject.objects.create(
            name="Chemistry", code="CHEM101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        assert enrollment.student == student_user
        assert enrollment.subject == subject
        assert enrollment.created_at is not None

    def test_enrollment_str_representation(self, student_user, teacher_user):
        """Test string representation of enrollment"""
        subject = Subject.objects.create(
            name="Biology", code="BIO101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        assert student_user.email in str(enrollment)
        assert "BIO101" in str(enrollment)

    def test_enrollment_stats_no_exercises(self, student_user, teacher_user):
        """Test enrollment statistics with no exercises"""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        stats = enrollment.stats()
        assert stats["total_exercises"] == 0
        assert stats["graded_count"] == 0
        assert stats["submitted_count"] == 0
        assert stats["average_score"] == 0.0
        assert stats["grade"] == 0.0

    def test_enrollment_stats_all_scored(self, student_user, teacher_user):
        """Test enrollment statistics with scored results."""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        # Create exercises with scored results
        for i in range(5):
            exercise = Exercise.objects.create(
                subject=subject, name=f"Exercise {i}", order=i
            )
            StudentExerciseResult.objects.create(
                enrollment=enrollment,
                exercise=exercise,
                score=5.0,
                status=None,
            )

        stats = enrollment.stats()
        assert stats["total_exercises"] == 5
        assert stats["graded_count"] == 5
        assert stats["submitted_count"] == 0
        assert stats["average_score"] == 5.0
        assert stats["grade"] == 0.0

    def test_enrollment_stats_mixed_scores_average(self, student_user, teacher_user):
        """Test enrollment statistics average score calculation."""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        # Create 10 exercises: 3 with 3.0 and 7 with 2.0
        for i in range(3):
            exercise = Exercise.objects.create(
                subject=subject, name=f"Medium Score Exercise {i}", order=i
            )
            StudentExerciseResult.objects.create(
                enrollment=enrollment,
                exercise=exercise,
                score=3.0,
                status=None,
            )

        for i in range(7):
            exercise = Exercise.objects.create(
                subject=subject, name=f"Low Score Exercise {i}", order=i + 3
            )
            StudentExerciseResult.objects.create(
                enrollment=enrollment,
                exercise=exercise,
                score=2.0,
                status=None,
            )

        stats = enrollment.stats()
        assert stats["total_exercises"] == 10
        assert stats["graded_count"] == 10
        assert stats["submitted_count"] == 0
        assert stats["average_score"] == 2.3
        assert stats["grade"] == 0.0

    def test_enrollment_stats_manual_final_grade(self, student_user, teacher_user):
        """Test enrollment statistics with manual final grade."""
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        # Create 10 exercises: 7 high, 2 medium, 1 low
        for i in range(7):
            exercise = Exercise.objects.create(
                subject=subject, name=f"High Score Exercise {i}", order=i
            )
            StudentExerciseResult.objects.create(
                enrollment=enrollment,
                exercise=exercise,
                score=5.0,
                status=None,
            )

        for i in range(2):
            exercise = Exercise.objects.create(
                subject=subject, name=f"Medium Score Exercise {i}", order=i + 7
            )
            StudentExerciseResult.objects.create(
                enrollment=enrollment,
                exercise=exercise,
                score=3.5,
                status=None,
            )

        exercise = Exercise.objects.create(
            subject=subject, name="Low Score Exercise", order=9
        )
        StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=2.0,
            status=None,
        )

        enrollment.manual_final_grade = 4.2
        enrollment.save(update_fields=["manual_final_grade"])

        stats = enrollment.stats()
        assert stats["total_exercises"] == 10
        assert stats["graded_count"] == 10
        assert stats["submitted_count"] == 0
        assert stats["average_score"] == 4.4
        assert stats["grade"] == 4.2
        assert stats["has_manual_grade"] is True


@pytest.mark.django_db
class TestExerciseModel:
    """Tests for Exercise model"""

    def test_create_exercise(self, teacher_user):
        """Test creating an exercise"""
        subject = Subject.objects.create(
            name="History", code="HIST101", teacher=teacher_user
        )
        exercise = Exercise.objects.create(
            subject=subject, name="Ancient Rome Essay", order=1
        )
        assert exercise.name == "Ancient Rome Essay"
        assert exercise.subject == subject
        assert exercise.order == 1

    def test_exercise_str_representation(self, teacher_user):
        """Test string representation of exercise"""
        subject = Subject.objects.create(
            name="Literature", code="LIT101", teacher=teacher_user
        )
        exercise = Exercise.objects.create(
            subject=subject, name="Poetry Analysis", order=1
        )
        assert "Poetry Analysis" in str(exercise)
        assert "LIT101" in str(exercise)


@pytest.mark.django_db
class TestStudentExerciseResultModel:
    """Tests for StudentExerciseResult model"""

    def test_create_result(self, student_user, teacher_user):
        """Test creating an exercise result"""
        subject = Subject.objects.create(
            name="Computer Science", code="CS101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(
            subject=subject, name="Programming Task", order=1
        )
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.0,
            status=None,
        )
        assert result.enrollment == enrollment
        assert result.exercise == exercise
        assert float(result.score) == 4.0

    def test_result_statuses(self, student_user, teacher_user):
        """Test submitted and scored result states"""
        subject = Subject.objects.create(
            name="Art", code="ART101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)

        submitted_result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=Exercise.objects.create(
                subject=subject,
                name="Task Submitted",
                order=1,
            ),
            status=StudentExerciseResult.Status.SUBMITTED,
            score=None,
        )
        scored_result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=Exercise.objects.create(
                subject=subject,
                name="Task Scored",
                order=2,
            ),
            status=None,
            score=3.8,
        )
        assert submitted_result.status == StudentExerciseResult.Status.SUBMITTED
        assert scored_result.status is None
        assert float(scored_result.score) == 3.8

    def test_result_str_representation(self, student_user, teacher_user):
        """Test string representation of result"""
        subject = Subject.objects.create(
            name="Music", code="MUS101", teacher=teacher_user
        )
        enrollment = Enrollment.objects.create(student=student_user, subject=subject)
        exercise = Exercise.objects.create(
            subject=subject, name="Compose a Song", order=1
        )
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.6,
            status=None,
        )
        assert "Compose a Song" in str(result)
        assert student_user.email in str(result)
        assert "4.6" in str(result)


@pytest.mark.django_db
class TestTenantPropagationModels:
    def test_enrollment_copies_tenant_from_subject(self, teacher_user, student_user):
        tenant = Tenant.objects.create(name="Tenant A", slug="tenant-a")
        subject = Subject.objects.create(
            name="Math",
            code="MATH-T1",
            teacher=teacher_user,
            tenant=tenant,
        )

        enrollment = Enrollment.objects.create(subject=subject, student=student_user)

        assert enrollment.tenant_id == tenant.id

    def test_exercise_copies_tenant_from_subject(self, teacher_user):
        tenant = Tenant.objects.create(name="Tenant B", slug="tenant-b")
        subject = Subject.objects.create(
            name="Physics",
            code="PHY-T1",
            teacher=teacher_user,
            tenant=tenant,
        )

        exercise = Exercise.objects.create(subject=subject, name="Lab 1", order=1)

        assert exercise.tenant_id == tenant.id

    def test_result_copies_tenant_from_enrollment(self, teacher_user, student_user):
        tenant = Tenant.objects.create(name="Tenant C", slug="tenant-c")
        subject = Subject.objects.create(
            name="Biology",
            code="BIO-T1",
            teacher=teacher_user,
            tenant=tenant,
        )
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)
        exercise = Exercise.objects.create(subject=subject, name="Quiz 1", order=1)

        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.5,
            status=None,
        )

        assert result.tenant_id == tenant.id

    def test_calendar_event_copies_tenant_from_subject(self, teacher_user):
        tenant = Tenant.objects.create(name="Tenant D", slug="tenant-d")
        subject = Subject.objects.create(
            name="Chemistry",
            code="CHEM-T1",
            teacher=teacher_user,
            tenant=tenant,
        )

        event = CalendarEvent.objects.create(
            subject=subject,
            title="Examen parcial",
            start_time=datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 3, 10, 11, 0, tzinfo=timezone.utc),
        )

        assert event.tenant_id == tenant.id

    def test_observation_and_absence_copy_tenant(self, teacher_user, student_user):
        tenant = Tenant.objects.create(name="Tenant E", slug="tenant-e")
        subject = Subject.objects.create(
            name="History",
            code="HIS-T1",
            teacher=teacher_user,
            tenant=tenant,
        )
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)

        observation = Observation.objects.create(
            teacher=teacher_user,
            student=student_user,
            subject=subject,
            title="Observación",
            description="Descripción",
        )
        absence = Absence.objects.create(
            enrollment=enrollment,
            date=date(2026, 3, 2),
            recorded_by=teacher_user,
        )

        assert observation.tenant_id == tenant.id
        assert absence.tenant_id == tenant.id

    def test_bulletin_entry_copies_tenant_from_bulletin_or_enrollment(
        self, teacher_user, student_user
    ):
        tenant = Tenant.objects.create(name="Tenant F", slug="tenant-f")
        subject = Subject.objects.create(
            name="Math",
            code="MTH-T9",
            teacher=teacher_user,
            tenant=tenant,
        )
        enrollment = Enrollment.objects.create(subject=subject, student=student_user)
        period = AcademicPeriod.objects.create(year=2026, period_number=1)
        bulletin = Bulletin.objects.create(
            tenant=tenant,
            student=student_user,
            academic_period=period,
        )

        entry = BulletinEntry.objects.create(
            bulletin=bulletin,
            enrollment=enrollment,
            grade=4.2,
        )

        assert entry.tenant_id == tenant.id
