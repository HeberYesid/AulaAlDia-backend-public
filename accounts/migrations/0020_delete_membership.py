from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0019_user_single_tenant"),
    ]

    operations = [
        migrations.DeleteModel(
            name="Membership",
        ),
    ]
