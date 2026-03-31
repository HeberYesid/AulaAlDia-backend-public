import logging
from unittest.mock import MagicMock, patch

from accounts.middleware import (
    ApiRequestObservabilityMiddleware,
    TenantOperationAuditMiddleware,
)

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


class TestApiRequestObservabilityMiddleware:
    def setup_method(self):
        self.response = MagicMock(status_code=200)
        self.get_response = MagicMock(return_value=self.response)
        self.middleware = ApiRequestObservabilityMiddleware(self.get_response)

    @staticmethod
    def _build_request(path="/api/v1/courses/subjects/", method="GET"):
        request = MagicMock()
        request.path = path
        request.method = method
        request.headers = {"X-Tenant-ID": "tenant-public-id"}
        request.META = {"QUERY_STRING": "limit=10"}
        request.user = MagicMock(
            is_authenticated=True,
            id=101,
            role="ADMIN",
            tenant_id=9,
        )
        return request

    @patch("accounts.middleware.api_logger")
    def test_logs_api_request_with_context(self, mock_logger, settings):
        settings.API_REQUEST_LOGGING_ENABLED = True
        settings.API_SLOW_REQUEST_THRESHOLD_MS = 10000

        request = self._build_request()
        response = self.middleware(request)

        assert response == self.response
        self.get_response.assert_called_once_with(request)
        mock_logger.log.assert_called_once()

        log_level = mock_logger.log.call_args.args[0]
        log_extra = mock_logger.log.call_args.kwargs["extra"]

        assert log_level == logging.INFO
        assert log_extra["event"] == "api_request"
        assert log_extra["method"] == "GET"
        assert log_extra["path"] == "/api/v1/courses/subjects/"
        assert log_extra["status_code"] == 200
        assert log_extra["user_id"] == 101
        assert log_extra["user_role"] == "ADMIN"
        assert log_extra["user_tenant_id"] == 9
        assert log_extra["header_tenant_id"] == "tenant-public-id"

    @patch("accounts.middleware.api_logger")
    def test_skips_non_api_requests(self, mock_logger, settings):
        settings.API_REQUEST_LOGGING_ENABLED = True

        request = self._build_request(path="/health/")
        response = self.middleware(request)

        assert response == self.response
        self.get_response.assert_called_once_with(request)
        mock_logger.log.assert_not_called()

    @patch("accounts.middleware.time.perf_counter", side_effect=[10.0, 12.0])
    @patch("accounts.middleware.api_logger")
    def test_marks_slow_requests_as_warning(
        self,
        mock_logger,
        _mock_perf_counter,
        settings,
    ):
        settings.API_REQUEST_LOGGING_ENABLED = True
        settings.API_SLOW_REQUEST_THRESHOLD_MS = 800

        request = self._build_request()
        response = self.middleware(request)

        assert response == self.response
        mock_logger.log.assert_called_once()

        log_level = mock_logger.log.call_args.args[0]
        log_extra = mock_logger.log.call_args.kwargs["extra"]

        assert log_level == logging.WARNING
        assert log_extra["event"] == "api_request_slow"
        assert log_extra["latency_ms"] == 2000
