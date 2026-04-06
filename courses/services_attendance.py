from __future__ import annotations

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User

from .models import TeacherAttendanceShift


@dataclass
class AttendanceServiceResult:
    result: str
    shift: TeacherAttendanceShift | None
    idempotent: bool = False


def get_current_teacher_shift(*, tenant, teacher: User) -> TeacherAttendanceShift | None:
    return (
        TeacherAttendanceShift.objects.filter(
            tenant=tenant,
            teacher=teacher,
            check_out_at__isnull=True,
        )
        .order_by("-check_in_at", "-id")
        .first()
    )


def check_in_teacher(*, tenant, teacher: User) -> AttendanceServiceResult:
    with transaction.atomic():
        open_shift = (
            TeacherAttendanceShift.objects.select_for_update()
            .filter(
                tenant=tenant,
                teacher=teacher,
                check_out_at__isnull=True,
            )
            .order_by("-check_in_at", "-id")
            .first()
        )
        if open_shift is not None:
            return AttendanceServiceResult(
                result="already_open",
                shift=open_shift,
                idempotent=True,
            )

        now = timezone.now()
        try:
            shift = TeacherAttendanceShift.objects.create(
                tenant=tenant,
                teacher=teacher,
                check_in_at=now,
                working_date=timezone.localdate(now),
            )
        except IntegrityError:
            existing_shift = get_current_teacher_shift(tenant=tenant, teacher=teacher)
            return AttendanceServiceResult(
                result="already_open",
                shift=existing_shift,
                idempotent=True,
            )

        return AttendanceServiceResult(result="created", shift=shift)


def check_out_teacher(*, tenant, teacher: User) -> AttendanceServiceResult:
    with transaction.atomic():
        open_shift = (
            TeacherAttendanceShift.objects.select_for_update()
            .filter(
                tenant=tenant,
                teacher=teacher,
                check_out_at__isnull=True,
            )
            .order_by("-check_in_at", "-id")
            .first()
        )

        if open_shift is None:
            return AttendanceServiceResult(
                result="already_closed",
                shift=None,
                idempotent=True,
            )

        open_shift.check_out_at = timezone.now()
        open_shift.save(update_fields=["check_out_at", "updated_at"])
        return AttendanceServiceResult(result="closed", shift=open_shift)
