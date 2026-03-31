import pytest
from django.urls import reverse

from accounts.models import WaitlistEntry


@pytest.mark.django_db
class TestWaitlistAPI:
    def test_join_waitlist_success(self, api_client):
        response = api_client.post(
            reverse("waitlist"),
            {
                "name": "  Laura Martinez  ",
                "email": "  Laura.Martinez@Example.com  ",
            },
            format="json",
        )

        assert response.status_code == 201
        assert response.data["already_joined"] is False

        entry = WaitlistEntry.objects.get(email="laura.martinez@example.com")
        assert entry.name == "Laura Martinez"

    def test_join_waitlist_rejects_invalid_email(self, api_client):
        response = api_client.post(
            reverse("waitlist"),
            {
                "name": "Laura Martinez",
                "email": "correo-invalido",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "email" in response.data
        assert WaitlistEntry.objects.count() == 0

    def test_join_waitlist_requires_name(self, api_client):
        response = api_client.post(
            reverse("waitlist"),
            {
                "name": " ",
                "email": "laura@example.com",
            },
            format="json",
        )

        assert response.status_code == 400
        assert "name" in response.data
        assert WaitlistEntry.objects.count() == 0

    def test_join_waitlist_duplicate_email_is_idempotent(self, api_client):
        existing = WaitlistEntry.objects.create(
            name="Laura",
            email="laura@example.com",
        )

        response = api_client.post(
            reverse("waitlist"),
            {
                "name": "Laura Actualizada",
                "email": "LAURA@EXAMPLE.COM",
            },
            format="json",
        )

        assert response.status_code == 200
        assert response.data["already_joined"] is True
        assert response.data["id"] == existing.id
        assert WaitlistEntry.objects.count() == 1

        existing.refresh_from_db()
        assert existing.name == "Laura"
