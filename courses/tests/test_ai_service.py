import pytest
import io
from unittest.mock import patch, MagicMock
from courses.ai_service import (
    extract_text_from_file,
    generate_grading_feedback,
    grade_submission
)

class TestAiService:
    
    @patch("courses.ai_service.pypdf.PdfReader")
    def test_extract_text_from_pdf(self, mock_pdf_reader):
        mock_page = MagicMock()
        mock_page.extract_text.return_value = "Test PDF Content"
        mock_reader_instance = MagicMock()
        mock_reader_instance.pages = [mock_page]
        mock_pdf_reader.return_value = mock_reader_instance
        
        file_obj = io.BytesIO(b"fake_pdf_data")
        text = extract_text_from_file(file_obj, "test.pdf")
        
        assert text == "Test PDF Content"
        mock_pdf_reader.assert_called_once_with(file_obj)

    @patch("courses.ai_service.docx.Document")
    def test_extract_text_from_docx(self, mock_docx):
        mock_para = MagicMock()
        mock_para.text = "Test DOCX Content"
        mock_doc_instance = MagicMock()
        mock_doc_instance.paragraphs = [mock_para]
        mock_docx.return_value = mock_doc_instance
        
        file_obj = io.BytesIO(b"fake_docx_data")
        text = extract_text_from_file(file_obj, "test.docx")
        
        assert text == "Test DOCX Content"
        mock_docx.assert_called_once_with(file_obj)

    def test_extract_text_unsupported(self):
        file_obj = io.BytesIO(b"fake_data")
        text = extract_text_from_file(file_obj, "test.jpeg")
        assert text is None

    @patch("courses.ai_service.genai.Client")
    @patch("courses.ai_service.os.environ.get")
    def test_generate_grading_feedback(self, mock_env, mock_genai):
        mock_env.return_value = "fake_api_key"
        
        mock_response = MagicMock()
        mock_response.text = "Buen trabajo, debes repasar fracciones."
        mock_client_instance = MagicMock()
        mock_client_instance.models.generate_content.return_value = mock_response
        mock_genai.return_value = mock_client_instance
        
        feedback = generate_grading_feedback(
            exercise_description="Suma de fracciones",
            student_email="student@test.com",
            score=4.0
        )
        
        assert feedback == "Buen trabajo, debes repasar fracciones."
        mock_client_instance.models.generate_content.assert_called_once()

    @patch("courses.ai_service.os.environ.get")
    def test_generate_grading_feedback_no_key(self, mock_env):
        mock_env.return_value = None
        feedback = generate_grading_feedback("desc", "email", 3.0)
        assert "Error: GEMINI_API_KEY" in feedback

    @patch("courses.ai_service.genai.Client")
    @patch("courses.ai_service.os.environ.get")
    def test_grade_submission(self, mock_env, mock_genai):
        mock_env.return_value = "fake_api_key"
        
        mock_response = MagicMock()
        mock_response.text = '{"score": 4.5, "feedback": "Excelente"}'
        mock_client_instance = MagicMock()
        mock_client_instance.models.generate_content.return_value = mock_response
        mock_genai.return_value = mock_client_instance
        
        result = grade_submission(
            exercise_description="Ensayo sobre la guerra fría",
            submission_text="Este es un ensayo muy bueno..."
        )
        
        assert result["score"] == 4.5
        assert result["feedback"] == "Excelente"

    @patch("courses.ai_service.genai.Client")
    @patch("courses.ai_service.os.environ.get")
    def test_grade_submission_invalid_json_fallback(self, mock_env, mock_genai):
        mock_env.return_value = "fake_api_key"
        
        # Simulating gemini failing to return valid JSON
        mock_client_instance = MagicMock()
        mock_client_instance.models.generate_content.side_effect = Exception("API error")
        mock_genai.return_value = mock_client_instance
        
        result = grade_submission("desc", submission_text="text")
        
        assert result["score"] == 3.0
        assert "No se pudo calificar" in result["feedback"]
