import logging
import time

from django.conf import settings

from .audit import record_tenant_operation


api_logger = logging.getLogger("aulaaldia.api")


class TenantOperationAuditMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            record_tenant_operation(request, response)
        except Exception:
            return response
        return response


class ApiRequestObservabilityMiddleware:
    """Log API request latency/status with tenant and user context metadata."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        is_api_request = request.path.startswith("/api/")
        should_log = (
            is_api_request
            and getattr(settings, "API_REQUEST_LOGGING_ENABLED", True)
        )

        if not should_log:
            return self.get_response(request)

        start = time.perf_counter()
        response = None
        raised_exc = None

        try:
            response = self.get_response(request)
            return response
        except Exception as exc:
            raised_exc = exc
            raise
        finally:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            status_code = getattr(response, "status_code", 500)

            user = getattr(request, "user", None)
            is_authenticated = bool(getattr(user, "is_authenticated", False))
            user_id = getattr(user, "id", None) if is_authenticated else None
            user_role = getattr(user, "role", None) if is_authenticated else None
            user_tenant_id = getattr(user, "tenant_id", None) if is_authenticated else None

            request_headers = getattr(request, "headers", None)
            header_tenant_id = None
            if request_headers is not None:
                try:
                    header_tenant_id = request_headers.get("X-Tenant-ID")
                except Exception:
                    header_tenant_id = None

            slow_threshold_ms = getattr(settings, "API_SLOW_REQUEST_THRESHOLD_MS", 800)
            is_slow = elapsed_ms >= slow_threshold_ms
            is_error = bool(raised_exc) or status_code >= 500

            if is_error or is_slow:
                log_level = logging.WARNING
                event = "api_request_slow" if is_slow else "api_request_error"
            else:
                log_level = logging.INFO
                event = "api_request"

            api_logger.log(
                log_level,
                "%s %s -> %s (%dms)",
                request.method,
                request.path,
                status_code,
                elapsed_ms,
                extra={
                    "event": event,
                    "method": request.method,
                    "path": request.path,
                    "status_code": status_code,
                    "latency_ms": elapsed_ms,
                    "user_id": user_id,
                    "user_role": user_role,
                    "user_tenant_id": user_tenant_id,
                    "header_tenant_id": header_tenant_id,
                    "query_string": request.META.get("QUERY_STRING", ""),
                },
            )
