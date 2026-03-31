import pytest
import io
from unittest.mock import patch
from rest_framework.exceptions import ValidationError
from django.contrib.auth import get_user_model
from courses.models import Subject, Enrollment, Exercise, StudentExerciseResult
from accounts.models import Tenant
from courses.services import (
    process_enrollments_csv,
    normalize_result_score,
    process_results_csv
)

User = get_user_model()

@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")

@pytest.fixture
def test_subject(admin_user, admin_tenant):
    return Subject.objects.create(
        tenant=admin_tenant,
        teacher=admin_user,
        name="Test Subject",
        code="TS-101"
    )

class TestProcessEnrollmentsCSV:
    
    @pytest.mark.django_db
    def test_missing_required_columns(self, test_subject):
        csv_content = "name,phone\nJuan,12345"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        
        with pytest.raises(ValidationError) as exc:
            process_enrollments_csv(test_subject, file_obj)
        assert "CSV inválido" in str(exc.value)
        
    @pytest.mark.django_db
    def test_successful_enrollment(self, test_subject):
        csv_content = "email,first_name,last_name\nnewstudent@test.com,New,Student\nexisting@test.com,Existing,Student"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        
        # Pre-create one student to test 'existed' behavior indirectly (if user exists but not enrolled, it creates enrollment)
        existed_user = User.objects.create_user(email="existing@test.com", username="existing@test.com", first_name="Old", last_name="Old")
        
        # Call process
        result = process_enrollments_csv(test_subject, file_obj)
        
        assert result["created"] == 2  # enrollment created for both
        assert result["existed"] == 0
        assert len(result["errors"]) == 0
        
        # Verify user created
        new_user = User.objects.get(email="newstudent@test.com")
        assert new_user.first_name == "New"
        
        # Verify user updated
        existed_user.refresh_from_db()
        assert existed_user.first_name == "Existing"
        
        # Verify enrollments
        assert Enrollment.objects.filter(subject=test_subject, student=new_user).exists()
        assert Enrollment.objects.filter(subject=test_subject, student=existed_user).exists()
        
    @pytest.mark.django_db
    def test_existing_enrollment_and_errors(self, test_subject, student_user):
        # Create an existing enrollment
        Enrollment.objects.create(subject=test_subject, student=student_user)
        
        csv_content = f"email,first_name,last_name\n{student_user.email},First,Last\n,Missing,Email"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        
        result = process_enrollments_csv(test_subject, file_obj)
        assert result["created"] == 0
        assert result["existed"] == 1
        assert len(result["errors"]) == 1

    @pytest.mark.django_db
    def test_enrollments_csv_invalid_email(self, test_subject):
        csv_content = "email,first_name,last_name\ninvalid-email,John,Doe\nvalid@test.com,Jane,Doe"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        result = process_enrollments_csv(test_subject, file_obj)

        assert result["created"] == 1
        assert len(result["errors"]) == 1
        assert "Email inválido" in result["errors"][0]["error"]

    @pytest.mark.django_db
    def test_enrollments_csv_rejects_too_many_rows(self, test_subject, settings):
        settings.CSV_UPLOAD_MAX_ROWS = 1
        csv_content = "email\nstudent1@test.com\nstudent2@test.com"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        with pytest.raises(ValidationError) as exc:
            process_enrollments_csv(test_subject, file_obj)

        assert "máximo de 1 filas" in str(exc.value)

    @pytest.mark.django_db
    def test_enrollments_csv_rejects_oversized_file(self, test_subject, settings):
        settings.CSV_UPLOAD_MAX_FILE_SIZE_BYTES = 10
        csv_content = "email\nstudent1@test.com\n"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        with pytest.raises(ValidationError) as exc:
            process_enrollments_csv(test_subject, file_obj)

        assert "excede el tamaño máximo" in str(exc.value)

class TestNormalizeResultScore:
    
    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_normalize_score(self, mock_get_bounds, test_subject):
        mock_get_bounds.return_value = (0.0, 5.0)
        
        assert normalize_result_score("4.5", test_subject) == 4.5
        assert normalize_result_score("4,5", test_subject) == 4.5
        assert normalize_result_score("0", test_subject) == 0.0
        assert normalize_result_score("5", test_subject) == 5.0
        assert normalize_result_score("", test_subject) is None
        assert normalize_result_score("invalid", test_subject) is None
        assert normalize_result_score("6.0", test_subject) is None # out of bounds

