import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from accounts.models import Membership, Tenant
from courses.models import Enrollment, Exercise, StudentExerciseResult, Subject


@pytest.mark.django_db
class TestTenantBackupRestoreCommands:
    def test_backup_and_restore_roundtrip(self, tmp_path, create_user):
        owner = create_user(
            email="owner@test.com",
            username="owner@test.com",
            role="ADMIN",
        )
        teacher = create_user(
            email="teacher_tenant@test.com",
            username="teacher_tenant@test.com",
            role="TEACHER",
        )
        student = create_user(
            email="student_tenant@test.com",
            username="student_tenant@test.com",
            role="STUDENT",
        )

        tenant = Tenant.objects.create(
            name="Tenant Backup", slug="tenant-backup", owner=owner
        )
        Membership.objects.create(
            user=owner,
            tenant=tenant,
            role=Membership.Roles.OWNER,
            is_active=True,
        )
        Membership.objects.create(
            user=teacher,
            tenant=tenant,
            role=Membership.Roles.TEACHER,
            is_active=True,
        )
        Membership.objects.create(
            user=student,
            tenant=tenant,
            role=Membership.Roles.STUDENT,
            is_active=True,
        )

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MAT-T1",
            teacher=teacher,
        )
        enrollment = Enrollment.objects.create(
            tenant=tenant,
            subject=subject,
            student=student,
        )
        exercise = Exercise.objects.create(
            tenant=tenant,
            subject=subject,
            name="Taller 1",
            order=1,
            deadline=timezone.now() + timedelta(days=3),
        )
        StudentExerciseResult.objects.create(
            tenant=tenant,
            enrollment=enrollment,
            exercise=exercise,
            score=4.5,
            status=None,
        )

        backup_file = tmp_path / "tenant_backup.json"
        call_command(
            "tenant_backup",
            tenant_id=str(tenant.public_id),
            output=str(backup_file),
        )

        assert backup_file.exists()
        payload = json.loads(backup_file.read_text(encoding="utf-8"))
        models = {entry["model"] for entry in payload}
        assert "accounts.tenant" in models
        assert "courses.subject" in models
        assert "courses.studentexerciseresult" in models

        tenant_pk = tenant.pk
        owner_pk = owner.pk
        teacher_pk = teacher.pk
        student_pk = student.pk

        StudentExerciseResult.objects.filter(tenant=tenant).delete()
        Exercise.objects.filter(tenant=tenant).delete()
        Enrollment.objects.filter(tenant=tenant).delete()
        Subject.objects.filter(tenant=tenant).delete()
        Membership.objects.filter(tenant=tenant).delete()
        Tenant.objects.filter(pk=tenant_pk).delete()
        type(owner).objects.filter(id__in=[owner_pk, teacher_pk, student_pk]).delete()

        assert not Tenant.objects.filter(pk=tenant_pk).exists()

        call_command(
            "tenant_restore",
            input=str(backup_file),
            tenant_id=str(tenant.public_id),
        )

        restored_tenant = Tenant.objects.filter(public_id=tenant.public_id).first()
        assert restored_tenant is not None
        assert Membership.objects.filter(tenant=restored_tenant).count() == 3
        assert Subject.objects.filter(tenant=restored_tenant, code="MAT-T1").exists()
        assert Enrollment.objects.filter(tenant=restored_tenant).count() == 1
        assert Exercise.objects.filter(tenant=restored_tenant, name="Taller 1").exists()
        assert StudentExerciseResult.objects.filter(tenant=restored_tenant).count() == 1

    def test_restore_validates_expected_tenant_id(self, tmp_path):
        fixture = [
            {
                "model": "accounts.tenant",
                "pk": 999,
                "fields": {
                    "public_id": "11111111-1111-1111-1111-111111111111",
                    "name": "X",
                    "slug": "x",
                    "status": "TRIAL",
                    "owner": None,
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                    "trial_ends_at": None,
                },
            }
        ]
        backup_file = tmp_path / "tenant_backup_mismatch.json"
        backup_file.write_text(json.dumps(fixture), encoding="utf-8")

        with pytest.raises(CommandError):
            call_command(
                "tenant_restore",
                input=str(backup_file),
                tenant_id="22222222-2222-2222-2222-222222222222",
            )
