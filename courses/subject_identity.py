"""Helpers to distinguish legacy Subject ids from CourseSubject ids in APIs."""

from __future__ import annotations


def decode_subject_api_id(raw_value) -> tuple[str, int]:
    """Return ("subject"|"course_subject", database_pk) from an API identifier.

    Positive ids map to legacy Subject rows.
    Negative ids map to CourseSubject rows.
    """

    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValueError("El identificador de la materia no es válido.") from exc

    if value == 0:
        raise ValueError("El identificador de la materia no es válido.")

    if value < 0:
        return "course_subject", abs(value)

    return "subject", value
