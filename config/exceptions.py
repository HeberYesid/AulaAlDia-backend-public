"""Global DRF exception handling helpers."""

from __future__ import annotations

import logging
from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


api_logger = logging.getLogger("aulaaldia.api")


def _first_error_message(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value

    if isinstance(value, (list, tuple)):
        for item in value:
            message = _first_error_message(item)
            if message:
                return message
        return None

    if isinstance(value, dict):
        if isinstance(value.get("detail"), str) and value["detail"].strip():
            return value["detail"]

        if isinstance(value.get("message"), str) and value["message"].strip():
            return value["message"]

        for item in value.values():
            message = _first_error_message(item)
            if message:
                return message

    return None


def _derive_detail(data: Any, fallback: str) -> str:
    message = _first_error_message(data)
    return message or fallback


def _extract_field_errors(payload: dict[str, Any]) -> dict[str, Any]:
    reserved_keys = {"detail", "message", "error_code", "errors"}
    return {key: value for key, value in payload.items() if key not in reserved_keys}


def custom_exception_handler(exc, context):
    """
    Keep DRF error payloads consistent while preserving backward compatibility.

    Rules:
    - Preserve original field-level errors and `detail` when present.
    - Ensure each error includes `message` and `error_code`.
    - Add `errors` map for field-level payloads when applicable.
    - Normalize unhandled exceptions to a safe 500 payload.
    """

    response = drf_exception_handler(exc, context)

    if response is None:
        request = context.get("request")
        path = getattr(request, "path", "") if request else ""
        method = getattr(request, "method", "") if request else ""
        api_logger.exception(
            "unhandled_api_exception",
            extra={
                "event": "unhandled_api_exception",
                "path": path,
                "method": method,
            },
        )
        detail = "Ha ocurrido un error interno. Intenta de nuevo más tarde."
        return Response(
            {
                "detail": detail,
                "message": detail,
                "error_code": "INTERNAL_SERVER_ERROR",
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    payload = response.data
    if isinstance(payload, dict):
        detail = _derive_detail(payload, "Solicitud inválida.")

        if "detail" not in payload:
            payload["detail"] = detail

        if "message" not in payload:
            payload["message"] = detail

        if "error_code" not in payload:
            default_code = getattr(exc, "default_code", None)
            payload["error_code"] = (
                default_code.upper()
                if isinstance(default_code, str) and default_code
                else "ERROR"
            )

        if "errors" not in payload:
            field_errors = _extract_field_errors(payload)
            if field_errors:
                payload["errors"] = field_errors

        response.data = payload
        return response

    detail = _derive_detail(payload, "Solicitud inválida.")
    default_code = getattr(exc, "default_code", None)
    response.data = {
        "detail": detail,
        "message": detail,
        "errors": payload if isinstance(payload, list) else [payload],
        "error_code": (
            default_code.upper()
            if isinstance(default_code, str) and default_code
            else "ERROR"
        ),
    }
    return response