class TestProcessResultsCSV:
    
    @pytest.fixture
    def setup_data(self, test_subject, student_user, admin_tenant):
        Enrollment.objects.create(subject=test_subject, student=student_user, tenant=admin_tenant)
        exercise = Exercise.objects.create(subject=test_subject, tenant=admin_tenant, name="Ex 1", order=0)
        return test_subject, student_user, exercise
        
    @pytest.mark.django_db
    def test_missing_required_columns(self, setup_data):
        test_subject, _, _ = setup_data
        csv_content = "email,score\ntest@test.com,4.0"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        
        with pytest.raises(ValidationError) as exc:
            process_results_csv(test_subject, file_obj)
        assert "CSV inválido" in str(exc.value)

    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_process_results_success(self, mock_get_bounds, setup_data):
        mock_get_bounds.return_value = (0.0, 5.0)
        test_subject, student_user, exercise = setup_data
        
        # One existing exercise, one new exercise
        csv_content = f"student_email,exercise_name,score,comment\n{student_user.email},Ex 1,4.5,Good\n{student_user.email},Ex 2,3.8,"
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        
        result = process_results_csv(test_subject, file_obj)
        
        assert result["created"] == 2
        assert result["updated"] == 0
        assert len(result["errors"]) == 0
        
        assert StudentExerciseResult.objects.count() == 2
        res1 = StudentExerciseResult.objects.get(exercise__name="Ex 1")
        assert res1.score == 4.5
        assert res1.comment == "Good"
        
        # Update existing result
        csv_content2 = f"student_email,exercise_name,score,comment\n{student_user.email},Ex 1,4.0,Revised\n"
        file_obj2 = io.BytesIO(csv_content2.encode("utf-8"))
        
        result2 = process_results_csv(test_subject, file_obj2)
        assert result2["created"] == 0
        assert result2["updated"] == 1
        
        res1.refresh_from_db()
        assert res1.score == 4.0
        assert res1.comment == "Revised"

    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_process_results_errors(self, mock_get_bounds, setup_data):
        mock_get_bounds.return_value = (0.0, 5.0)
        test_subject, student_user, _ = setup_data
        
        csv_content = """student_email,exercise_name,score,comment
,Ex 1,4.5,  # empty email
wrong@test.com,Ex 1,4.5, # wrong user
student2@test.com,Ex 1,4.5, # user exists but not enrolled
{email},Ex 1,invalid, # invalid score
""".format(email=student_user.email)
        
        User.objects.create_user(email="student2@test.com", username="student2@test.com")
        
        file_obj = io.BytesIO(csv_content.encode("utf-8"))
        result = process_results_csv(test_subject, file_obj)
        
        assert result["created"] == 0
        assert len(result["errors"]) == 4

    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_results_csv_invalid_student_email_format(self, mock_get_bounds, setup_data):
        mock_get_bounds.return_value = (0.0, 5.0)
        test_subject, student_user, _ = setup_data

        csv_content = (
            "student_email,exercise_name,score,comment\n"
            "bad-email,Ex 1,4.5,invalid\n"
            f"{student_user.email},Ex 1,4.7,ok\n"
        )
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        result = process_results_csv(test_subject, file_obj)

        assert result["created"] == 1
        assert len(result["errors"]) == 1
        assert "Email de estudiante inválido" in result["errors"][0]["error"]

    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_results_csv_rejects_too_many_rows(self, mock_get_bounds, setup_data, settings):
        mock_get_bounds.return_value = (0.0, 5.0)
        settings.CSV_UPLOAD_MAX_ROWS = 1
        test_subject, student_user, _ = setup_data

        csv_content = (
            "student_email,exercise_name,score\n"
            f"{student_user.email},Ex 1,4.5\n"
            f"{student_user.email},Ex 2,4.2\n"
        )
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        with pytest.raises(ValidationError) as exc:
            process_results_csv(test_subject, file_obj)

        assert "máximo de 1 filas" in str(exc.value)

    @pytest.mark.django_db
    @patch("courses.services.get_grade_bounds_for_tenant")
    def test_results_csv_rejects_long_exercise_name(self, mock_get_bounds, setup_data):
        mock_get_bounds.return_value = (0.0, 5.0)
        test_subject, student_user, _ = setup_data
        long_name = "E" * 201
        csv_content = (
            "student_email,exercise_name,score\n"
            f"{student_user.email},{long_name},4.5\n"
        )
        file_obj = io.BytesIO(csv_content.encode("utf-8"))

        result = process_results_csv(test_subject, file_obj)

        assert result["created"] == 0
        assert len(result["errors"]) == 1
        assert "exercise_name excede el máximo" in result["errors"][0]["error"]
