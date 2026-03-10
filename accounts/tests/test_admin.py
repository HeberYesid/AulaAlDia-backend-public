import pytest

from accounts.admin import UserAdminCreationForm
from accounts.models import Tenant, User


@pytest.mark.django_db
class TestUserAdminCreationForm:
    def test_requires_tenant(self):
        form = UserAdminCreationForm(
            data={
                "username": "admin-panel-student",
                "email": "admin-panel-student@example.com",
                "password1": "StrongPass123!",
                "password2": "StrongPass123!",
                "role": User.Roles.STUDENT,
            }
        )

        assert form.is_valid() is False
        assert "tenant" in form.errors

    def test_rejects_suspended_tenant(self):
        tenant = Tenant.objects.create(
            name="Colegio Suspendido",
            slug="colegio-suspendido",
            status=Tenant.Status.SUSPENDED,
        )
        form = UserAdminCreationForm(
            data={
                "username": "suspended-tenant-user",
                "email": "suspended-tenant-user@example.com",
                "password1": "StrongPass123!",
                "password2": "StrongPass123!",
                "role": User.Roles.STUDENT,
                "tenant": tenant.id,
            }
        )

        assert form.is_valid() is False
        assert "tenant" in form.errors

    def test_assigns_active_tenant_on_save(self):
        tenant = Tenant.objects.create(
            name="Colegio Admin",
            slug="colegio-admin",
            status=Tenant.Status.ACTIVE,
        )
        form = UserAdminCreationForm(
            data={
                "username": "tenanted-user",
                "email": "tenanted-user@example.com",
                "password1": "StrongPass123!",
                "password2": "StrongPass123!",
                "role": User.Roles.STUDENT,
                "tenant": tenant.id,
            }
        )

        assert form.is_valid(), form.errors

        user = form.save()

        assert user.tenant == tenant
        assert user.active_tenant == tenant
