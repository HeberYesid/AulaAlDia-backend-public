from __future__ import annotations

from django.core.files.base import ContentFile
from django.db.models import Q
from django.utils import timezone

from courses.models import Bulletin, StudentFinancialHold


class BulletinStateError(ValueError):
    pass


FINANCIAL_HOLD_ACTIVE_MESSAGE = "Tu institución reporta un bloqueo por deuda financiera activa."


def has_active_financial_hold(*, student, tenant) -> bool:
    now = timezone.now()
    return (
        StudentFinancialHold.objects.filter(
            tenant=tenant,
            student=student,
            is_active=True,
            starts_at__lte=now,
        )
        .filter(ends_at__isnull=True)
        .exists()
        or StudentFinancialHold.objects.filter(
            tenant=tenant,
            student=student,
            is_active=True,
            starts_at__lte=now,
            ends_at__gt=now,
        ).exists()
    )


def financial_hold_message_for_state(*, has_active_hold: bool) -> str | None:
    if not has_active_hold:
        return None
    return FINANCIAL_HOLD_ACTIVE_MESSAGE


def get_financial_hold_message(*, student, tenant) -> str | None:
    return financial_hold_message_for_state(
        has_active_hold=has_active_financial_hold(student=student, tenant=tenant)
    )


def build_financial_hold_lookup(*, bulletins, now=None) -> set[tuple[int, int]]:
    """
    Build a tenant/student lookup for active financial holds for a bulletin collection.

    Returns a set of `(tenant_id, student_id)` tuples with an active hold.
    """
    if bulletins is None:
        return set()

    if hasattr(bulletins, "values_list"):
        pairs = list(bulletins.values_list("tenant_id", "student_id"))
    else:
        pairs = [(item.tenant_id, item.student_id) for item in bulletins]

    if not pairs:
        return set()

    tenant_ids = {tenant_id for tenant_id, _ in pairs if tenant_id is not None}
    student_ids = {student_id for _, student_id in pairs if student_id is not None}
    if not tenant_ids or not student_ids:
        return set()

    current_time = now or timezone.now()
    active_pairs = StudentFinancialHold.objects.filter(
        tenant_id__in=tenant_ids,
        student_id__in=student_ids,
        is_active=True,
        starts_at__lte=current_time,
    ).filter(
        Q(ends_at__isnull=True) | Q(ends_at__gt=current_time)
    )

    return set(active_pairs.values_list("tenant_id", "student_id"))


def can_download_official_pdf(
    *,
    user,
    bulletin: Bulletin,
    allow_admin_override: bool,
    has_active_hold: bool | None = None,
) -> tuple[bool, str | None]:
    if bulletin.official_status != Bulletin.OfficialStatus.ISSUED:
        return False, "El boletín oficial aún no fue emitido."

    if allow_admin_override and getattr(user, "role", None) == "ADMIN":
        return True, None

    if has_active_hold is None:
        hold_message = get_financial_hold_message(student=bulletin.student, tenant=bulletin.tenant)
    else:
        hold_message = financial_hold_message_for_state(has_active_hold=has_active_hold)

    if hold_message:
        return False, hold_message

    return True, None


def _generate_pdf_bytes(*, bulletin: Bulletin) -> bytes:
    generated_at = timezone.localtime(timezone.now()).isoformat()
    payload = (
        "%PDF-1.4\n"
        "1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        "2 0 obj << /Type /Pages /Count 1 /Kids [3 0 R] >> endobj\n"
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >> endobj\n"
        f"% Boletin oficial {bulletin.id} generado {generated_at}\n"
        "%%EOF\n"
    )
    return payload.encode("utf-8")


def ensure_official_pdf(bulletin: Bulletin) -> Bulletin:
    if bulletin.official_pdf:
        return bulletin

    pdf_bytes = _generate_pdf_bytes(bulletin=bulletin)
    filename = f"boletin-{bulletin.id}-oficial.pdf"
    bulletin.official_pdf.save(filename, ContentFile(pdf_bytes), save=False)
    bulletin.save(update_fields=["official_pdf"])
    return bulletin


def approve_bulletin(bulletin: Bulletin, *, actor, official_comment: str = "") -> Bulletin:
    if bulletin.official_status not in {
        Bulletin.OfficialStatus.DRAFT,
        Bulletin.OfficialStatus.APPROVED,
    }:
        raise BulletinStateError("Solo se puede aprobar un boletín en estado borrador o aprobado.")

    bulletin.official_status = Bulletin.OfficialStatus.APPROVED
    bulletin.approved_at = timezone.now()
    bulletin.approved_by = actor
    if official_comment is not None:
        bulletin.official_comment = official_comment.strip()
    bulletin.save(
        update_fields=[
            "official_status",
            "approved_at",
            "approved_by",
            "official_comment",
        ]
    )
    return bulletin


def issue_bulletin(bulletin: Bulletin, *, actor) -> Bulletin:
    if bulletin.official_status != Bulletin.OfficialStatus.APPROVED:
        raise BulletinStateError("Solo se puede emitir un boletín aprobado.")

    if not bulletin.official_pdf:
        pdf_bytes = _generate_pdf_bytes(bulletin=bulletin)
        filename = f"boletin-{bulletin.id}-oficial.pdf"
        bulletin.official_pdf.save(filename, ContentFile(pdf_bytes), save=False)

    bulletin.official_status = Bulletin.OfficialStatus.ISSUED
    bulletin.issued_at = timezone.now()
    bulletin.issued_by = actor
    bulletin.save(update_fields=["official_pdf", "official_status", "issued_at", "issued_by"])
    return bulletin
