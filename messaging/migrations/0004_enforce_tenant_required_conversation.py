from django.db import migrations, models
import django.db.models.deletion


def _delete_unscoped_conversations(apps, schema_editor):
    Conversation = apps.get_model("messaging", "Conversation")
    Conversation.objects.filter(tenant__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("messaging", "0003_alter_conversation_options_alter_message_options"),
    ]

    operations = [
        migrations.RunPython(_delete_unscoped_conversations, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="conversation",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="conversations",
                to="accounts.tenant",
            ),
        ),
    ]
