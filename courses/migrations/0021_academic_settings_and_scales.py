from decimal import Decimal

from django.db import migrations, models
import django.core.validators


def backfill_period_sequence(apps, schema_editor):
    AcademicPeriod = apps.get_model("courses", "AcademicPeriod")
    for period in AcademicPeriod.objects.all().iterator():
        period.sequence = period.period_number or 1
        period.save(update_fields=["sequence"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_alter_emailverificationcode_options_and_more"),
        ("courses", "0020_alter_absence_options_alter_academicperiod_options_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="GradingScale",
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
                ("name", models.CharField(max_length=120)),
                ("description", models.TextField(blank=True, default="")),
                ("is_active", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=models.deletion.CASCADE,
                        related_name="grading_scales",
                        to="accounts.tenant",
                    ),
                ),
            ],
            options={
                "verbose_name": "Escala de Valoración",
                "verbose_name_plural": "Escalas de Valoración",
                "ordering": ["name"],
            },
        ),
        migrations.CreateModel(
            name="AcademicSettings",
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
                    "period_scheme",
                    models.CharField(
                        choices=[
                            ("TRIMESTER", "Trimestral"),
                            ("SEMESTER", "Semestral"),
                            ("CYCLES", "Por ciclos"),
                        ],
                        default="TRIMESTER",
                        max_length=20,
                    ),
                ),
                (
                    "min_grade",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("1.00"),
                        max_digits=4,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.00")),
                            django.core.validators.MaxValueValidator(Decimal("5.00")),
                        ],
                    ),
                ),
                (
                    "max_grade",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("5.00"),
                        max_digits=4,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.00")),
                            django.core.validators.MaxValueValidator(Decimal("5.00")),
                        ],
                    ),
                ),
                (
                    "passing_grade",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("3.00"),
                        max_digits=4,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.00")),
                            django.core.validators.MaxValueValidator(Decimal("5.00")),
                        ],
                    ),
                ),
                ("lock_grades_after_deadline", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "active_grading_scale",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=models.deletion.SET_NULL,
                        related_name="active_in_settings",
                        to="courses.gradingscale",
                    ),
                ),
                (
                    "tenant",
                    models.OneToOneField(
                        on_delete=models.deletion.CASCADE,
                        related_name="academic_settings",
                        to="accounts.tenant",
                    ),
                ),
            ],
            options={
                "verbose_name": "Configuración Académica",
                "verbose_name_plural": "Configuraciones Académicas",
                "ordering": ["tenant__name"],
            },
        ),
        migrations.CreateModel(
            name="GradingScaleRange",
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
                ("label", models.CharField(max_length=80)),
                (
                    "min_value",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=4,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.00")),
                            django.core.validators.MaxValueValidator(Decimal("5.00")),
                        ],
                    ),
                ),
                (
                    "max_value",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=4,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.00")),
                            django.core.validators.MaxValueValidator(Decimal("5.00")),
                        ],
                    ),
                ),
                ("order", models.PositiveSmallIntegerField(default=1)),
                (
                    "scale",
                    models.ForeignKey(
                        on_delete=models.deletion.CASCADE,
                        related_name="ranges",
                        to="courses.gradingscale",
                    ),
                ),
            ],
            options={
                "verbose_name": "Rango de Escala",
                "verbose_name_plural": "Rangos de Escala",
                "ordering": ["order", "min_value"],
            },
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="grading_deadline",
            field=models.DateTimeField(
                blank=True,
                help_text="Fecha límite para edición de notas antes de bloqueo automático",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="lock_after_deadline",
            field=models.BooleanField(
                default=True,
                help_text="Bloquear edición de notas al superar la fecha límite",
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="name",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Nombre configurable del periodo. Ej: Trimestre 1, Ciclo A",
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="sequence",
            field=models.PositiveSmallIntegerField(
                default=1, help_text="Orden secuencial dentro del año académico"
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="start_date",
            field=models.DateField(
                blank=True, help_text="Fecha de inicio del periodo", null=True
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="end_date",
            field=models.DateField(
                blank=True, help_text="Fecha de fin del periodo", null=True
            ),
        ),
        migrations.AddField(
            model_name="academicperiod",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="academic_periods",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="academicperiod",
            name="period_number",
            field=models.PositiveSmallIntegerField(
                help_text="Número de periodo legado o secuencia visible del periodo"
            ),
        ),
        migrations.AlterModelOptions(
            name="academicperiod",
            options={
                "ordering": ["-year", "sequence", "period_number"],
                "verbose_name": "Período Académico",
                "verbose_name_plural": "Períodos Académicos",
            },
        ),
        migrations.AlterUniqueTogether(
            name="academicperiod",
            unique_together=set(),
        ),
        migrations.RunPython(backfill_period_sequence, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="academicperiod",
            constraint=models.UniqueConstraint(
                fields=("tenant", "year", "sequence"),
                name="courses_period_unique_tenant_year_sequence",
            ),
        ),
        migrations.AddConstraint(
            model_name="academicperiod",
            constraint=models.UniqueConstraint(
                condition=models.Q(("tenant__isnull", True)),
                fields=("year", "sequence"),
                name="courses_period_unique_year_sequence_when_tenant_null",
            ),
        ),
        migrations.AddConstraint(
            model_name="gradingscale",
            constraint=models.UniqueConstraint(
                fields=("tenant", "name"), name="courses_scale_unique_tenant_name"
            ),
        ),
        migrations.AddIndex(
            model_name="academicperiod",
            index=models.Index(
                fields=["tenant", "year", "sequence"],
                name="courses_aca_tenant__213f28_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="academicperiod",
            index=models.Index(
                fields=["tenant", "is_closed", "grading_deadline"],
                name="courses_aca_tenant__6a4f7e_idx",
            ),
        ),
    ]
