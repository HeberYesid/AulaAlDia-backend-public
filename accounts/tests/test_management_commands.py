import json
import pytest
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from accounts.models import User, Tenant


# ──────────────────────────────────────────────
#  create_admin
# ──────────────────────────────────────────────
@pytest.mark.django_db
class TestCreateAdminCommand:

    def test_create_new_admin(self):
        out = StringIO()
        call_command(
            "create_admin",
            "--email=newadmin@test.com",
            "--password=StrongPass1!",
            stdout=out,
        )
        assert User.objects.filter(email="newadmin@test.com").exists()
        user = User.objects.get(email="newadmin@test.com")
        assert user.is_superuser
        assert user.is_staff
        assert "created successfully" in out.getvalue()

    def test_create_admin_already_exists_no_update(self):
        User.objects.create_user(
            username="existing@test.com",
            email="existing@test.com",
            password="OldPass1!",
        )
        out = StringIO()
        call_command(
            "create_admin",
            "--email=existing@test.com",
            "--password=NewPass1!",
            stdout=out,
        )
        assert "already exists" in out.getvalue()

    def test_create_admin_update_existing(self):
        User.objects.create_user(
            username="update@test.com",
            email="update@test.com",
            password="OldPass1!",
        )
        out = StringIO()
        call_command(
            "create_admin",
            "--email=update@test.com",
            "--password=NewPass1!",
            "--update",
            stdout=out,
        )
        user = User.objects.get(email="update@test.com")
        assert user.is_superuser
        assert user.is_staff
        assert user.check_password("NewPass1!")
        assert "updated successfully" in out.getvalue()


# ──────────────────────────────────────────────
#  tenant_backup
# ──────────────────────────────────────────────
@pytest.mark.django_db
class TestTenantBackupCommand:

    def test_backup_invalid_uuid(self):
        with pytest.raises(CommandError, match="UUID"):
            call_command("tenant_backup", "--tenant-id=not-a-uuid", "--output=/tmp/out.json")

    def test_backup_tenant_not_found(self):
        with pytest.raises(CommandError, match="No existe"):
            call_command(
                "tenant_backup",
                "--tenant-id=00000000-0000-0000-0000-000000000001",
                "--output=/tmp/out.json",
            )

    def test_backup_success(self):
        tenant = Tenant.objects.create(name="Backup Tenant", slug="backup-tenant")
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "backup.json"
            out = StringIO()
            call_command(
                "tenant_backup",
                f"--tenant-id={tenant.public_id}",
                f"--output={output_path}",
                stdout=out,
            )
            assert output_path.exists()
            data = json.loads(output_path.read_text(encoding="utf-8"))
            assert isinstance(data, list)
            assert "completado" in out.getvalue()


# ──────────────────────────────────────────────
#  tenant_restore
# ──────────────────────────────────────────────
@pytest.mark.django_db
class TestTenantRestoreCommand:

    def test_restore_file_not_found(self):
        with pytest.raises(CommandError, match="no existe"):
            call_command("tenant_restore", "--input=/nonexistent/file.json")

    def test_restore_invalid_json(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("NOT VALID JSON {{{")
            f.flush()
            with pytest.raises(CommandError, match="JSON"):
                call_command("tenant_restore", f"--input={f.name}")

    def test_restore_invalid_tenant_id(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([], f)
            f.flush()
            with pytest.raises(CommandError, match="UUID"):
                call_command(
                    "tenant_restore", f"--input={f.name}", "--tenant-id=not-uuid"
                )

    def test_restore_tenant_id_mismatch(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([{"model": "accounts.tenant", "fields": {"public_id": "11111111-1111-1111-1111-111111111111"}}], f)
            f.flush()
            with pytest.raises(CommandError, match="no contiene"):
                call_command(
                    "tenant_restore",
                    f"--input={f.name}",
                    "--tenant-id=22222222-2222-2222-2222-222222222222",
                )

    @patch("accounts.management.commands.tenant_restore.call_command")
    def test_restore_success(self, mock_call_command):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([{"model": "accounts.user", "pk": 1, "fields": {}}], f)
            f.flush()
            out = StringIO()
            # We patch call_command to avoid actually loading fixtures
            call_command.__wrapped__ = None  # ensure we call real call_command for tenant_restore
            from accounts.management.commands.tenant_restore import Command
            cmd = Command()
            cmd.stdout = out
            # Mock the inner call_command (loaddata)
            with patch("accounts.management.commands.tenant_restore.call_command") as mock_loaddata:
                cmd.handle(input=f.name, tenant_id=None)
                mock_loaddata.assert_called_once()
                assert "completada" in out.getvalue()
