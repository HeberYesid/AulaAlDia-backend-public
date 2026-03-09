from django.db import migrations, models


def backfill_user_tenant(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    Membership = apps.get_model("accounts", "Membership")

    for user in User.objects.all().iterator():
        tenant_id = getattr(user, "tenant_id", None)
        if tenant_id is None:
            active_tenant_id = getattr(user, "active_tenant_id", None)
            if active_tenant_id:
                tenant_id = active_tenant_id
            else:
                membership_ids = list(
                    Membership.objects.filter(user_id=user.id, is_active=True)
                    .values_list("tenant_id", flat=True)
                    .distinct()[:2]
                )
                if len(membership_ids) == 1:
                    tenant_id = membership_ids[0]

        update_fields = []
        if tenant_id and user.tenant_id != tenant_id:
            user.tenant_id = tenant_id
            update_fields.append("tenant")
        if tenant_id and user.active_tenant_id != tenant_id:
            user.active_tenant_id = tenant_id
            update_fields.append("active_tenant")
        if update_fields:
            user.save(update_fields=update_fields)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0018_invitation_tenant_membership_backfill"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                help_text="Institución a la que pertenece el usuario.",
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="users",
                to="accounts.tenant",
            ),
        ),
        migrations.RunPython(backfill_user_tenant, migrations.RunPython.noop),
    ]
