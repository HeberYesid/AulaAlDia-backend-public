from django.db import migrations, models


def squash_duplicate_daily_shifts(apps, schema_editor):
    Shift = apps.get_model("courses", "TeacherAttendanceShift")

    duplicate_groups = (
        Shift.objects.values("tenant_id", "teacher_id", "working_date")
        .annotate(total=models.Count("id"))
        .filter(total__gt=1)
    )

    for group in duplicate_groups.iterator():
        shifts = Shift.objects.filter(
            tenant_id=group["tenant_id"],
            teacher_id=group["teacher_id"],
            working_date=group["working_date"],
        ).order_by("check_in_at", "id")

        primary = shifts.first()
        if primary is None:
            continue

        earliest_check_in = shifts.aggregate(value=models.Min("check_in_at"))["value"]
        has_open_shift = shifts.filter(check_out_at__isnull=True).exists()
        latest_check_out = None
        if not has_open_shift:
            latest_check_out = shifts.aggregate(value=models.Max("check_out_at"))["value"]

        update_fields = []
        if earliest_check_in is not None and primary.check_in_at != earliest_check_in:
            primary.check_in_at = earliest_check_in
            update_fields.append("check_in_at")
        if primary.check_out_at != latest_check_out:
            primary.check_out_at = latest_check_out
            update_fields.append("check_out_at")
        if update_fields:
            update_fields.append("updated_at")
            primary.save(update_fields=update_fields)

        shifts.exclude(pk=primary.pk).delete()


def noop_reverse(apps, schema_editor):
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0039_observation_occurred_on"),
    ]

    operations = [
        migrations.RunPython(
            code=squash_duplicate_daily_shifts,
            reverse_code=noop_reverse,
        ),
        migrations.AddConstraint(
            model_name="teacherattendanceshift",
            constraint=models.UniqueConstraint(
                fields=("tenant", "teacher", "working_date"),
                name="courses_teacher_attendance_unique_daily_shift",
            ),
        ),
    ]
