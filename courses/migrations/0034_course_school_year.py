from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0033_enforce_tenant_scoped_academic_periods"),
    ]

    operations = [
        migrations.AddField(
            model_name="course",
            name="school_year",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="courses",
                to="courses.schoolyear",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="course",
            name="courses_course_unique_without_period",
        ),
        migrations.RemoveConstraint(
            model_name="course",
            name="courses_course_unique_with_period",
        ),
        migrations.AddConstraint(
            model_name="course",
            constraint=models.UniqueConstraint(
                fields=["tenant", "grade_level", "section", "school_year"],
                name="courses_course_unique_with_school_year",
            ),
        ),
    ]
