from django.db import migrations, models


def migrate_free_to_school(apps, schema_editor):
    Tenant = apps.get_model("accounts", "Tenant")
    Tenant.objects.filter(plan="FREE").update(plan="SCHOOL")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0025_alter_tenantaccessaudit_action"),
    ]

    operations = [
        migrations.RunPython(migrate_free_to_school, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="tenant",
            name="plan",
            field=models.CharField(
                choices=[
                    ("SCHOOL", "School"),
                    ("ENTERPRISE", "Enterprise"),
                ],
                default="SCHOOL",
                max_length=20,
            ),
        ),
    ]
