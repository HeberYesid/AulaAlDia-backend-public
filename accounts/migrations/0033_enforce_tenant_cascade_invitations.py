from django.db import migrations, models
import django.db.models.deletion


def _delete_unscoped_invitations(apps, schema_editor):
    TeacherInvitationCode = apps.get_model("accounts", "TeacherInvitationCode")
    TutorInvitationCode = apps.get_model("accounts", "TutorInvitationCode")

    TeacherInvitationCode.objects.filter(tenant__isnull=True).delete()
    TutorInvitationCode.objects.filter(tenant__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0032_alter_contactmessage_subject_choices"),
    ]

    operations = [
        migrations.RunPython(_delete_unscoped_invitations, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="teacherinvitationcode",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="teacher_invitation_codes",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="tutorinvitationcode",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tutor_invitation_codes",
                to="accounts.tenant",
            ),
        ),
    ]
