import pytest
from unittest.mock import MagicMock, patch
from accounts.middleware import TenantOperationAuditMiddleware

class TestTenantOperationAuditMiddleware:
    def setup_method(self):
        self.request = MagicMock()
        self.response = MagicMock()
        self.get_response = MagicMock(return_value=self.response)
        self.middleware = TenantOperationAuditMiddleware(self.get_response)

    @patch("accounts.middleware.record_tenant_operation")
    def test_middleware_calls_record_operation(self, mock_record):
        response = self.middleware(self.request)
        
        self.get_response.assert_called_once_with(self.request)
        mock_record.assert_called_once_with(self.request, self.response)
        assert response == self.response

    @patch("accounts.middleware.record_tenant_operation")
    def test_middleware_handles_exception(self, mock_record):
        # Even if record_tenant_operation fails, the middleware should gracefully return the response
        mock_record.side_effect = Exception("Audit recording failed")
        
        response = self.middleware(self.request)
        
        self.get_response.assert_called_once_with(self.request)
        mock_record.assert_called_once_with(self.request, self.response)
        assert response == self.response
