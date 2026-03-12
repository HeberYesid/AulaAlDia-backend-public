from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0021_tutorinvitationcode_student_and_constraints"),
    ]

    operations = [
        migrations.CreateModel(
            name="TenantOperationAudit",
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
                    "actor_email",
                    models.EmailField(blank=True, default="", max_length=254),
                ),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("ACADEMIC", "Académico"),
                            ("USER_MANAGEMENT", "Gestión de usuarios"),
                            ("ACCESS", "Accesos y sesiones"),
                            ("CONFIGURATION", "Configuración"),
                            ("MESSAGING", "Mensajería"),
                            ("OTHER", "Otro"),
                        ],
                        max_length=30,
                    ),
                ),
                ("action", models.CharField(max_length=100)),
                ("summary", models.CharField(max_length=255)),
                ("method", models.CharField(max_length=10)),
                ("path", models.CharField(max_length=255)),
                ("view_name", models.CharField(blank=True, default="", max_length=120)),
                (
                    "target_type",
                    models.CharField(blank=True, default="", max_length=80),
                ),
                ("target_id", models.CharField(blank=True, default="", max_length=80)),
                ("status_code", models.PositiveSmallIntegerField()),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("user_agent", models.TextField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="tenant_operation_audits",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="operation_audits",
                        to="accounts.tenant",
                    ),
                ),
            ],
            options={
                "verbose_name": "Auditoría Operativa",
                "verbose_name_plural": "Auditorías Operativas",
                "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="tenantoperationaudit",
            index=models.Index(
                fields=["tenant", "created_at"],
                name="accounts_ten_tenant__6551d6_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="tenantoperationaudit",
            index=models.Index(
                fields=["category", "created_at"],
                name="accounts_ten_categor_0775b3_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="tenantoperationaudit",
            index=models.Index(
                fields=["action", "created_at"],
                name="accounts_ten_action__3f5449_idx",
            ),
        ),
    ]
