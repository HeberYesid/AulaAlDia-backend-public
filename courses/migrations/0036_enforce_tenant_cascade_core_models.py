from django.db import migrations, models
import django.db.models.deletion


def _delete_unscoped_records(apps, schema_editor):
    model_names = [
        "Subject",
        "Enrollment",
        "Exercise",
        "StudentExerciseResult",
        "Observation",
        "Absence",
        "TeacherEvaluation",
        "Notification",
        "Bulletin",
        "BulletinEntry",
    ]

    for model_name in model_names:
        model = apps.get_model("courses", model_name)
        model.objects.filter(tenant__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0035_enforce_tenant_isolation_calendar_announcements"),
    ]

    operations = [
        migrations.RunPython(_delete_unscoped_records, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="subject",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="subjects",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="enrollment",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="enrollments",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="exercise",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="exercises",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="studentexerciseresult",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="student_exercise_results",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="observation",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="observations",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="absence",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="absences",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="teacherevaluation",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="teacher_evaluations",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="notification",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="course_notifications",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="bulletin",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="bulletins",
                to="accounts.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="bulletinentry",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="bulletin_entries",
                to="accounts.tenant",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="absence",
            name="courses_absence_unique_enrollment_date_when_tenant_null",
        ),
        migrations.RemoveConstraint(
            model_name="enrollment",
            name="courses_enrollment_unique_subject_student_when_tenant_null",
        ),
        migrations.RemoveConstraint(
            model_name="studentexerciseresult",
            name="courses_result_unique_enrollment_exercise_when_tenant_null",
        ),
        migrations.RemoveConstraint(
            model_name="teacherevaluation",
            name="courses_teacher_eval_unique_enrollment_period_when_tenant_null",
        ),
        migrations.RemoveConstraint(
            model_name="bulletin",
            name="courses_bulletin_unique_student_period_when_tenant_null",
        ),
        migrations.RemoveConstraint(
            model_name="bulletinentry",
            name="courses_bulletin_entry_unique_bulletin_enrollment_when_tenant_null",
        ),
    ]
