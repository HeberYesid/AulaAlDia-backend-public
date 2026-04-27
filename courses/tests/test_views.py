import pytest
import io
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from courses.models import (
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    SchoolYear,
    AcademicPeriod,
)
from courses.models_curriculum import (
    GradeLevel,
    CourseSection,
    Course,
    Curriculum,
    CurriculumSubject,
    CourseSubject,
)
from accounts.models import Tenant
from courses.serializers import SubjectSerializer
from courses.views.subjects import SubjectViewSet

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
    today = timezone.localdate()
    school_year = SchoolYear.objects.create(
        tenant=tenant,
        start_date=today.replace(month=1, day=1),
        end_date=today.replace(month=12, day=31),
        enrollment_open_date=today.replace(month=1, day=10),
        enrollment_close_date=today.replace(month=3, day=10),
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
        start_date=today - timezone.timedelta(days=5),
        end_date=today + timezone.timedelta(days=5),
        is_closed=False,
        created_by=created_by,
    )
    return school_year, period


@pytest.mark.django_db
class TestSubjectViewSetAdvanced:
    """Advanced tests for SubjectViewSet"""

    def test_subject_list_prefetches_course_tree(
        self,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Views Subject Query", slug="views-subject-query")
        assign_user_to_tenant(teacher_user, tenant)
        school_year, _ = _create_active_school_year_and_period(tenant, created_by=teacher_user)
        course = _create_course(tenant, school_year=school_year)

        Subject.objects.create(
            tenant=tenant,
            name="Math 1",
            code="MATH-1",
            teacher=teacher_user,
            course=course,
        )
        Subject.objects.create(
            tenant=tenant,
            name="Math 2",
            code="MATH-2",
            teacher=teacher_user,
            course=course,
        )

        request = APIRequestFactory().get(
            reverse("subject-list"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        request.user = teacher_user

        view = SubjectViewSet()
        view.request = request
        view.action = "list"

        queryset = view.get_queryset().order_by("id")[:2]

        with CaptureQueriesContext(connection) as ctx:
            data = SubjectSerializer(queryset, many=True, context={"request": request}).data

        sql_statements = [query["sql"].lower() for query in ctx.captured_queries]
        assert len(data) == 2
        assert not any('from "courses_course"' in sql for sql in sql_statements)
        assert not any('from "courses_gradelevel"' in sql for sql in sql_statements)
        assert not any('from "courses_schoolyear"' in sql for sql in sql_statements)

    def test_subject_list_uses_annotated_tutor_enrollment_count(
        self,
        teacher_user,
        tutor_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Views Subject Tutor", slug="views-subject-tutor")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(tutor_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        school_year, _ = _create_active_school_year_and_period(tenant, created_by=teacher_user)
        course = _create_course(tenant, school_year=school_year)

        first_subject = Subject.objects.create(
            tenant=tenant,
            name="Tutor Algebra",
            code="TUTOR-ALG-1",
            teacher=teacher_user,
            course=course,
        )
        second_subject = Subject.objects.create(
            tenant=tenant,
            name="Tutor Geography",
            code="TUTOR-GEO-2",
            teacher=teacher_user,
            course=course,
        )

        Enrollment.objects.create(tenant=tenant, subject=first_subject, student=student_user)
        Enrollment.objects.create(tenant=tenant, subject=second_subject, student=student_user)

        request = APIRequestFactory().get(
            reverse("subject-list"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        request.user = tutor_user

        view = SubjectViewSet()
        view.request = request
        view.action = "list"

        queryset = view.get_queryset().order_by("id")[:2]

        with CaptureQueriesContext(connection) as ctx:
            data = SubjectSerializer(queryset, many=True, context={"request": request}).data

        sql_statements = [query["sql"].lower() for query in ctx.captured_queries]
        assert [item["enrollments_count"] for item in data] == [1, 1]
        assert (
            sum('from "courses_enrollment"' in sql and "count(" in sql for sql in sql_statements)
            == 0
        )

    def test_teacher_cannot_create_subject(self, teacher_client, teacher_user):
        """Test that teacher cannot create subject"""
        url = reverse("subject-list")
        data = {
            "name": "Advanced Math",
            "teacher_id": teacher_user.id,
            "code": "MATH201",
            "description": "Advanced topics",
        }
        response = teacher_client.post(url, data, format="json")

        assert response.status_code == 403

    def test_admin_can_create_subject_with_teacher(
        self,
        admin_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Views Subject Create", slug="views-subject-create")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        course = _create_course(tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        url = reverse("subject-list")
        data = {
            "name": "Advanced Math",
            "teacher_id": teacher_user.id,
            "course_id": course.id,
        }
        response = admin_client.post(url, data, format="json")

        assert response.status_code == 201
        subject = Subject.objects.get(name="Advanced Math")
        assert subject.teacher == teacher_user

    def test_student_cannot_create_subject(self, authenticated_client, student_user):
        """Test that student cannot create subjects"""
        url = reverse("subject-list")
        data = {"name": "Math", "code": "MATH101", "description": "Basic math"}
        response = authenticated_client.post(url, data, format="json")

        assert response.status_code == 403

    def test_teacher_cannot_update_own_subject(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        """Test that teacher cannot update their own subject"""
        tenant = Tenant.objects.create(name="Views Subject A", slug="views-subject-a")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        url = reverse("subject-detail", kwargs={"pk": subject.pk})
        data = {"name": "Updated Math"}
        response = teacher_client.patch(url, data, format="json")

        assert response.status_code == 403
        subject.refresh_from_db()
        assert subject.name == "Math"

    def test_teacher_cannot_update_other_teacher_subject(self, teacher_client, create_user):
        """Test that teacher cannot update another teacher's subject."""
        other_teacher = create_user(
            email="other@test.com", username="other@test.com", role=User.Roles.TEACHER
        )
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=other_teacher)

        url = reverse("subject-detail", kwargs={"pk": subject.pk})
        data = {"name": "Hacked Math"}
        response = teacher_client.patch(url, data, format="json")

        assert response.status_code == 403

    def test_admin_can_update_any_subject(
        self,
        admin_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        """Test that admin can update any subject"""
        tenant = Tenant.objects.create(name="Views Subject B", slug="views-subject-b")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        url = reverse("subject-detail", kwargs={"pk": subject.pk})
        data = {"name": "Admin Updated Math"}
        response = admin_client.patch(url, data, format="json")

        assert response.status_code == 200
        subject.refresh_from_db()
        assert subject.name == "Admin Updated Math"

    def test_teacher_cannot_delete_own_subject(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Views Subject Delete", slug="views-subject-delete")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        url = reverse("subject-detail", kwargs={"pk": subject.pk})
        response = teacher_client.delete(url)

        assert response.status_code == 403
        assert Subject.objects.filter(pk=subject.pk).exists()

    def test_get_subject_enrollments(
        self, teacher_client, teacher_user, create_user, assign_user_to_tenant
    ):
        """Test getting enrollments for a subject"""
        tenant = Tenant.objects.create(name="Views Subject C", slug="views-subject-c")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student1 = create_user(email="s1@test.com", username="s1@test.com", role=User.Roles.STUDENT)
        student2 = create_user(email="s2@test.com", username="s2@test.com", role=User.Roles.STUDENT)
        assign_user_to_tenant(student1, tenant)
        assign_user_to_tenant(student2, tenant)

        Enrollment.objects.create(tenant=tenant, subject=subject, student=student1)
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student2)

        url = reverse("subject-enrollments", kwargs={"pk": subject.pk})
        response = teacher_client.get(url)

        assert response.status_code == 200
        assert response.data["count"] == 2

    def test_admin_get_subject_enrollments_list(
        self,
        admin_client,
        admin_user,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Subject Admin List", slug="views-subject-admin-list"
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student1 = create_user(
            email="s1-admin@test.com", username="s1-admin@test.com", role=User.Roles.STUDENT
        )
        student2 = create_user(
            email="s2-admin@test.com", username="s2-admin@test.com", role=User.Roles.STUDENT
        )
        assign_user_to_tenant(student1, tenant)
        assign_user_to_tenant(student2, tenant)

        Enrollment.objects.create(tenant=tenant, subject=subject, student=student1)
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student2)

        url = reverse("subject-enrollments", kwargs={"pk": subject.pk})
        response = admin_client.get(url)

        assert response.status_code == 200
        assert isinstance(response.data, list)
        assert len(response.data) == 2

    def test_subject_dashboard(
        self, teacher_client, teacher_user, create_user, assign_user_to_tenant
    ):
        """Test subject dashboard with statistics"""
        tenant = Tenant.objects.create(name="Views Subject D", slug="views-subject-d")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Exercise 1",
            order=1,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            score=4.8,
            status=None,
        )

        url = reverse("subject-dashboard", kwargs={"pk": subject.pk})
        response = teacher_client.get(url)

        assert response.status_code == 200
        assert "enrollments" in response.data
        assert "aggregates" in response.data
        assert response.data["total_exercises"] == 1

    def test_subject_dashboard_batch(
        self, teacher_client, teacher_user, create_user, assign_user_to_tenant
    ):
        """Test subject dashboard batch endpoint returns per-subject aggregates"""
        tenant = Tenant.objects.create(name="Views Subject Batch", slug="views-subject-batch")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject_math = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        subject_science = Subject.objects.create(
            tenant=tenant,
            name="Science",
            code="SCI101",
            teacher=teacher_user,
        )

        student_a = create_user(
            email="batch-a@test.com",
            username="batch-a@test.com",
            role=User.Roles.STUDENT,
        )
        student_b = create_user(
            email="batch-b@test.com",
            username="batch-b@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student_a, tenant)
        assign_user_to_tenant(student_b, tenant)

        Enrollment.objects.create(
            tenant=tenant,
            subject=subject_math,
            student=student_a,
            manual_final_grade=4.0,
        )
        Enrollment.objects.create(
            tenant=tenant,
            subject=subject_science,
            student=student_b,
            manual_final_grade=2.5,
        )

        url = reverse("subject-dashboard-batch")
        response = teacher_client.get(f"{url}?ids={subject_math.id},{subject_science.id}")

        assert response.status_code == 200
        assert "results" in response.data
        assert len(response.data["results"]) == 2

        payload = {item["subject_id"]: item for item in response.data["results"]}
        assert payload[subject_math.id]["aggregates"]["avg_grade"] == 4.0
        assert payload[subject_science.id]["aggregates"]["avg_grade"] == 2.5

    def test_export_csv(self, teacher_client, teacher_user, create_user, assign_user_to_tenant):
        """Test exporting subject data as CSV"""
        tenant = Tenant.objects.create(name="Views Subject E", slug="views-subject-e")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        url = reverse("subject-export-csv", kwargs={"pk": subject.pk})
        response = teacher_client.get(url)

        assert response.status_code == 200
        assert response["Content-Type"] == "text/csv"
        assert "MATH101_consolidado.csv" in response["Content-Disposition"]


@pytest.mark.django_db
class TestCSVUploadEnrollments:
    """Tests for CSV enrollment upload"""

    def test_upload_enrollments_csv_valid(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        """Test uploading valid enrollments CSV"""
        tenant = Tenant.objects.create(name="Views CSV Enroll A", slug="views-csv-enroll-a")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        csv_content = (
            b"email,first_name,last_name\nstudent1@test.com,John,Doe\nstudent2@test.com,Jane,Smith"
        )
        csv_file = SimpleUploadedFile("enrollments.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-enrollments-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["created"] == 2
        assert response.data["existed"] == 0
        assert Enrollment.objects.filter(subject=subject).count() == 2

    def test_upload_enrollments_csv_duplicate(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test uploading CSV with duplicate enrollments"""
        tenant = Tenant.objects.create(name="Views CSV Enroll B", slug="views-csv-enroll-b")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student = create_user(
            email="student1@test.com",
            username="student1@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student)

        csv_content = b"email\nstudent1@test.com\nstudent2@test.com"
        csv_file = SimpleUploadedFile("enrollments.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-enrollments-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["created"] == 1  # Only student2
        assert response.data["existed"] == 1  # student1 already enrolled

    def test_upload_enrollments_csv_invalid_columns(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        """Test uploading CSV with invalid columns"""
        tenant = Tenant.objects.create(name="Views CSV Enroll C", slug="views-csv-enroll-c")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        csv_content = b"nombre,apellido\nJohn,Doe"  # Wrong column names
        csv_file = SimpleUploadedFile("enrollments.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-enrollments-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 400
        assert "CSV inválido" in response.data["detail"]

    def test_upload_enrollments_csv_empty_emails(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        """Test uploading CSV with empty emails"""
        tenant = Tenant.objects.create(name="Views CSV Enroll D", slug="views-csv-enroll-d")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        csv_content = b"email,first_name\n,John\nvalid@test.com,Jane"
        csv_file = SimpleUploadedFile("enrollments.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-enrollments-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["created"] == 1  # Only valid email
        assert len(response.data["errors"]) == 1  # Empty email error


@pytest.mark.django_db
class TestCSVUploadResults:
    """Tests for CSV results upload"""

    def test_upload_results_csv_valid(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test uploading valid results CSV"""
        tenant = Tenant.objects.create(name="Views CSV Result A", slug="views-csv-result-a")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Exercise 1",
            order=1,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        csv_content = b"student_email,exercise_name,score\nstudent@test.com,Exercise 1,4.8"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["created"] == 1
        assert StudentExerciseResult.objects.filter(enrollment=enrollment).count() == 1

    def test_upload_results_csv_creates_exercise(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test that CSV upload creates missing exercises"""
        tenant = Tenant.objects.create(name="Views CSV Result B", slug="views-csv-result-b")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        csv_content = b"student_email,exercise_name,score\nstudent@test.com,New Exercise,4.8"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert Exercise.objects.filter(subject=subject, name="New Exercise").exists()

    def test_upload_results_csv_updates_existing(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test that CSV upload updates existing results"""
        tenant = Tenant.objects.create(name="Views CSV Result C", slug="views-csv-result-c")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Exercise 1",
            order=1,
        )
        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        result = StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            score=2.0,
            status=None,
        )

        csv_content = b"student_email,exercise_name,score\nstudent@test.com,Exercise 1,4.2"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["updated"] == 1
        assert response.data["created"] == 0

        result.refresh_from_db()
        assert float(result.score) == 4.2

    def test_upload_results_csv_student_not_found(
        self, teacher_client, teacher_user, assign_user_to_tenant
    ):
        """Test CSV upload with non-existent student"""
        tenant = Tenant.objects.create(name="Views CSV Result D", slug="views-csv-result-d")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        csv_content = b"student_email,exercise_name,score\nnonexistent@test.com,Exercise 1,4.0"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert len(response.data["errors"]) == 1
        assert "no encontrado" in response.data["errors"][0]["error"].lower()

    def test_upload_results_csv_student_not_enrolled(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test CSV upload with student not enrolled in subject"""
        tenant = Tenant.objects.create(name="Views CSV Result E", slug="views-csv-result-e")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        # Student exists but not enrolled

        csv_content = b"student_email,exercise_name,score\nstudent@test.com,Exercise 1,4.0"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert len(response.data["errors"]) == 1
        assert "no inscrito" in response.data["errors"][0]["error"].lower()

    def test_upload_results_csv_score_variations(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        """Test CSV upload with score values"""
        tenant = Tenant.objects.create(name="Views CSV Result F", slug="views-csv-result-f")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )

        Exercise.objects.create(tenant=tenant, subject=subject, name="Ex1", order=1)
        Exercise.objects.create(tenant=tenant, subject=subject, name="Ex2", order=2)
        Exercise.objects.create(tenant=tenant, subject=subject, name="Ex3", order=3)

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        csv_content = b"student_email,exercise_name,score\nstudent@test.com,Ex1,5\nstudent@test.com,Ex2,3.5\nstudent@test.com,Ex3,2"
        csv_file = SimpleUploadedFile("results.csv", csv_content, content_type="text/csv")

        url = reverse("subject-upload-results-csv", kwargs={"pk": subject.pk})
        response = teacher_client.post(url, {"file": csv_file}, format="multipart")

        assert response.status_code == 200
        assert response.data["created"] == 3

        results = StudentExerciseResult.objects.filter(enrollment=enrollment).order_by(
            "exercise__order"
        )
        assert float(results[0].score) == 5.0
        assert float(results[1].score) == 3.5
        assert float(results[2].score) == 2.0


@pytest.mark.django_db
class TestExerciseViewSet:
    """Tests for ExerciseViewSet"""

    def test_list_exercises_filtered_by_subject(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        """Test listing exercises filtered by subject - student must be enrolled"""
        tenant = Tenant.objects.create(name="Views Exercise A", slug="views-exercise-a")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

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

        # Enroll student in subject1 so they can see its exercises
        Enrollment.objects.create(tenant=tenant, subject=subject1, student=student_user)

        Exercise.objects.create(tenant=tenant, subject=subject1, name="Math Ex 1", order=1)
        Exercise.objects.create(tenant=tenant, subject=subject1, name="Math Ex 2", order=2)
        Exercise.objects.create(tenant=tenant, subject=subject2, name="Physics Ex 1", order=1)

        url = reverse("exercise-list")
        response = authenticated_client.get(url, {"subject": subject1.id})

        assert response.status_code == 200
        assert len(response.data) == 2

    def test_teacher_can_create_exercise(self, teacher_client, teacher_user):
        """Test that teacher can create exercise for their subject"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        url = reverse("exercise-list")
        data = {"subject": subject.id, "name": "Homework 1", "order": 1}
        response = teacher_client.post(url, data, format="json")

        assert response.status_code == 201
        assert Exercise.objects.filter(name="Homework 1").exists()


@pytest.mark.django_db
class TestExerciseViewSetAutoPeriodLinking:
    def test_teacher_create_exercise_auto_links_active_period_when_missing(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Exercise Auto Period",
            slug="views-exercise-auto-period",
        )
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        _, active_period = _create_active_school_year_and_period(tenant, teacher_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MAT-AUTO",
            teacher=teacher_user,
        )

        response = teacher_client.post(
            reverse("exercise-list"),
            {
                "subject": subject.id,
                "name": "Taller automático",
                "order": 1,
            },
            format="json",
        )

        assert response.status_code == 201
        created = Exercise.objects.get(id=response.data["id"])
        assert created.academic_period_id == active_period.id

    def test_teacher_create_course_subject_exercise_auto_links_active_period_when_missing(
        self,
        teacher_client,
        teacher_user,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Exercise Auto Period Course",
            slug="views-exercise-auto-period-course",
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(admin_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        school_year, active_period = _create_active_school_year_and_period(tenant, admin_user)

        grade = GradeLevel.objects.create(tenant=tenant, name="9", order=9)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="9A",
            school_year=school_year,
        )
        curriculum = Curriculum.objects.create(
            tenant=tenant,
            name="Malla 9",
            scope_type=Curriculum.ScopeType.GRADE,
            grade_level=grade,
        )
        curriculum_subject = CurriculumSubject.objects.create(
            tenant=tenant,
            curriculum=curriculum,
            name="Física",
            code="FIS-AUTO",
            order=1,
        )
        course_subject = CourseSubject.objects.create(
            tenant=tenant,
            course=course,
            curriculum_subject=curriculum_subject,
            teacher=teacher_user,
            code="FIS9A",
        )

        response = teacher_client.post(
            reverse("exercise-list"),
            {
                "course_subject": course_subject.id,
                "name": "Laboratorio automático",
                "order": 1,
            },
            format="json",
        )

        assert response.status_code == 201
        created = Exercise.objects.get(id=response.data["id"])
        assert created.academic_period_id == active_period.id

    def test_teacher_create_accepts_explicit_active_period(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Exercise Explicit Active Period",
            slug="views-exercise-explicit-active-period",
        )
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        _, active_period = _create_active_school_year_and_period(tenant, teacher_user)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Historia",
            code="HIS-ACT",
            teacher=teacher_user,
        )

        response = teacher_client.post(
            reverse("exercise-list"),
            {
                "subject": subject.id,
                "academic_period": active_period.id,
                "name": "Ensayo explícito",
                "order": 1,
            },
            format="json",
        )

        assert response.status_code == 201
        created = Exercise.objects.get(id=response.data["id"])
        assert created.academic_period_id == active_period.id

    def test_student_cannot_create_exercise(self, authenticated_client, teacher_user):
        """Test that student cannot create exercise"""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)

        url = reverse("exercise-list")
        data = {"subject": subject.id, "name": "Homework 1", "order": 1}
        response = authenticated_client.post(url, data, format="json")

        assert response.status_code == 403

    def test_teacher_list_requires_active_tenant(self, teacher_client, teacher_user):
        """Teacher list should deny access when there is no active tenant context."""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        Exercise.objects.create(subject=subject, name="Homework 1", order=1)

        response = teacher_client.get(reverse("exercise-list"))

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))


@pytest.mark.django_db
class TestTutorReadOnlyScope:
    def test_tutor_only_sees_linked_student_results(
        self, api_client, create_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Views Tutor Scope", slug="views-tutor-scope")
        tutor = create_user(
            email="tutor@example.com",
            username="tutor@example.com",
            role=User.Roles.TUTOR,
        )
        student_linked = create_user(
            email="linked@student.com",
            username="linked@student.com",
            role=User.Roles.STUDENT,
            tutor=tutor,
        )
        student_other = create_user(
            email="other@student.com",
            username="other@student.com",
            role=User.Roles.STUDENT,
        )
        teacher = create_user(
            email="teacher-scope@test.com",
            username="teacher-scope@test.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(tutor, tenant)
        assign_user_to_tenant(student_linked, tenant)
        assign_user_to_tenant(student_other, tenant)
        assign_user_to_tenant(teacher, tenant)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Scope Math",
            code="MATH999",
            teacher=teacher,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Ex Scope",
            order=1,
        )
        linked_enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_linked,
        )
        other_enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_other,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=linked_enrollment,
            exercise=exercise,
            score=4.8,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=other_enrollment,
            exercise=exercise,
            score=2.0,
            status=None,
        )

        api_client.force_authenticate(user=tutor)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = api_client.get(reverse("result-list"), {"subject": subject.id})

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["student_email"] == student_linked.email


@pytest.mark.django_db
class TestStudentExerciseResultViewSet:
    """Tests for StudentExerciseResultViewSet"""

    def test_create_result(self, teacher_client, teacher_user, create_user, assign_user_to_tenant):
        """Test creating a student exercise result"""
        tenant = Tenant.objects.create(name="Views Result A", slug="views-result-a")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Ex 1",
            order=1,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        # Correct basename is 'result', not 'studentexerciseresult'
        url = reverse("result-list")
        data = {
            "enrollment": enrollment.id,
            "exercise": exercise.id,
            "score": 4.8,
        }
        response = teacher_client.post(url, data, format="json")

        assert response.status_code == 201
        assert StudentExerciseResult.objects.filter(enrollment=enrollment).count() == 1

    def test_update_result(self, teacher_client, teacher_user, create_user, assign_user_to_tenant):
        """Test updating a student exercise result"""
        tenant = Tenant.objects.create(name="Views Result B", slug="views-result-b")
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Ex 1",
            order=1,
        )

        student = create_user(
            email="student@test.com",
            username="student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )

        result = StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            score=2.1,
            status=None,
        )

        # Correct basename is 'result', not 'studentexerciseresult'
        url = reverse("result-detail", kwargs={"pk": result.pk})
        data = {"score": 4.3, "status": None}
        response = teacher_client.patch(url, data, format="json")

        assert response.status_code == 200
        result.refresh_from_db()
        assert float(result.score) == 4.3

    def test_list_results_for_enrollment(
        self,
        authenticated_client,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        """Test listing results filtered by enrollment"""
        tenant = Tenant.objects.create(name="Views Result C", slug="views-result-c")
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH101",
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_user,
        )

        ex1 = Exercise.objects.create(tenant=tenant, subject=subject, name="Ex 1", order=1)
        ex2 = Exercise.objects.create(tenant=tenant, subject=subject, name="Ex 2", order=2)

        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=ex1,
            score=4.2,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=ex2,
            score=3.1,
            status=None,
        )

        # Correct basename is 'result', not 'studentexerciseresult'
        url = reverse("result-list")
        response = authenticated_client.get(url, {"enrollment": enrollment.id})

        assert response.status_code == 200
        assert len(response.data) == 2

    def test_teacher_result_list_requires_active_tenant(
        self, teacher_client, teacher_user, create_user
    ):
        """Teacher result list should deny access without active tenant context."""
        subject = Subject.objects.create(name="Math", code="MATH101", teacher=teacher_user)
        exercise = Exercise.objects.create(subject=subject, name="Ex 1", order=1)
        student = create_user(
            email="student-tenant@test.com",
            username="student-tenant@test.com",
            role=User.Roles.STUDENT,
        )
        enrollment = Enrollment.objects.create(subject=subject, student=student)
        StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            score=4.0,
            status=None,
        )

        response = teacher_client.get(reverse("result-list"))

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))

    def test_list_results_filtered_by_exercise(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Result Filter Exercise", slug="views-result-filter-ex"
        )
        assign_user_to_tenant(teacher_user, tenant)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH-FILTER",
            teacher=teacher_user,
        )
        ex1 = Exercise.objects.create(tenant=tenant, subject=subject, name="Ex 1", order=1)
        ex2 = Exercise.objects.create(tenant=tenant, subject=subject, name="Ex 2", order=2)

        student = create_user(
            email="filter-student@test.com",
            username="filter-student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)
        enrollment = Enrollment.objects.create(tenant=tenant, subject=subject, student=student)

        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=ex1,
            score=4.0,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=ex2,
            score=3.5,
            status=None,
        )

        response = teacher_client.get(reverse("result-list"), {"exercise": ex1.id})

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["exercise"] == ex1.id
        assert response.data[0]["exercise_name"] == "Ex 1"

    def test_student_list_results_filtered_by_exercise_keeps_own_scope(
        self,
        api_client,
        teacher_user,
        student_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Views Result Student Scope", slug="views-result-stu-scope"
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        other_student = create_user(
            email="other-filter@student.com",
            username="other-filter@student.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(other_student, tenant)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Biology",
            code="BIO-FILTER",
            teacher=teacher_user,
        )
        exercise = Exercise.objects.create(tenant=tenant, subject=subject, name="Lab", order=1)

        own_enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student_user,
        )
        other_enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=other_student,
        )

        own_result = StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=own_enrollment,
            exercise=exercise,
            score=4.7,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=other_enrollment,
            exercise=exercise,
            score=2.1,
            status=None,
        )

        api_client.force_authenticate(user=student_user)
        api_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = api_client.get(reverse("result-list"), {"exercise": exercise.id})

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["id"] == own_result.id
        assert response.data[0]["student_email"] == student_user.email

    def test_exercise_filter_rejects_teacher_without_access_to_tenant(
        self,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Views Result Tenant A", slug="views-result-tenant-a")
        tenant_b = Tenant.objects.create(name="Views Result Tenant B", slug="views-result-tenant-b")
        assign_user_to_tenant(teacher_user, tenant_a)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant_b.public_id))

        subject_a = Subject.objects.create(
            tenant=tenant_a,
            name="Math A",
            code="MATH-A",
            teacher=teacher_user,
        )
        subject_b = Subject.objects.create(
            tenant=tenant_b,
            name="Math B",
            code="MATH-B",
            teacher=teacher_user,
        )

        exercise_a = Exercise.objects.create(
            tenant=tenant_a, subject=subject_a, name="Ex A", order=1
        )
        exercise_b = Exercise.objects.create(
            tenant=tenant_b, subject=subject_b, name="Ex B", order=1
        )

        student_a = create_user(
            email="tenant-a-student@test.com",
            username="tenant-a-student@test.com",
            role=User.Roles.STUDENT,
        )
        student_b = create_user(
            email="tenant-b-student@test.com",
            username="tenant-b-student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student_a, tenant_a)
        assign_user_to_tenant(student_b, tenant_b)

        enrollment_a = Enrollment.objects.create(
            tenant=tenant_a, subject=subject_a, student=student_a
        )
        enrollment_b = Enrollment.objects.create(
            tenant=tenant_b, subject=subject_b, student=student_b
        )

        StudentExerciseResult.objects.create(
            tenant=tenant_a,
            enrollment=enrollment_a,
            exercise=exercise_a,
            score=4.8,
            status=None,
        )
        StudentExerciseResult.objects.create(
            tenant=tenant_b,
            enrollment=enrollment_b,
            exercise=exercise_b,
            score=4.1,
            status=None,
        )

        response = teacher_client.get(reverse("result-list"), {"exercise": exercise_b.id})

        assert response.status_code == 403
        assert "Access denied" in str(response.data.get("detail", ""))


@pytest.mark.django_db
class TestTenantFileDownloads:
    def test_attachment_download_uses_signed_redirect_when_available(
        self, settings, tmp_path, teacher_client, teacher_user, assign_user_to_tenant
    ):
        settings.MEDIA_ROOT = str(tmp_path)

        tenant = Tenant.objects.create(name="Tenant A", slug="tenant-a", owner=teacher_user)
        assign_user_to_tenant(teacher_user, tenant)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Math",
            code="MATH-R2",
            teacher=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Guide",
            order=1,
            attachment=SimpleUploadedFile(
                "guide.pdf", b"pdf-content", content_type="application/pdf"
            ),
        )

        signed_url = "https://cdn.example.com/private/file.pdf?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=300&X-Amz-Signature=abc"
        exercise.attachment.storage.url = lambda name: signed_url

        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = teacher_client.get(
            reverse("exercise-download-attachment", kwargs={"pk": exercise.pk})
        )

        assert response.status_code == 302
        assert response["Location"] == signed_url

    def test_submission_download_uses_signed_redirect_when_available(
        self,
        settings,
        tmp_path,
        teacher_client,
        teacher_user,
        create_user,
        assign_user_to_tenant,
    ):
        settings.MEDIA_ROOT = str(tmp_path)

        tenant = Tenant.objects.create(name="Tenant B", slug="tenant-b", owner=teacher_user)
        assign_user_to_tenant(teacher_user, tenant)

        student = create_user(
            email="download-student@test.com",
            username="download-student@test.com",
            role=User.Roles.STUDENT,
        )
        assign_user_to_tenant(student, tenant)

        subject = Subject.objects.create(
            tenant=tenant,
            name="Physics",
            code="PHY-R2",
            teacher=teacher_user,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Lab",
            order=1,
        )
        enrollment = Enrollment.objects.create(tenant=tenant, subject=subject, student=student)
        result = StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            status="SUBMITTED",
            submission_file=SimpleUploadedFile(
                "lab.pdf", b"submission-content", content_type="application/pdf"
            ),
        )

        signed_url = "https://cdn.example.com/private/submission.pdf?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=300&X-Amz-Signature=xyz"
        result.submission_file.storage.url = lambda name: signed_url

        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        response = teacher_client.get(
            reverse("result-download-submission", kwargs={"pk": result.pk})
        )

        assert response.status_code == 302
        assert response["Location"] == signed_url
