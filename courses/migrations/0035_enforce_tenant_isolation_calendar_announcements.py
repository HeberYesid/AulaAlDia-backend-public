from django.db import migrations, models
import django.db.models.deletion


def _delete_unscoped_calendar_data(apps, schema_editor):
    CalendarEvent = apps.get_model("courses", "CalendarEvent")
    Announcement = apps.get_model("courses", "Announcement")

    CalendarEvent.objects.filter(tenant__isnull=True).delete()
    Announcement.objects.filter(tenant__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0035_subject_course_required"),
    ]

    operations = [
        migrations.RunPython(
            _delete_unscoped_calendar_data,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="calendarevent",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="calendar_events",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="announcement",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="announcements",
                to="accounts.tenant",
            ),
        ),
    ]
