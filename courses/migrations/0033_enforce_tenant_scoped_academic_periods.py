import django.db.models.deletion
from django.db import migrations, models


def delete_orphan_academic_periods(apps, schema_editor):
    AcademicPeriod = apps.get_model("courses", "AcademicPeriod")
    AcademicPeriod.objects.filter(tenant__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0032_bulletin_official_workflow_and_financial_hold"),
    ]

    operations = [
        migrations.RunPython(delete_orphan_academic_periods, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="academicperiod",
            name="courses_period_unique_year_sequence_when_tenant_null",
        ),
        migrations.AlterField(
            model_name="academicperiod",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="academic_periods",
                to="accounts.tenant",
            ),
        ),
    ]
