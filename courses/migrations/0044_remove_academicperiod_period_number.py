from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("courses", "0043_calendar_event_targeting_and_feed"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="academicperiod",
            name="period_number",
        ),
        migrations.AlterModelOptions(
            name="academicperiod",
            options={
                "ordering": ["-year", "sequence"],
                "verbose_name": "Período Académico",
                "verbose_name_plural": "Períodos Académicos",
            },
        ),
        migrations.AlterModelOptions(
            name="bulletin",
            options={
                "ordering": ["-academic_period__year", "-academic_period__sequence"],
                "verbose_name": "Boletín",
                "verbose_name_plural": "Boletines",
            },
        ),
    ]