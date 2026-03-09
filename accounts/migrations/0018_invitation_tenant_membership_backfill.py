from django.db import migrations, models


def backfill_invitation_tenants_and_memberships(apps, schema_editor):
    Membership = apps.get_model("accounts", "Membership")
    TeacherInvitationCode = apps.get_model("accounts", "TeacherInvitationCode")
    TutorInvitationCode = apps.get_model("accounts", "TutorInvitationCode")
    User = apps.get_model("accounts", "User")

    def infer_tenant_id(user):
        if user is None:
            return None

        active_tenant_id = getattr(user, "active_tenant_id", None)
        if (
            active_tenant_id
            and Membership.objects.filter(
                user_id=user.id,
                tenant_id=active_tenant_id,
                is_active=True,
            ).exists()
        ):
            return active_tenant_id

        tenant_ids = list(
            Membership.objects.filter(user_id=user.id, is_active=True)
            .values_list("tenant_id", flat=True)
            .distinct()[:2]
        )
        if len(tenant_ids) == 1:
            return tenant_ids[0]
        return None

    def sync_membership(invitation_model, role_value):
        for invitation in invitation_model.objects.select_related(
            "created_by",
            "used_by",
        ).iterator():
            tenant_id = (
                invitation.tenant_id
                or infer_tenant_id(invitation.created_by)
                or infer_tenant_id(invitation.used_by)
            )

            if tenant_id and invitation.tenant_id != tenant_id:
                invitation.tenant_id = tenant_id
                invitation.save(update_fields=["tenant"])

            if not tenant_id or not invitation.used_by_id:
                continue

            membership, _ = Membership.objects.get_or_create(
                user_id=invitation.used_by_id,
                tenant_id=tenant_id,
                defaults={"role": role_value, "is_active": True},
            )

            membership_updates = []
            if membership.role != role_value:
                membership.role = role_value
                membership_updates.append("role")
            if not membership.is_active:
                membership.is_active = True
                membership_updates.append("is_active")
            if membership_updates:
                membership.save(update_fields=membership_updates)

            User.objects.filter(
                pk=invitation.used_by_id,
                active_tenant__isnull=True,
            ).update(active_tenant_id=tenant_id)

    sync_membership(TeacherInvitationCode, "TEACHER")
    sync_membership(TutorInvitationCode, "TUTOR")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0017_rename_tutor_labels_to_acudiente"),
    ]

    operations = [
        migrations.AddField(
            model_name="teacherinvitationcode",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="teacher_invitation_codes",
                to="accounts.tenant",
            ),
        ),
        migrations.AddField(
            model_name="tutorinvitationcode",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="tutor_invitation_codes",
                to="accounts.tenant",
            ),
        ),
        migrations.RunPython(
            backfill_invitation_tenants_and_memberships,
            migrations.RunPython.noop,
        ),
    ]
