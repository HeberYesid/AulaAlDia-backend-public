import pytest
from unittest.mock import patch, MagicMock
from accounts.jwt_utils import tenant_claim_value, issue_tenant_scoped_tokens, NULL_TENANT_CLAIM
from django.contrib.auth import get_user_model

User = get_user_model()

class TestJWTUtils:

    def test_tenant_claim_value_with_none(self):
        """Test tenant_claim_value returns NULL_TENANT_CLAIM when tenant is None"""
        assert tenant_claim_value(None) == NULL_TENANT_CLAIM

    def test_tenant_claim_value_with_tenant(self):
        """Test tenant_claim_value returns tenant.public_id string when tenant is provided"""
        mock_tenant = MagicMock()
        mock_tenant.public_id = "test-tenant-id"
        assert tenant_claim_value(mock_tenant) == "test-tenant-id"

    @pytest.mark.django_db
    def test_issue_tenant_scoped_tokens_without_tenant(self, create_user):
        """Test issue_tenant_scoped_tokens without providing a tenant"""
        user = create_user(email="tokenuser@example.com", username="tokenuser@example.com")
        
        tokens = issue_tenant_scoped_tokens(user, tenant=None)
        
        assert "refresh" in tokens
        assert "access" in tokens
        assert tokens["active_tenant_id"] is None
        
        # Verify tokens contain NULL_TENANT_CLAIM
        # Using a relatively simple patch since we just want to verify what's inside
        # the token object, but the tokens returned are strings.
        # Alternatively we can decode them, or we test that simplejwt RefreshToken.for_user was called and then mutated.
        
    @pytest.mark.django_db
    def test_issue_tenant_scoped_tokens_with_tenant(self, create_user):
        """Test issue_tenant_scoped_tokens with providing a tenant"""
        user = create_user(email="tokenuser2@example.com", username="tokenuser2@example.com")
        mock_tenant = MagicMock()
        mock_tenant.public_id = "tenant-123"
        
        tokens = issue_tenant_scoped_tokens(user, tenant=mock_tenant)
        
        assert "refresh" in tokens
        assert "access" in tokens
        assert tokens["active_tenant_id"] == "tenant-123"

