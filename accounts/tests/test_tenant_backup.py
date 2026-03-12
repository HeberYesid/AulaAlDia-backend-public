import pytest
from accounts.tenant_backup import _related_user_ids, build_tenant_backup_fixture
from accounts.models import Tenant
from django.contrib.auth import get_user_model
from courses.models import Subject, Enrollment

User = get_user_model()

@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")

@pytest.mark.django_db
class TestTenantBackup:
    
    def test_related_user_ids(self, admin_tenant, admin_user, student_user, teacher_user):
        admin_tenant.owner = admin_user
        admin_tenant.save()
        admin_user.tenant = admin_tenant
        admin_user.save()
        student_user.tenant = admin_tenant
        student_user.save()
        teacher_user.tenant = admin_tenant
        teacher_user.save()
        
        # create a related object
        Subject.objects.create(name="Math", teacher=teacher_user, tenant=admin_tenant)
        Enrollment.objects.create(student=student_user, subject=Subject.objects.first(), tenant=admin_tenant)
        
        user_ids = _related_user_ids(admin_tenant)
        
        assert admin_user.id in user_ids
        assert student_user.id in user_ids
        assert teacher_user.id in user_ids

    def test_build_tenant_backup_fixture(self, admin_tenant, admin_user, student_user):
        admin_tenant.owner = admin_user
        admin_tenant.save()
        student_user.tenant = admin_tenant
        student_user.save()
        
        fixture = build_tenant_backup_fixture(admin_tenant)
        
        assert isinstance(fixture, list)
        
        model_types = {item["model"] for item in fixture if "model" in item}
        
        # at least Users and the Tenant should be present
        assert "accounts.user" in model_types
        assert "accounts.tenant" in model_types
        
        # verifying contents
        tenant_entries = [i for i in fixture if i["model"] == "accounts.tenant"]
        assert len(tenant_entries) == 1
        assert tenant_entries[0]["pk"] == admin_tenant.id
