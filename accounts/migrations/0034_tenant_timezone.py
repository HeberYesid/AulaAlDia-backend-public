from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0033_enforce_tenant_cascade_invitations"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="timezone",
            field=models.CharField(
                default="America/Bogota",
                help_text="Timezone institucional IANA usada como fuente de verdad para horarios.",
                max_length=64,
            ),
        ),
    ]
