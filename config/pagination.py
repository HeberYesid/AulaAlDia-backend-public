"""Global API pagination helpers."""

from django.conf import settings
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.response import Response


def _is_truthy(value):
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


class CompatLimitOffsetPagination(LimitOffsetPagination):
    """
    Enforces global limit/offset pagination while keeping legacy-compatible list payloads.

    By default, list endpoints still return arrays, but pagination metadata is exposed
    via response headers. Clients can opt into explicit metadata in the body using
    `include_pagination_meta=1`.
    """

    default_limit = None  # Resolve from REST_FRAMEWORK["PAGE_SIZE"]

    def get_limit(self, request):
        limit = super().get_limit(request)

        if limit is None:
            limit = self.default_limit

        if limit is None:
            rest_framework_settings = getattr(settings, "REST_FRAMEWORK", {})
            limit = rest_framework_settings.get("PAGE_SIZE")

        if limit is None:
            return None

        max_limit = getattr(settings, "API_MAX_PAGE_SIZE", None)
        if max_limit is not None:
            limit = min(limit, max_limit)

        return max(int(limit), 1)

    def get_next_offset(self):
        if self.offset + self.limit >= self.count:
            return None
        return self.offset + self.limit

    def get_previous_offset(self):
        if self.offset <= 0:
            return None
        return max(self.offset - self.limit, 0)

    def get_paginated_response(self, data):
        next_offset = self.get_next_offset()
        previous_offset = self.get_previous_offset()

        headers = {
            "X-Total-Count": str(self.count),
            "X-Limit": str(self.limit),
            "X-Offset": str(self.offset),
        }

        if next_offset is not None:
            headers["X-Next-Offset"] = str(next_offset)

        if previous_offset is not None:
            headers["X-Previous-Offset"] = str(previous_offset)

        include_meta = _is_truthy(
            self.request.query_params.get("include_pagination_meta")
        )

        if include_meta:
            return Response(
                {
                    "count": self.count,
                    "limit": self.limit,
                    "offset": self.offset,
                    "next": self.get_next_link(),
                    "previous": self.get_previous_link(),
                    "next_offset": next_offset,
                    "previous_offset": previous_offset,
                    "results": data,
                },
                headers=headers,
            )

        return Response(data, headers=headers)
