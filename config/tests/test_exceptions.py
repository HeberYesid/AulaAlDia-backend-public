from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIRequestFactory

from config.exceptions import custom_exception_handler


def _context(path="/api/v1/test/"):
    request = APIRequestFactory().get(path)
    return {"request": request, "view": None}


def test_permission_denied_includes_message_and_error_code():
    response = custom_exception_handler(PermissionDenied("No autorizado."), _context())

    assert response.status_code == 403
    assert response.data["detail"] == "No autorizado."
    assert response.data["message"] == "No autorizado."
    assert response.data["error_code"] == "PERMISSION_DENIED"


def test_validation_error_preserves_field_errors_and_adds_standard_keys():
    response = custom_exception_handler(
        ValidationError({"email": ["Este campo es requerido."]}),
        _context(),
    )

    assert response.status_code == 400
    assert response.data["email"] == ["Este campo es requerido."]
    assert response.data["errors"]["email"] == ["Este campo es requerido."]
    assert response.data["detail"] == "Este campo es requerido."
    assert response.data["message"] == "Este campo es requerido."
    assert response.data["error_code"] == "INVALID"


def test_validation_error_list_payload_is_normalized():
    response = custom_exception_handler(ValidationError(["Código inválido."]), _context())

    assert response.status_code == 400
    assert response.data["detail"] == "Código inválido."
    assert response.data["message"] == "Código inválido."
    assert response.data["errors"] == ["Código inválido."]
    assert response.data["error_code"] == "INVALID"


def test_unhandled_exception_returns_safe_internal_error_payload():
    response = custom_exception_handler(RuntimeError("boom"), _context())

    assert response.status_code == 500
    assert response.data["error_code"] == "INTERNAL_SERVER_ERROR"
    assert "error interno" in response.data["detail"].lower()
    assert response.data["message"] == response.data["detail"]
