from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from accounts.models import Tenant
from accounts.tenant_backup import build_tenant_backup_fixture


class Command(BaseCommand):
    help = "Exporta backup JSON de una institución con sus datos relacionados."

    def add_arguments(self, parser):
        parser.add_argument(
            "--tenant-id",
            required=True,
            help="Public ID (UUID) de la institución a exportar.",
        )
        parser.add_argument(
            "--output",
            required=True,
            help="Ruta del archivo de salida JSON.",
        )

    def handle(self, *args, **options):
        tenant_id_raw = options["tenant_id"]
        output_path = Path(options["output"]).expanduser()

        try:
            tenant_uuid = UUID(tenant_id_raw)
        except (TypeError, ValueError) as exc:
            raise CommandError("--tenant-id debe ser un UUID válido.") from exc

        tenant = Tenant.objects.filter(public_id=tenant_uuid).first()
        if not tenant:
            raise CommandError("No existe una institución con ese public_id.")

        fixture_entries = build_tenant_backup_fixture(tenant)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(fixture_entries, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Backup de institución completado: {output_path} ({len(fixture_entries)} registros)."
            )
        )
