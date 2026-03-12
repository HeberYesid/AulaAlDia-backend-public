import pytest
import io
from unittest.mock import patch, MagicMock
from rest_framework.exceptions import ValidationError
from courses.validators import (
    clean_subject_name,
    normalize_subject_name,
    build_subject_name_conflict_message,
    find_similar_subject_name,
    validate_file_content,
    SUBJECT_NAME_SIMILARITY_THRESHOLD
)
from accounts.models import Tenant

@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")

class TestValidators:
    
    def test_clean_subject_name(self):
        assert clean_subject_name("  Math    101  ") == "Math 101"
        assert clean_subject_name(None) == ""
        
    def test_normalize_subject_name(self):
        assert normalize_subject_name("  MaTemÁtiCas  ") == "matematicas"
        assert normalize_subject_name("Física 1") == "fisica 1"
        assert normalize_subject_name(None) == ""
        
    def test_build_subject_name_conflict_message(self):
        msg = build_subject_name_conflict_message("Matemáticas")
        assert "Ya existe una materia" in msg
        assert '"Matemáticas"' in msg

    @pytest.mark.django_db
    def test_find_similar_subject_name(self, admin_tenant, admin_user):
        from courses.models import Subject
        Subject.objects.create(name="Matemáticas", tenant=admin_tenant, teacher=admin_user)
        Subject.objects.create(name="Física 1", tenant=admin_tenant, teacher=admin_user)
        subject_3 = Subject.objects.create(name="Química", tenant=admin_tenant, teacher=admin_user)
        
        # Test exact match
        assert find_similar_subject_name("matematicas", admin_tenant) == "Matemáticas"
        assert find_similar_subject_name("Física 1", admin_tenant) == "Física 1"
        
        # Test similar match based on ratio
        assert find_similar_subject_name("Matematica", admin_tenant) == "Matemáticas" # similarity >= 0.9 depending on logic
        assert bool(find_similar_subject_name("Matema", admin_tenant)) is False # under threshold
        
        # Test exact match empty
        assert find_similar_subject_name("", admin_tenant) is None
        
        # Test exclude_pk
        assert find_similar_subject_name("Quimica", admin_tenant, exclude_pk=subject_3.id) is None

    @patch("courses.validators.filetype.guess")
    def test_validate_file_content_executable_magic(self, mock_filetype):
        # filetype library mock
        mock_kind = MagicMock()
        mock_kind.extension = "exe"
        mock_filetype.return_value = mock_kind
        
        file_obj = io.BytesIO(b"MZ\x00\x00\x00") # Fake PE executable
        
        with pytest.raises(ValidationError) as exc:
            validate_file_content(file_obj)
        assert "malicioso" in str(exc.value)

    @patch("courses.validators.filetype.guess", return_value=None)
    def test_validate_file_content_mz_header(self, mock_filetype):
        file_obj = io.BytesIO(b"MZ1234567890")
        
        with pytest.raises(ValidationError) as exc:
            validate_file_content(file_obj)
        assert "MZ Header" in str(exc.value)

    @patch("courses.validators.filetype.guess", return_value=None)
    def test_validate_file_content_csv(self, mock_filetype):
        # Valid CSV
        file_obj = io.BytesIO(b"name,score\ntest,10")
        assert validate_file_content(file_obj, allowed_types=["csv"]) is True
        
        # Invalid binary file treated as CSV
        file_obj = io.BytesIO(b"name\xff\x00,score\n")
        with pytest.raises(ValidationError) as exc:
            validate_file_content(file_obj, allowed_types=["csv"])
        assert "El archivo parece ser binario" in str(exc.value)

    @patch("courses.validators.filetype.guess")
    def test_validate_file_content_other_binary(self, mock_filetype):
        mock_kind = MagicMock()
        mock_kind.extension = "png"
        mock_filetype.return_value = mock_kind
        
        file_obj = io.BytesIO(b"not_a_png")
        
        with pytest.raises(ValidationError) as exc:
            validate_file_content(file_obj, allowed_types=["csv", "pdf"])
        assert "Tipo de archivo no válido: png" in str(exc.value)

    @patch("courses.validators.filetype.guess", return_value=None)
    def test_validate_file_content_pdf_fallback(self, mock_filetype):
        file_obj = io.BytesIO(b"%PDF-1.4\n...")
        
        assert validate_file_content(file_obj, allowed_types=["pdf"]) is None
