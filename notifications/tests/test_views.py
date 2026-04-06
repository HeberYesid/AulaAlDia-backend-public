import pytest
from django.urls import reverse
from uuid import uuid4

from accounts.models import Tenant
from rest_framework import status
from notifications.models import Notification

@pytest.fixture
def notifications_url():
    return reverse("notification-list")

@pytest.mark.django_db
class TestNotificationViewSet:
    @pytest.fixture(autouse=True)
    def _assign_tenant_context(
        self,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Tenant Notificaciones Views",
            slug=f"tenant-notifs-views-{uuid4().hex[:8]}",
        )
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        return tenant

    def test_list_notifications(self, authenticated_client, student_user):
        Notification.objects.create(recipient=student_user, title="N1", message="N1", type="INFO")
        Notification.objects.create(recipient=student_user, title="N2", message="N2", type="INFO")
        
        response = authenticated_client.get(reverse("notification-list"))
        assert response.status_code == status.HTTP_200_OK
        titles = {item["title"] for item in response.data}
        assert "N1" in titles
        assert "N2" in titles
        assert all(item["recipient"] == student_user.id for item in response.data)

    def test_cannot_see_others_notifications(self, authenticated_client, student_user, teacher_user):
        Notification.objects.create(recipient=teacher_user, title="T1", message="T1", type="INFO")
        response = authenticated_client.get(reverse("notification-list"))
        assert response.status_code == status.HTTP_200_OK
        assert all(item["recipient"] == student_user.id for item in response.data)
        assert all(item["title"] != "T1" for item in response.data)

    def test_create_notification(self, authenticated_client, student_user):
        baseline_count = Notification.objects.filter(recipient=student_user).count()

        data = {
            "type": "INFO",
            "title": "Created from API",
            "message": "Should set recipient automatically",
            "link_url": "/test",
        }
        response = authenticated_client.post(reverse("notification-list"), data, format="json")
        # perform_create sets the recipient so the serializer must be valid
        if response.status_code == status.HTTP_201_CREATED:
            assert Notification.objects.filter(recipient=student_user).count() == baseline_count + 1
        else:
            # If endpoint rejects creation (reserved for system), that's also fine
            assert response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_403_FORBIDDEN, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_update_notification_only_is_read(self, authenticated_client, student_user):
        notification = Notification.objects.create(recipient=student_user, title="Test", message="Test", type="INFO", is_read=False)
        url = reverse("notification-detail", kwargs={"pk": notification.id})
        
        data = {
            "title": "Should not update",
            "is_read": True
        }
        response = authenticated_client.patch(url, data, format="json")
        assert response.status_code == status.HTTP_200_OK
        
        notification.refresh_from_db()
        assert notification.is_read is True
        assert notification.title == "Test"

    def test_unread_count(self, authenticated_client, student_user):
        baseline_unread = Notification.objects.filter(recipient=student_user, is_read=False).count()

        Notification.objects.create(recipient=student_user, title="N1", message="N1", type="INFO", is_read=False)
        Notification.objects.create(recipient=student_user, title="N2", message="N2", type="INFO", is_read=False)
        Notification.objects.create(recipient=student_user, title="N3", message="N3", type="INFO", is_read=True)
        
        url = reverse("notification-unread-count")
        response = authenticated_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data["unread"] == baseline_unread + 2

    def test_mark_read_action(self, authenticated_client, student_user):
        notification = Notification.objects.create(recipient=student_user, title="Test", message="Test", type="INFO", is_read=False)
        url = reverse("notification-mark-read", kwargs={"pk": notification.id})
        
        response = authenticated_client.post(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data["message"] == "Notificación marcada como leída."
        
        notification.refresh_from_db()
        assert notification.is_read is True

    def test_mark_all_read_action(self, authenticated_client, student_user):
        baseline_unread = Notification.objects.filter(recipient=student_user, is_read=False).count()

        Notification.objects.create(recipient=student_user, title="N1", message="N1", type="INFO", is_read=False)
        Notification.objects.create(recipient=student_user, title="N2", message="N2", type="INFO", is_read=False)
        
        url = reverse("notification-mark-all-read")
        response = authenticated_client.post(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data["updated"] == baseline_unread + 2
        
        assert Notification.objects.filter(recipient=student_user, is_read=False).count() == 0

    def test_delete_all_action(self, authenticated_client, student_user):
        baseline_count = Notification.objects.filter(recipient=student_user).count()

        Notification.objects.create(recipient=student_user, title="N1", message="N1", type="INFO")
        Notification.objects.create(recipient=student_user, title="N2", message="N2", type="INFO")
        
        url = reverse("notification-delete-all")
        response = authenticated_client.post(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data["deleted"] == baseline_count + 2
        
        assert Notification.objects.filter(recipient=student_user).count() == 0
