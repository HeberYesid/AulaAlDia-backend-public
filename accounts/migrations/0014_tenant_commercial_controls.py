from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0013_tenant_plan_and_quotas"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="max_members",
            field=models.PositiveIntegerField(
                blank=True,
                default=250,
                help_text="Límite total de miembros activos por tenant (None o <=0 = sin límite)",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="max_teachers",
            field=models.PositiveIntegerField(
                blank=True,
                default=5,
                help_text="Límite de docentes activos por tenant (None o <=0 = sin límite)",
                null=True,
            ),
        ),
        migrations.CreateModel(
            name="TenantCommercialAudit",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "action",
                    models.CharField(
                        choices=[("UPDATE", "Actualizar plan/cuotas")],
                        max_length=20,
                    ),
                ),
                ("reason", models.CharField(max_length=500)),
                ("previous_data", models.JSONField(default=dict)),
                ("new_data", models.JSONField(default=dict)),
                (
                    "ip_address",
                    models.GenericIPAddressField(blank=True, null=True),
                ),
                ("user_agent", models.TextField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="tenant_commercial_audits",
                        to="accounts.user",
                    ),
                ),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="commercial_audits",
                        to="accounts.tenant",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
    ]
