from django.db import migrations, models


def _backfill_calendar_event_targeting(apps, schema_editor):
    CalendarEvent = apps.get_model("courses", "CalendarEvent")
    CalendarEvent.objects.all().update(
        target_scope="ALL",
        target_roles=[],
    )


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0042_scheduleslot_and_subject_teacher_course_idx"),
    ]

    operations = [
        migrations.AddField(
            model_name="calendarevent",
            name="target_scope",
            field=models.CharField(
                choices=[
                    ("ALL", "Toda la institución"),
                    ("ROLES", "Por roles"),
                    ("COURSES", "Por cursos"),
                ],
                default="ALL",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="calendarevent",
            name="target_roles",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="calendarevent",
            name="target_courses",
            field=models.ManyToManyField(
                blank=True,
                related_name="calendar_events",
                to="courses.course",
            ),
        ),
        migrations.RunPython(
            _backfill_calendar_event_targeting,
            migrations.RunPython.noop,
        ),
    ]