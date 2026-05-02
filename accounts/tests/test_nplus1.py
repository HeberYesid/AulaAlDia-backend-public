import pytest
from django.urls import reverse
from django.test.utils import CaptureQueriesContext
from django.db import connection

from accounts.models import Tenant
from django.contrib.auth import get_user_model

User = get_user_model()

@pytest.mark.django_db
class TestTenantUsersNPlusOne:
    def _seed_users(self, tenant, count, start_index=0):
        for i in range(start_index, start_index + count):
            email = f"user_{tenant.id}_{i}@example.com"
            User.objects.create_user(
                email=email,
                username=email,
                password="password",
                tenant=tenant,
                role=User.Roles.STUDENT,
                is_email_verified=True,
                first_name="User",
                last_name=f"{i}"
            )

    def test_tenant_users_list_query_count_is_constant(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Test Tenant", slug="nplus1-test", max_members=100)
        assign_user_to_tenant(admin_user, tenant)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        self._seed_users(tenant, 5)
        
        # Prime any cache/connections
        admin_client.get(reverse('tenant-users-list'))

        with CaptureQueriesContext(connection) as small_ctx:
            response_small = admin_client.get(reverse('tenant-users-list'))
        small_queries = len(small_ctx.captured_queries)

        self._seed_users(tenant, 20, start_index=5) # Total 25 users
        
        with CaptureQueriesContext(connection) as large_ctx:
            response_large = admin_client.get(reverse('tenant-users-list'))
        large_queries = len(large_ctx.captured_queries)

        assert response_small.status_code == 200
        assert response_large.status_code == 200
        assert len(response_large.data) > len(response_small.data)
        
        # O(1) queries expected - meaning large shouldn't be significantly more than small
        # even with 4x the data
        assert large_queries <= small_queries + 2
