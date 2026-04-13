from django.db import migrations, models
from django.utils import timezone


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0038_teacherevaluationextraresponse_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="observation",
            name="occurred_on",
            field=models.DateField(
                blank=True,
                help_text="Fecha en la que ocurrieron los hechos",
                null=True,
            ),
        ),
        migrations.RunSQL(
            sql="UPDATE courses_observation SET occurred_on = DATE(created_at) WHERE occurred_on IS NULL;",
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AlterField(
            model_name="observation",
            name="occurred_on",
            field=models.DateField(
                default=timezone.localdate,
                help_text="Fecha en la que ocurrieron los hechos",
            ),
        ),
    ]
