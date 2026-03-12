from .audit import record_tenant_operation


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
