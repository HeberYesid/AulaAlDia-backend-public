import pytest
from notifications.models import Notification
from notifications.serializers import NotificationSerializer

@pytest.mark.django_db
class TestNotificationSerializer:
    def test_serializer_fields(self, student_user):
        notification = Notification.objects.create(
            recipient=student_user,
            type="INFO",
            title="Test Notification",
            message="This is a test",
            link_url="/test",
            is_read=False,
        )

        serializer = NotificationSerializer(notification)
        data = serializer.data

        assert "id" in data
        assert data["recipient"] == student_user.id
        assert data["recipient_email"] == student_user.email
        assert data["type"] == "INFO"
        assert data["title"] == "Test Notification"
        assert data["message"] == "This is a test"
        assert data["link_url"] == "/test"
        assert data["is_read"] is False
        assert "created_at" in data

    def test_read_only_fields(self, student_user):
        notification = Notification.objects.create(
            recipient=student_user,
            type="WARNING",
            title="Warning",
            message="Update test",
            link_url="",
            is_read=False
        )

        # Verify read_only_fields are present in output
        serializer = NotificationSerializer(notification)
        data = serializer.data
        assert "recipient" in data
        assert "recipient_email" in data
        assert "created_at" in data
