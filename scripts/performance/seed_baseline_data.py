"""Seed deterministic baseline data for load-testing scenarios."""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import Tenant  # noqa: E402
from courses.models import AcademicPeriod, Enrollment, Notification, SchoolYear, Subject  # noqa: E402
from messaging.models import Conversation, Message  # noqa: E402


User = get_user_model()


def ensure_user(*, email: str, role: str, tenant: Tenant, password: str, first_name: str):
    username = email
    user, _ = User.objects.get_or_create(
        email=email,
        defaults={
            "username": username,
            "role": role,
            "tenant": tenant,
            "active_tenant": tenant,
            "is_email_verified": True,
            "is_active": True,
            "first_name": first_name,
        },
    )

    changed = False
    if user.username != username:
        user.username = username
        changed = True
    if user.role != role:
        user.role = role
        changed = True
    if user.tenant_id != tenant.id:
        user.tenant = tenant
        changed = True
    if user.active_tenant_id != tenant.id:
        user.active_tenant = tenant
        changed = True
    if not user.is_email_verified:
        user.is_email_verified = True
        changed = True
    if not user.is_active:
        user.is_active = True
        changed = True
    if user.first_name != first_name:
        user.first_name = first_name
        changed = True

    if changed:
        user.save()

    user.set_password(password)
    user.save(update_fields=["password"])
    return user


def ensure_active_school_year(*, tenant: Tenant, created_by):
    today = timezone.localdate()
    start_date = date(today.year, 1, 1)
    end_date = date(today.year, 12, 31)

    school_year, _ = SchoolYear.objects.get_or_create(
        tenant=tenant,
        start_date=start_date,
        end_date=end_date,
        defaults={
            "enrollment_open_date": start_date,
            "enrollment_close_date": end_date,
            "is_active": False,
            "created_by": created_by,
        },
    )

    SchoolYear.objects.filter(tenant=tenant, is_active=True).exclude(
        pk=school_year.pk
    ).update(is_active=False)

    school_year.enrollment_open_date = start_date
    school_year.enrollment_close_date = end_date
    school_year.created_by = created_by
    school_year.is_active = True
    school_year.save()
    return school_year


def ensure_open_academic_period(*, tenant: Tenant, created_by):
    today = timezone.localdate()
    open_period = AcademicPeriod.objects.filter(tenant=tenant, is_closed=False).first()
    if open_period:
        return open_period

    period, _ = AcademicPeriod.objects.get_or_create(
        tenant=tenant,
        year=today.year,
        sequence=1,
        defaults={
            "period_number": 1,
            "name": "Periodo Baseline",
            "start_date": date(today.year, 1, 1),
            "end_date": date(today.year, 6, 30),
            "is_closed": False,
            "created_by": created_by,
        },
    )

    if period.is_closed:
        period.is_closed = False
        period.created_by = created_by
        period.save()

    return period


def ensure_subjects(*, tenant: Tenant, teacher, total_subjects: int):
    existing_names = set(
        Subject.objects.filter(tenant=tenant, teacher=teacher).values_list("name", flat=True)
    )
    created = 0

    for idx in range(1, total_subjects + 1):
        digest = uuid.uuid5(
            uuid.NAMESPACE_DNS,
            f"{tenant.slug}-baseline-subject-{idx}",
        ).hex
        name = f"{digest[:12]}-{digest[12:20]}"
        if name in existing_names:
            continue

        created_subject = False
        for _ in range(5):
            try:
                Subject.objects.create(
                    tenant=tenant,
                    teacher=teacher,
                    name=name,
                    code="",
                )
                created += 1
                created_subject = True
                existing_names.add(name)
                break
            except ValidationError:
                name = uuid.uuid4().hex

        if not created_subject:
            continue

    return created


def ensure_enrollments(*, tenant: Tenant, student, teacher, total_enrollments: int):
    subjects = list(
        Subject.objects.filter(tenant=tenant, teacher=teacher).order_by("id")[:total_enrollments]
    )

    created = 0
    for subject in subjects:
        _, was_created = Enrollment.objects.get_or_create(
            tenant=tenant,
            subject=subject,
            student=student,
        )
        if was_created:
            created += 1

    return created


