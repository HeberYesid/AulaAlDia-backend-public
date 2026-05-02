import pytest
from django.urls import reverse
from accounts.models import Tenant
from courses.models import Subject, Enrollment
from courses.tests.test_api import _create_active_school_year

@pytest.mark.django_db
class TestTenantDataIsolation:
    """Explicit suite to test cross-tenant data leakage boundaries."""

    def test_cannot_read_subject_from_other_tenant(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Tenant A", slug="tenant-a")
        tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")
        
        # User is in Tenant A
        assign_user_to_tenant(student_user, tenant_a)
        # Teacher is in Tenant B
        assign_user_to_tenant(teacher_user, tenant_b)
        
        # Subject exists in Tenant B
        subject_b = Subject.objects.create(
            tenant=tenant_b,
            name="Math B",
            code="MATH-B",
            teacher=teacher_user,
        )

        # Student authenticates in Tenant A
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant_a.public_id))

        url = reverse("subject-detail", kwargs={"pk": subject_b.pk})
        response = authenticated_client.get(url)

        # Because of tenant isolation, subject B should appear as 404 Not Found to Tenant A
        assert response.status_code == 404

    def test_admin_cannot_enroll_student_in_other_tenant_subject(
        self,
        admin_client,
        admin_user,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_a = Tenant.objects.create(name="Tenant A", slug="tenant-a")
        tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")
        
        # Assign admin to both tenants to test that the HTTP header isolates scope
        assign_user_to_tenant(admin_user, tenant_a)
        assign_user_to_tenant(admin_user, tenant_b)
        assign_user_to_tenant(student_user, tenant_a)
        assign_user_to_tenant(teacher_user, tenant_b)
        
        _create_active_school_year(tenant_b, admin_user)
        
        subject_b = Subject.objects.create(
            tenant=tenant_b,
            name="Science B",
            code="SCI-B",
            teacher=teacher_user,
        )

        # Admin explicitly operates in Tenant A's context
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant_a.public_id))

        url = reverse("subject-enrollments", args=[subject_b.id])
        data = {"student_email": student_user.email}

        response = admin_client.post(url, data, format="json")

        # The URL contains subject_b.id which belongs to Tenant B.
        # It should return 404 because the queryset is scoped to Tenant A.
        assert response.status_code == 404
        assert Enrollment.objects.filter(student=student_user, subject=subject_b).exists() is False
