from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_alter_emailverificationcode_options_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="role",
            field=models.CharField(
                choices=[
                    ("ADMIN", "Administrador"),
                    ("TEACHER", "Profesor"),
                    ("TUTOR", "Acudiente"),
                    ("STUDENT", "Estudiante"),
                ],
                default="STUDENT",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="user",
            name="tutor",
            field=models.ForeignKey(
                blank=True,
                help_text="Acudiente asignado al estudiante",
                limit_choices_to={"role": "TUTOR"},
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="students",
                to="accounts.user",
                verbose_name="Acudiente",
            ),
        ),
        migrations.AlterField(
            model_name="membership",
            name="role",
            field=models.CharField(
                choices=[
                    ("OWNER", "Propietario"),
                    ("ADMIN", "Administrador"),
                    ("TEACHER", "Profesor"),
                    ("TUTOR", "Acudiente"),
                    ("STUDENT", "Estudiante"),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="tutorinvitationcode",
            name="email",
            field=models.EmailField(
                help_text="Email del acudiente a invitar",
                max_length=254,
                unique=True,
            ),
        ),
        migrations.AlterModelOptions(
            name="tutorinvitationcode",
            options={
                "ordering": ["-created_at"],
                "verbose_name": "Código de Invitación de Acudiente",
                "verbose_name_plural": "Códigos de Invitación de Acudientes",
            },
        ),
    ]
