import pytest
import copy
from unittest.mock import MagicMock, patch
from accounts.audit import (
    _sanitize_value,
    extract_request_payload,
    _build_operation_descriptor,
    _request_ip_address,
    should_log_request,
    resolve_audit_tenant,
    SENSITIVE_KEYS,
)
from accounts.models import Tenant, TenantOperationAudit


class TestAuditSanitization:
    def test_sanitize_value_dict(self):
        payload = {"name": "Test", "password": "secret_password"}
        sanitized = _sanitize_value(payload)
        assert sanitized["name"] == "Test"
        assert sanitized["password"] == "[redacted]"

    def test_sanitize_value_nested_dict(self):
        payload = {"user": {"email": "test@test.com", "refresh": "refresh_token"}}
        sanitized = _sanitize_value(payload)
        assert sanitized["user"]["email"] == "test@test.com"
        assert sanitized["user"]["refresh"] == "[redacted]"

    def test_sanitize_value_list(self):
        payload = [{"name": "item1"}, {"password": "pass"}]
        sanitized = _sanitize_value(payload)
        assert len(sanitized) == 2
        assert sanitized[0]["name"] == "item1"
        assert sanitized[1]["password"] == "[redacted]"

    def test_sanitize_value_max_depth(self):
        payload = {"level1": {"level2": {"level3": {"level4": {"level5": {"level6": "deep"}}}}}}
        sanitized = _sanitize_value(payload)
        assert sanitized["level1"]["level2"]["level3"]["level4"]["level5"] == "[max-depth]"

    def test_sanitize_value_long_string(self):
        long_str = "A" * 600
        sanitized = _sanitize_value(long_str)
        assert sanitized.endswith("...[truncated]")
        assert len(sanitized) == 500 + len("...[truncated]")


class TestAuditExtractRequestPayload:
    def test_extract_request_payload_with_data_attr(self):
        request = MagicMock()
        request.method = "POST"
        request.data = {"key": "value", "password": "test"}
        request._request.META = {"CONTENT_TYPE": "application/json"}
        request.FILES = None

        payload = extract_request_payload(request)
        assert payload["key"] == "value"
        assert payload["password"] == "[redacted]"

    def test_extract_request_payload_json_body(self):
        request = MagicMock()
        request.method = "POST"
        del request.data  # delete data attr
        request._request.META = {"CONTENT_TYPE": "application/json"}
        request._request.body = b'{"field": "data", "token": "secret"}'
        request._request.encoding = "utf-8"

        payload = extract_request_payload(request)
        assert payload["field"] == "data"
        assert payload["token"] == "[redacted]"

    def test_extract_request_payload_multipart(self):
        request = MagicMock()
        request.method = "POST"
        del request.data
        request._request.META = {"CONTENT_TYPE": "multipart/form-data"}

        # mock post dict
        request._request.POST = MagicMock()
        request._request.POST.keys.return_value = ["field"]
        request._request.POST.getlist.return_value = ["test_val"]
        request._request.POST.get.return_value = "test_val"

        request._request.FILES = None

        payload = extract_request_payload(request)
        assert payload["field"] == "test_val"


class TestAuditRequestHelpers:
    def test_request_ip_address_forwarded(self):
        request = MagicMock()
        request._request.META = {"HTTP_X_FORWARDED_FOR": "192.168.1.1, 10.0.0.1"}
        assert _request_ip_address(request) == "192.168.1.1"

    def test_request_ip_address_remote_addr(self):
        request = MagicMock()
        request._request.META = {"REMOTE_ADDR": "127.0.0.1"}
        assert _request_ip_address(request) == "127.0.0.1"

    def test_should_log_request(self):
        request = MagicMock()
        response = MagicMock()
        response.status_code = 200
        request._request._tenant_operation_audit_logged = False

        request.method = "GET"
        assert not should_log_request(request, response)

        request.method = "POST"
        request.path = "/api/v1/auth/token/refresh/"
        assert not should_log_request(request, response)

        request.path = "/api/v1/courses/subjects/"
        assert should_log_request(request, response)

        response.status_code = 500
        assert not should_log_request(request, response)


