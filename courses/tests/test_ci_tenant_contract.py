from datetime import date

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Tenant
from courses.models import SchoolYear, Subject


@pytest.mark.django_db
def test_institution_can_read_its_subject_but_cannot_read_or_edit_another(
    settings, create_user, assign_user_to_tenant
):
    if settings.SETTINGS_MODULE == "config.settings.ci":
        assert connection.vendor == "postgresql"
        connection.ensure_connection()
        assert connection.connection.info.dbname.startswith("test_aula_ci_")

    def create_institution(label):
        tenant = Tenant.objects.create(name=f"Colegio {label}", slug=f"contrato-{label.lower()}")
        admin = create_user(
            username=f"contrato-{label.lower()}@example.test",
            email=f"contrato-{label.lower()}@example.test",
            role="ADMIN",
        )
        assign_user_to_tenant(admin, tenant)
        year = timezone.localdate().year
        SchoolYear.objects.create(
            tenant=tenant,
            start_date=date(year, 1, 1),
            end_date=date(year, 12, 31),
            enrollment_open_date=date(year, 1, 1),
            enrollment_close_date=date(year, 12, 31),
            evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
            is_active=True,
            created_by=admin,
        )
        teacher = create_user(
            username=f"docente-{label.lower()}@example.test",
            email=f"docente-{label.lower()}@example.test",
            role="TEACHER",
        )
        assign_user_to_tenant(teacher, tenant)
        subject = Subject.objects.create(
            tenant=tenant, name=f"Materia {label}", code=f"CI-{label}", teacher=teacher
        )
        assert not admin.is_superuser and not admin.is_global_admin
        client = APIClient()
        login = client.post(
            reverse("login"), {"email": admin.email, "password": "testpass123"}, format="json"
        )
        assert login.status_code == 200, login.data.get("detail")
        tenant_id = str(tenant.public_id)
        assert login.data["active_tenant_id"] == tenant_id
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {login.data['access']}", HTTP_X_TENANT_ID=tenant_id
        )
        return client, subject

    client_a, subject_a = create_institution("A")
    client_b, subject_b = create_institution("B")
    detail_a = reverse("subject-detail", args=[subject_a.pk])
    detail_b = reverse("subject-detail", args=[subject_b.pk])
    for client, own, own_url in ((client_a, subject_a, detail_a), (client_b, subject_b, detail_b)):
        listing = client.get(reverse("subject-list"))
        assert listing.status_code == 200
        rows = listing.data if isinstance(listing.data, list) else listing.data["results"]
        assert [row["id"] for row in rows] == [own.pk]
        detail = client.get(own_url)
        assert detail.status_code == 200
        assert detail.data["name"] == own.name

    assert client_a.get(detail_b).status_code == 404
    assert (
        client_a.patch(detail_b, {"name": "Cambio no permitido"}, format="json").status_code == 404
    )
    subject_b.refresh_from_db()
    assert subject_b.name == "Materia B"
