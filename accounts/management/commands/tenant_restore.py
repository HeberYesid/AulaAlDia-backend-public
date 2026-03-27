from __future__ import annotations

import json
import tempfile
from pathlib import Path
from uuid import UUID

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Restaura un backup JSON de institución generado por tenant_backup."

    def add_arguments(self, parser):
        parser.add_argument(
            "--input",
            required=True,
            help="Ruta del archivo JSON de backup a restaurar.",
        )
        parser.add_argument(
            "--tenant-id",
            required=False,
            help="Validación opcional: public_id UUID de la institución esperada en el backup.",
        )

    def handle(self, *args, **options):
        input_path = Path(options["input"]).expanduser()
        if not input_path.exists():
            raise CommandError("El archivo de backup no existe.")

        try:
            payload = json.loads(input_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CommandError("El archivo de backup no es JSON válido.") from exc

        payload = [
            entry for entry in payload if entry.get("model") != "accounts.membership"
        ]

        expected_tenant_id = options.get("tenant_id")
        if expected_tenant_id:
            try:
                expected_uuid = UUID(expected_tenant_id)
            except (TypeError, ValueError) as exc:
                raise CommandError("--tenant-id debe ser un UUID válido.") from exc

            tenants = [
                entry
                for entry in payload
                if entry.get("model") == "accounts.tenant"
                and str(entry.get("fields", {}).get("public_id", ""))
                == str(expected_uuid)
            ]
            if not tenants:
                raise CommandError(
                    "El backup no contiene la institución esperada para --tenant-id."
                )

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            delete=False,
        ) as temp_fixture:
            json.dump(payload, temp_fixture)
            temp_fixture_path = temp_fixture.name

        call_command("loaddata", temp_fixture_path, verbosity=0)

        self.stdout.write(self.style.SUCCESS("Restauración de institución completada."))