class TestAuditOperationDescriptor:
    def test_build_operation_descriptor_post(self):
        request = MagicMock()
        request.method = "POST"
        request.path = "/api/v1/courses/subjects/"
        request.resolver_match.view_name = "subject-list"
        request.resolver_match.kwargs = {}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "SUBJECT_CREATED"
        target_type = desc["target_type"]
        assert "subject" in target_type.lower()

    def test_build_operation_descriptor_put_detail(self):
        request = MagicMock()
        request.method = "PUT"
        request.path = "/api/v1/courses/subjects/1/"
        request.resolver_match.view_name = "subject-detail"
        request.resolver_match.kwargs = {"pk": "1"}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "SUBJECT_UPDATED"
        assert desc["target_id"] == "1"

    def test_build_operation_descriptor_teacher_attendance_check_in(self):
        request = MagicMock()
        request.method = "POST"
        request.path = "/api/v1/courses/teacher-attendance/check-in/"
        request.resolver_match.view_name = "teacher-attendance-check-in"
        request.resolver_match.kwargs = {}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "TEACHER_ATTENDANCE_CHECKED_IN"
        assert desc["target_type"] == "teacher_attendance_shift"
        assert desc["category"] == TenantOperationAudit.Category.ACADEMIC

    def test_build_operation_descriptor_teacher_attendance_check_out(self):
        request = MagicMock()
        request.method = "POST"
        request.path = "/api/v1/courses/teacher-attendance/check-out/"
        request.resolver_match.view_name = "teacher-attendance-check-out"
        request.resolver_match.kwargs = {}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "TEACHER_ATTENDANCE_CHECKED_OUT"
        assert desc["target_type"] == "teacher_attendance_shift"
        assert desc["category"] == TenantOperationAudit.Category.ACADEMIC

    def test_build_operation_descriptor_teacher_evaluation_post_is_academic(self):
        request = MagicMock()
        request.method = "POST"
        request.path = "/api/v1/courses/teacher-evaluation/"
        request.resolver_match.view_name = "teacher-evaluation-list"
        request.resolver_match.kwargs = {}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "TEACHER_EVALUATION_CREATED"
        assert desc["summary"] == "Creó evaluación docente"
        assert desc["category"] == TenantOperationAudit.Category.ACADEMIC

    def test_build_operation_descriptor_announcement_post_is_academic(self):
        request = MagicMock()
        request.method = "POST"
        request.path = "/api/v1/courses/announcements/"
        request.resolver_match.view_name = "announcement-list"
        request.resolver_match.kwargs = {}

        desc = _build_operation_descriptor(request, {})
        assert desc["action"] == "ANNOUNCEMENT_CREATED"
        assert desc["summary"] == "Creó anuncio"
        assert desc["category"] == TenantOperationAudit.Category.ACADEMIC


@pytest.mark.django_db
class TestAuditTenantResolver:
    @patch("accounts.audit.resolve_request_tenant")
    @patch("accounts.audit.resolve_active_tenant")
    def test_resolve_audit_tenant_from_request_tenant(self, mock_active, mock_req_tenant):
        request = MagicMock()
        user = MagicMock()
        tenant = Tenant.objects.create(name="mock", slug="mock")
        mock_req_tenant.return_value = tenant

        assert resolve_audit_tenant(request, user) == tenant
        mock_active.assert_not_called()

    @patch("accounts.audit.resolve_request_tenant")
    @patch("accounts.audit.resolve_active_tenant")
    def test_resolve_audit_tenant_from_payload(self, mock_active, mock_req_tenant):
        mock_req_tenant.return_value = None
        request = MagicMock()
        request.resolver_match = None
        user = MagicMock()
        tenant = Tenant.objects.create(name="mock2", slug="mock2", status=Tenant.Status.ACTIVE)

        payload = {"tenant_id": str(tenant.public_id)}
        assert resolve_audit_tenant(request, user, payload).id == tenant.id
        mock_active.assert_not_called()
