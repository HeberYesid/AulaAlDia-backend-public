import pytest

from notifications.models import Notification


@pytest.mark.django_db
class TestCoursesNotificationsAPI:
    def test_list_uses_notifications_app_model_and_maps_fields(
        self, authenticated_client, student_user, teacher_user
    ):
        Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.REPORT_READY,
            title="Boletín listo",
            message="Tu boletín está disponible.",
            link_url="/my-bulletins",
            is_read=False,
        )
        Notification.objects.create(
            recipient=teacher_user,
            type=Notification.Type.GENERAL,
            title="Solo profesor",
            message="No debe aparecer para el estudiante.",
            is_read=False,
        )

        response = authenticated_client.get("/api/v1/courses/notifications/")

        assert response.status_code == 200
        assert len(response.data) == 1

        item = response.data[0]
        assert item["title"] == "Boletín listo"
        assert item["notification_type"] == Notification.Type.REPORT_READY
        assert item["link"] == "/my-bulletins"
        assert item["is_read"] is False
        assert "time_ago" in item

    def test_unread_count_and_mark_all_read_filter_by_recipient(
        self, authenticated_client, student_user, teacher_user
    ):
        Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="N1",
            message="No leída",
            is_read=False,
        )
        Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="N2",
            message="Leída",
            is_read=True,
        )
        Notification.objects.create(
            recipient=teacher_user,
            type=Notification.Type.GENERAL,
            title="N3",
            message="No leída profesor",
            is_read=False,
        )

        count_response = authenticated_client.get(
            "/api/v1/courses/notifications/unread-count/"
        )

        assert count_response.status_code == 200
        assert count_response.data["unread_count"] == 1

        mark_all_response = authenticated_client.post(
            "/api/v1/courses/notifications/mark-all-read/"
        )

        assert mark_all_response.status_code == 200
        assert (
            Notification.objects.filter(recipient=student_user, is_read=False).count()
            == 0
        )
        assert (
            Notification.objects.filter(recipient=teacher_user, is_read=False).count()
            == 1
        )
