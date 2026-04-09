from difflib import SequenceMatcher
import unicodedata

from django.apps import apps
import filetype
from rest_framework.exceptions import ValidationError


SUBJECT_NAME_SIMILARITY_THRESHOLD = 0.9


def clean_subject_name(value: str) -> str:
    return " ".join((value or "").split())


def normalize_subject_name(value: str) -> str:
    cleaned_value = clean_subject_name(value)
    decomposed_value = unicodedata.normalize("NFKD", cleaned_value)
    without_accents = "".join(
        character for character in decomposed_value if not unicodedata.combining(character)
    )
    return without_accents.casefold()


def build_subject_name_conflict_message(conflicting_name: str) -> str:
    return f'Ya existe una materia con un nombre igual o muy parecido: "{conflicting_name}".'


def find_similar_subject_name(name: str, tenant, exclude_pk=None, course=None) -> str | None:
    normalized_name = normalize_subject_name(name)
    if not normalized_name:
        return None

    subject_model = apps.get_model("courses", "Subject")
    queryset = subject_model.objects.filter(tenant=tenant).only("id", "name", "course_id")
    course_id = getattr(course, "id", course)
    if course_id is not None:
        try:
            course_id = int(course_id)
        except (TypeError, ValueError):
            course_id = None

    if course_id is not None:
        queryset = queryset.filter(course_id=course_id)

    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)

    best_match_name = None
    best_match_ratio = 0.0
    for existing_subject in queryset:
        existing_normalized_name = normalize_subject_name(existing_subject.name)
        if not existing_normalized_name:
            continue

        if existing_normalized_name == normalized_name:
            return existing_subject.name

        similarity_ratio = SequenceMatcher(None, normalized_name, existing_normalized_name).ratio()
        if (
            similarity_ratio >= SUBJECT_NAME_SIMILARITY_THRESHOLD
            and similarity_ratio > best_match_ratio
        ):
            best_match_ratio = similarity_ratio
            best_match_name = existing_subject.name

    return best_match_name


def validate_file_content(file_obj, allowed_types=["csv"]):
    """
    Validates file content using magic bytes.
    allowed_types: list of allowed extensions (e.g. ['csv', 'pdf', 'zip', 'jpg', 'png']).
    Note: 'csv' is treated as plain text inspection.
    """
    # Leer encabezado del archivo
    pos = file_obj.tell()
    file_obj.seek(0)
    head = file_obj.read(2048)
    file_obj.seek(pos)

    # Detectar tipo con filetype
    kind = filetype.guess(head)

    # 1. Rechazar explícitamente ejecutables (Windows PE, Mac Mach-O, Linux ELF)
    if kind and kind.extension in ["exe", "dll", "elf", "mach", "class", "jar"]:
        raise ValidationError(
            f"Archivo malicioso detectado ({kind.extension}). No se permiten ejecutables."
        )

    # Check for Windows PE header manually (MZ) just in case
    if head.startswith(b"MZ"):
        raise ValidationError("Archivo malicioso detectado (MZ Header).")

    # Si no se define allowed_types, solo bloqueamos ejecutables
    if not allowed_types:
        return

    # 2. Validar CSV (Texto plano)
    if "csv" in allowed_types:
        # Para CSV, esperamos que kind sea None (texto) o 'csv' si filetype lo soporta
        # Si filetype detecta otro binario (ej: zip, pdf, jpg) cuando solo esperamos CSV -> Error
        if kind and kind.extension not in allowed_types:
            # Si permitimos mixed types (ej: ['csv', 'pdf']), y detecta pdf, está bien.
            # Chequeamos si la extensión detectada está permitida.
            if kind.extension not in allowed_types:
                raise ValidationError(
                    f"Tipo de archivo no válido: {kind.extension}. Se esperaban: {allowed_types}"
                )

        # Validación extra para texto (CSV)
        # Si no detectó tipo binario, verificamos que sea texto
        if kind is None:
            try:
                head.decode("utf-8")
            except UnicodeDecodeError:
                # Si contiene null bytes es muy sospechoso para un CSV
                if b"\x00" in head:
                    raise ValidationError("El archivo parece ser binario, no un CSV válido.")
                # Opcional: podrías decodificar latin-1 aquí si no es utf-8
                head.decode("latin-1", errors="ignore")

    # 3. Validar otros tipos binarios (PDF, ZIP, IMG)
    # Si detectamos un tipo, verificamos que esté en allowed_types
    if kind and kind.extension not in allowed_types and "csv" not in allowed_types:
        # Si 'csv' estaba en allowed, ya lo manejamos arriba con la logica mixta.
        # Si NO estaba 'csv', entonces rechazamos estrictamente.
        raise ValidationError(
            f"Tipo de archivo detectado ({kind.extension}) no permitido. Permitidos: {allowed_types}"
        )

    # Fallback para PDF si filetype falla pero empieza con %PDF
    if "pdf" in allowed_types and not kind and head.startswith(b"%PDF-"):
        return

    return True
