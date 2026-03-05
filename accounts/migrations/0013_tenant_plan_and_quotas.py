from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_globalsupportaccessaudit"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="max_students",
            field=models.PositiveIntegerField(
                blank=True,
                default=200,
                help_text="Límite de estudiantes activos por tenant (None o <=0 = sin límite)",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="max_subjects",
            field=models.PositiveIntegerField(
                blank=True,
                default=10,
                help_text="Límite de materias por tenant (None o <=0 = sin límite)",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="plan",
            field=models.CharField(
                choices=[
                    ("FREE", "Free"),
                    ("SCHOOL", "School"),
                    ("ENTERPRISE", "Enterprise"),
                ],
                default="FREE",
                max_length=20,
            ),
        ),
    ]
