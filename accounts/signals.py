"""Account domain signals."""

from django.contrib.auth import get_user_model
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from accounts.models import Tenant

User = get_user_model()


@receiver(pre_delete, sender=Tenant)
def cleanup_users_before_tenant_delete(sender, instance: Tenant, **kwargs):
    """
    Enforce strict tenant purge semantics for users.

    Users that belonged to the tenant are deleted before the tenant row,
    so no account survives detached from its institution.
    """

    User.objects.filter(tenant=instance).delete()
