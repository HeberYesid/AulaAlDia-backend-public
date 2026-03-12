import pytest
import uuid
from unittest.mock import MagicMock, patch
from accounts.models import Tenant
from accounts.tenant_context import (
    _safe_get,
    is_active_tenant,
    resolve_request_tenant,
    resolve_invitation_tenant,
    resolve_active_tenant,
    ACTIVE_TENANT_STATUSES
)
from django.contrib.auth import get_user_model

User = get_user_model()

class TestTenantContext:

    def test_safe_get(self):
        source = {"key1": "value1"}
        assert _safe_get(source, "key1") == "value1"
        assert _safe_get(source, "key2") is None
        assert _safe_get(None, "key1") is None
        
        # Test exception handling inside get
        mock_source = MagicMock()
        mock_source.get.side_effect = Exception("test")
        assert _safe_get(mock_source, "key1") is None
        
        # Test non-string return
        mock_source_2 = MagicMock()
        mock_source_2.get.return_value = 123
        assert _safe_get(mock_source_2, "key") is None

    def test_is_active_tenant(self):
        assert not is_active_tenant(None)
        
        mock_tenant = MagicMock()
        mock_tenant.status = Tenant.Status.ACTIVE
        assert is_active_tenant(mock_tenant)
        
        mock_tenant.status = Tenant.Status.TRIAL
        assert is_active_tenant(mock_tenant)
        
        mock_tenant.status = Tenant.Status.SUSPENDED
        assert not is_active_tenant(mock_tenant)

    @pytest.mark.django_db
    def test_resolve_request_tenant(self, create_user):
        assert resolve_request_tenant(None) is None
        
        request = MagicMock()
        request.headers = {}
        request.query_params = {}
        assert resolve_request_tenant(request) is None
        
        # Test invalid uuid
        request.headers = {"X-Tenant-ID": "invalid-uuid"}
        assert resolve_request_tenant(request) is None
        
        tenant = Tenant.objects.create(name="Test", slug="test", status=Tenant.Status.ACTIVE)
        public_id_str = str(tenant.public_id)
        
        request.headers = {"X-Tenant-ID": public_id_str}
        resolved = resolve_request_tenant(request)
        assert resolved.id == tenant.id
        
        # Test missing but querying by param
        request.headers = {}
        request.query_params = {"tenant_id": public_id_str}
        resolved = resolve_request_tenant(request)
        assert resolved.id == tenant.id
        
        # Test non-active tenant
        tenant.status = Tenant.Status.SUSPENDED
        tenant.save()
        resolved = resolve_request_tenant(request)
        assert resolved is None

    def test_resolve_invitation_tenant(self):
        assert resolve_invitation_tenant(None) is None
        
        invitation = MagicMock()
        mock_tenant = MagicMock()
        mock_tenant.status = Tenant.Status.ACTIVE
        
        # 1. Direct tenant
        invitation.tenant = mock_tenant
        assert resolve_invitation_tenant(invitation) == mock_tenant
        
        # 2. From created_by tenant
        invitation.tenant = None
        created_by = MagicMock()
        created_by.tenant = mock_tenant
        invitation.created_by = created_by
        assert resolve_invitation_tenant(invitation) == mock_tenant
        
        # 3. From created_by active_tenant
        created_by.tenant = None
        created_by.active_tenant = mock_tenant
        assert resolve_invitation_tenant(invitation) == mock_tenant
        
        # 4. From used_by tenant
        invitation.created_by = None
        used_by = MagicMock()
        used_by.tenant = mock_tenant
        invitation.used_by = used_by
        assert resolve_invitation_tenant(invitation) == mock_tenant
        
        # 5. From used_by active_tenant
        used_by.tenant = None
        used_by.active_tenant = mock_tenant
        assert resolve_invitation_tenant(invitation) == mock_tenant
        
        # Failed condition
        used_by.active_tenant = None
        assert resolve_invitation_tenant(invitation) is None

    @patch("accounts.tenant_context.resolve_request_tenant")
    def test_resolve_active_tenant(self, mock_resolve_req):
        request = MagicMock()
        user = MagicMock()
        user.is_authenticated = True
        
        assert resolve_active_tenant(request, None) is None
        
        user.is_authenticated = False
        assert resolve_active_tenant(request, user) is None
        
        user.is_authenticated = True
        
        # 1. With resolve_request_tenant matching user's tenant
        mock_tenant = MagicMock()
        mock_tenant.id = 1
        mock_tenant.status = Tenant.Status.ACTIVE
        mock_resolve_req.return_value = mock_tenant
        
        user.tenant = mock_tenant
        assert resolve_active_tenant(request, user) == mock_tenant
        
        # 2. resolve_request_tenant not matching, user is global admin
        user.tenant = MagicMock()
        user.tenant.id = 2
        user.is_global_admin = True
        user.has_active_support_access.return_value = True
        assert resolve_active_tenant(request, user) == mock_tenant
        
        # 3. resolve_request_tenant not matching, user NOT global admin
        user.is_global_admin = False
        assert resolve_active_tenant(request, user) is None
        
        # --- Context where resolve_request_tenant is None ---
        mock_resolve_req.return_value = None
        
        # 4. user.tenant exists and is active
        user.tenant = mock_tenant
        assert resolve_active_tenant(request, user) == mock_tenant
        
        # 5. user.tenant is None, but user.active_tenant is active
        user.tenant = None
        user.active_tenant = mock_tenant
        user.is_global_admin = True
        user.has_active_support_access.return_value = True
        assert resolve_active_tenant(request, user) == mock_tenant
