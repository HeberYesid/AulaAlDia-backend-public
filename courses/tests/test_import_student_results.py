import csv
import pytest
import tempfile
from io import StringIO

from django.core.management import call_command
from accounts.models import User, Tenant
from courses.models import Subject, Exercise, Enrollment, StudentExerciseResult


@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")


@pytest.mark.django_db
class TestImportStudentResultsCommand:

    def _make_csv(self, rows, headers=None):
        """Helper to create a temp csv file."""
        if headers is None:
            headers = ["email", "subject_code", "exercise_name", "score"]

        f = tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8-sig", newline="")
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        f.flush()
        return f.name

    def test_file_not_found(self):
        out = StringIO()
        call_command("import_student_results", "/nonexistent/file.csv", stdout=out)
        assert "no existe" in out.getvalue()

    def test_missing_headers(self):
        path = self._make_csv([], headers=["email", "bad_header"])
        out = StringIO()
        call_command("import_student_results", path, stdout=out)
        assert "columnas" in out.getvalue()

    def test_successful_import(self, admin_tenant, admin_user):
        teacher = User.objects.create_user(
            username="teacher@test.com", email="teacher@test.com", password="pass", role="TEACHER"
        )
        student = User.objects.create_user(
            username="student@test.com", email="student@test.com", password="pass", role="STUDENT"
        )
        subject = Subject.objects.create(
            name="Math", code="MATH101", teacher=teacher, tenant=admin_tenant
        )
        Enrollment.objects.create(student=student, subject=subject, tenant=admin_tenant)

        path = self._make_csv([
            {"email": "student@test.com", "subject_code": "MATH101", "exercise_name": "Quiz 1", "score": "4.5"},
        ])
        out = StringIO()
        call_command("import_student_results", path, stdout=out)
        output = out.getvalue()
        assert "creados: 1" in output or "Resultados creados: 1" in output
        assert StudentExerciseResult.objects.count() == 1
        assert StudentExerciseResult.objects.first().score == 4.5

    def test_import_with_errors(self, admin_tenant, admin_user):
        path = self._make_csv([
            {"email": "nonexistent@test.com", "subject_code": "MATH101", "exercise_name": "Quiz 1", "score": "4.5"},
        ])
        out = StringIO()
        call_command("import_student_results", path, stdout=out)
        output = out.getvalue()
        assert "Errores: 1" in output

    def test_invalid_score(self, admin_tenant, admin_user):
        teacher = User.objects.create_user(
            username="teacher2@test.com", email="teacher2@test.com", password="pass", role="TEACHER"
        )
        student = User.objects.create_user(
            username="student2@test.com", email="student2@test.com", password="pass", role="STUDENT"
        )
        subject = Subject.objects.create(
            name="Science", code="SCI101", teacher=teacher, tenant=admin_tenant
        )
        Enrollment.objects.create(student=student, subject=subject, tenant=admin_tenant)

        path = self._make_csv([
            {"email": "student2@test.com", "subject_code": "SCI101", "exercise_name": "Quiz 1", "score": "6.0"},
        ])
        out = StringIO()
        call_command("import_student_results", path, stdout=out)
        output = out.getvalue()
        assert "Errores: 1" in output

    def test_validate_score_method(self):
        from courses.management.commands.import_student_results import Command
        cmd = Command()

        assert cmd.validate_score("4.5") == 4.5
        assert cmd.validate_score("3,5") == 3.5
        assert cmd.validate_score("1.0") == 1.0
        assert cmd.validate_score("5.0") == 5.0

        with pytest.raises(ValueError, match="inválida"):
            cmd.validate_score("abc")
        with pytest.raises(ValueError, match="inválida"):
            cmd.validate_score("0.5")
        with pytest.raises(ValueError, match="inválida"):
            cmd.validate_score("5.1")
