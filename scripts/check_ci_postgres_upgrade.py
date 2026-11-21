"""Ensayo de actualización desde el estado histórico publicado en fc17945."""

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def check_upgrade():
    if settings.SETTINGS_MODULE != "config.settings.ci" or connection.vendor != "postgresql":
        raise RuntimeError("El ensayo requiere PostgreSQL y el perfil de CI.")
    connection.ensure_connection()
    if not connection.connection.info.dbname.startswith("aula_ci_upgrade"):
        raise RuntimeError("El ensayo requiere una base separada aula_ci_upgrade*.")
    if connection.introspection.table_names():
        raise RuntimeError("La base de actualización debe empezar vacía.")

    executor = MigrationExecutor(connection)
    baseline = {
        "accounts": ("accounts", "0034_tenant_timezone"),
        "courses": ("courses", "0044_remove_academicperiod_period_number"),
    }
    targets = [baseline.get(app, (app, name)) for app, name in executor.loader.graph.leaf_nodes()]
    historical = executor.migrate(targets).apps
    HistoricalTenant = historical.get_model("accounts", "Tenant")
    HistoricalGrade = historical.get_model("courses", "GradeLevel")
    expected = []
    for key in ("a", "b"):
        tenant = HistoricalTenant.objects.create(name=f"Colegio {key}", slug=f"ensayo-{key}")
        grade = HistoricalGrade.objects.create(tenant_id=tenant.pk, name=f"Grado {key}")
        expected.append((grade.pk, tenant.pk, grade.name, tenant.public_id, tenant.slug))

    call_command("migrate", interactive=False, verbosity=0)
    call_command("migrate", check=True, verbosity=0)
    current = MigrationExecutor(connection).loader.project_state().apps
    grades = current.get_model("courses", "GradeLevel").objects.filter(
        pk__in=[row[0] for row in expected]
    )
    actual = grades.values_list("pk", "tenant_id", "name", "tenant__public_id", "tenant__slug")
    if set(actual) != set(expected):
        raise RuntimeError("La actualización no conservó las dos filas y su institución.")
    print("Actualización desde el baseline de ensayo fc17945: identidades y datos A/B conservados.")


check_upgrade()
