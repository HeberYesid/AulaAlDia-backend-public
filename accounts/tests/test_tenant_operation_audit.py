import pytest
from django.urls import reverse
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import Tenant, TenantOperationAudit
from courses.models_curriculum import GradeLevel, CourseSection, Course


@pytest.mark.django_db
def test_subject_creation_generates_operation_audit(
    api_client, admin_user, teacher_user, assign_user_to_tenant
):
    tenant = Tenant.objects.create(name="Colegio Auditoria", slug="colegio-auditoria")
    assign_user_to_tenant(admin_user, tenant)
    assign_user_to_tenant(teacher_user, tenant)

    grade_level = GradeLevel.objects.create(tenant=tenant, name="9", order=9)
    section = CourseSection.objects.create(tenant=tenant, name="A")
    course = Course.objects.create(
        tenant=tenant,
        grade_level=grade_level,
        section=section,
        display_name="9A",
    )

    access_token = str(RefreshToken.for_user(admin_user).access_token)
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

    response = api_client.post(
        reverse("subject-list"),
        {
            "name": "Matemáticas",
            "teacher_id": teacher_user.id,
            "course_id": course.id,
        },
        format="json",
        HTTP_X_TENANT_ID=str(tenant.public_id),
    )

    assert response.status_code == 201

    audit = TenantOperationAudit.objects.filter(tenant=tenant).latest("id")
    assert audit.actor == admin_user
    assert audit.actor_email == admin_user.email
    assert audit.action == "SUBJECT_CREATED"
    assert audit.category == TenantOperationAudit.Category.ACADEMIC
    assert audit.method == "POST"
    assert audit.path.endswith("/courses/subjects/")


@pytest.mark.django_db
def test_tenant_operation_audits_filters_by_category(
    api_client, admin_user, assign_user_to_tenant
):
    tenant = Tenant.objects.create(name="Colegio Filtros", slug="colegio-filtros")
    assign_user_to_tenant(admin_user, tenant)
    api_client.force_authenticate(user=admin_user)

    TenantOperationAudit.objects.create(
        actor=admin_user,
        actor_email=admin_user.email,
        tenant=tenant,
        category=TenantOperationAudit.Category.ACADEMIC,
        action="SUBJECT_CREATED",
        summary="Creó una materia",
        method="POST",
        path="/api/v1/courses/subjects/",
        status_code=201,
    )
    TenantOperationAudit.objects.create(
        actor=admin_user,
        actor_email=admin_user.email,
        tenant=tenant,
        category=TenantOperationAudit.Category.CONFIGURATION,
        action="TENANT_BRANDING_UPDATED",
        summary="Actualizó el branding",
        method="PATCH",
        path="/api/v1/auth/tenants/branding/",
        status_code=200,
    )

    response = api_client.get(
        reverse("tenant-operation-audits"),
        {"category": "CONFIGURATION", "limit": 10},
        HTTP_X_TENANT_ID=str(tenant.public_id),
    )

    assert response.status_code == 200
    assert response.data["count"] == 1
    assert response.data["results"][0]["action"] == "TENANT_BRANDING_UPDATED"


@pytest.mark.django_db
def test_tenant_operation_audits_requires_admin(
    api_client, teacher_user, assign_user_to_tenant
):
    tenant = Tenant.objects.create(name="Colegio Roles", slug="colegio-roles")
    assign_user_to_tenant(teacher_user, tenant)
    api_client.force_authenticate(user=teacher_user)

    response = api_client.get(
        reverse("tenant-operation-audits"),
        HTTP_X_TENANT_ID=str(tenant.public_id),
    )

    assert response.status_code == 403