def ensure_notifications(*, tenant: Tenant, user, total_notifications: int):
    existing_count = Notification.objects.filter(tenant=tenant, user=user).count()
    if existing_count >= total_notifications:
        return 0

    to_create = []
    for idx in range(existing_count + 1, total_notifications + 1):
        to_create.append(
            Notification(
                tenant=tenant,
                user=user,
                notification_type=Notification.NotificationType.GENERAL,
                title=f"Alerta baseline {idx}",
                message="Notificacion de prueba para baseline de carga.",
                is_read=idx % 4 == 0,
                link="/notifications",
            )
        )

    Notification.objects.bulk_create(to_create, batch_size=200)
    return len(to_create)


def ensure_conversation_and_messages(*, tenant: Tenant, primary_user, peer_user, total_messages: int):
    conversation = (
        Conversation.objects.filter(tenant=tenant, participants=primary_user)
        .filter(participants=peer_user)
        .distinct()
        .first()
    )

    if conversation is None:
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(primary_user, peer_user)

    existing_count = conversation.messages.count()
    if existing_count >= total_messages:
        return conversation, 0

    to_create = []
    for idx in range(existing_count + 1, total_messages + 1):
        sender = primary_user if idx % 2 == 0 else peer_user
        to_create.append(
            Message(
                conversation=conversation,
                sender=sender,
                content=f"Mensaje baseline {idx}",
                is_read=idx % 3 == 0,
            )
        )

    Message.objects.bulk_create(to_create, batch_size=200)
    return conversation, len(to_create)


def main():
    tenant_slug = os.getenv("LOADTEST_TENANT_SLUG", "loadtest-baseline")
    tenant_name = os.getenv("LOADTEST_TENANT_NAME", "Load Test Baseline")

    student_email = os.getenv("LOADTEST_EMAIL", "loadtest.student@aulaaldia.local")
    student_password = os.getenv("LOADTEST_PASSWORD", "Loadtest123!")

    teacher_email = os.getenv("LOADTEST_TEACHER_EMAIL", "loadtest.teacher@aulaaldia.local")
    teacher_password = os.getenv("LOADTEST_TEACHER_PASSWORD", student_password)

    peer_email = os.getenv("LOADTEST_PEER_EMAIL", "loadtest.peer@aulaaldia.local")
    peer_password = os.getenv("LOADTEST_PEER_PASSWORD", student_password)

    total_subjects = int(os.getenv("LOADTEST_SUBJECTS", "120"))
    total_enrollments = int(os.getenv("LOADTEST_ENROLLMENTS", "60"))
    total_notifications = int(os.getenv("LOADTEST_NOTIFICATIONS", "200"))
    total_messages = int(os.getenv("LOADTEST_MESSAGES", "80"))

    tenant, _ = Tenant.objects.get_or_create(
        slug=tenant_slug,
        defaults={"name": tenant_name},
    )

    if tenant.name != tenant_name:
        tenant.name = tenant_name
        tenant.save(update_fields=["name"])

    student = ensure_user(
        email=student_email,
        role=User.Roles.STUDENT,
        tenant=tenant,
        password=student_password,
        first_name="Load",
    )
    teacher = ensure_user(
        email=teacher_email,
        role=User.Roles.TEACHER,
        tenant=tenant,
        password=teacher_password,
        first_name="Teacher",
    )
    peer = ensure_user(
        email=peer_email,
        role=User.Roles.ADMIN,
        tenant=tenant,
        password=peer_password,
        first_name="Peer",
    )

    school_year = ensure_active_school_year(tenant=tenant, created_by=teacher)
    period = ensure_open_academic_period(tenant=tenant, created_by=teacher)

    created_subjects = ensure_subjects(
        tenant=tenant,
        teacher=teacher,
        total_subjects=total_subjects,
    )
    created_enrollments = ensure_enrollments(
        tenant=tenant,
        student=student,
        teacher=teacher,
        total_enrollments=total_enrollments,
    )
    created_notifications = ensure_notifications(
        tenant=tenant,
        user=student,
        total_notifications=total_notifications,
    )
    conversation, created_messages = ensure_conversation_and_messages(
        tenant=tenant,
        primary_user=student,
        peer_user=peer,
        total_messages=total_messages,
    )

    print("Baseline seed completed.")
    print(f"tenant_public_id={tenant.public_id}")
    print(f"school_year={school_year.label}")
    print(f"open_period_id={period.id}")
    print(f"student_email={student_email}")
    print(f"created_subjects={created_subjects}")
    print(f"created_enrollments={created_enrollments}")
    print(f"created_notifications={created_notifications}")
    print(f"conversation_id={conversation.id}")
    print(f"created_messages={created_messages}")


if __name__ == "__main__":
    main()
