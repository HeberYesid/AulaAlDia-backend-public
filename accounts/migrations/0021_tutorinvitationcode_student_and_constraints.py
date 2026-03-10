from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0020_delete_membership"),
    ]

    operations = [
        migrations.AlterField(
            model_name="tutorinvitationcode",
            name="email",
            field=models.EmailField(
                help_text="Email del acudiente a invitar", max_length=254
            ),
        ),
        migrations.AddField(
            model_name="tutorinvitationcode",
            name="student",
            field=models.ForeignKey(
                blank=True,
                help_text="Estudiante al que quedará vinculado el acudiente al aceptar.",
                limit_choices_to={"role": "STUDENT"},
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tutor_invitation_codes",
                to="accounts.user",
            ),
        ),
        migrations.AddConstraint(
            model_name="tutorinvitationcode",
            constraint=models.UniqueConstraint(
                condition=models.Q(used=False),
                fields=("student",),
                name="unique_pending_tutor_invitation_per_student",
            ),
        ),
    ]
