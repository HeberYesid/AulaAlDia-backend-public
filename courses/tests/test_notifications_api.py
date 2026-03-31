import pytest
from rest_framework.test import APIClient

from accounts.models import Tenant
from courses.models import Subject
from notifications.models import Notification


@pytest.mark.django_db
class TestCoursesNotificationsAPI:
    @staticmethod
    def _clear_user_notifications(*users):
        Notification.objects.filter(recipient__in=users).delete()

    def test_list_uses_notifications_model_and_maps_fields(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Notifications", slug="colegio-notifications"
        )
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        self._clear_user_notifications(student_user, teacher_user)

        Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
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
        assert item["notification_type"] == Notification.Type.GENERAL
        assert item["link"] == "/my-bulletins"
        assert item["is_read"] is False
        assert "time_ago" in item

    def test_unread_count_and_mark_all_read_filter_by_recipient(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Notification Read", slug="colegio-notification-read"
        )
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        self._clear_user_notifications(student_user, teacher_user)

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

    def test_list_exposes_pagination_headers_and_optional_meta(
        self,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Notification Pagination", slug="colegio-notification-pagination"
        )
        assign_user_to_tenant(student_user, tenant)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        self._clear_user_notifications(student_user)

        for index in range(3):
            Notification.objects.create(
                recipient=student_user,
                type=Notification.Type.GENERAL,
                title=f"N{index + 1}",
                message="Baseline pagination",
                is_read=False,
            )

        response = authenticated_client.get("/api/v1/courses/notifications/?limit=2")

        assert response.status_code == 200
        assert len(response.data) == 2
        assert response["X-Total-Count"] == "3"
        assert response["X-Limit"] == "2"
        assert response["X-Offset"] == "0"
        assert response["X-Next-Offset"] == "2"

        response_with_meta = authenticated_client.get(
            "/api/v1/courses/notifications/?limit=2&include_pagination_meta=1"
        )

        assert response_with_meta.status_code == 200
        assert response_with_meta.data["count"] == 3
        assert response_with_meta.data["limit"] == 2
        assert response_with_meta.data["offset"] == 0
        assert len(response_with_meta.data["results"]) == 2

        capped_response = authenticated_client.get(
            "/api/v1/courses/notifications/?limit=500&include_pagination_meta=1"
        )
        assert capped_response.status_code == 200
        assert capped_response.data["limit"] == 100

    def test_student_sees_observation_notification_created_by_teacher(
        self,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Observation", slug="colegio-observation"
        )
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        self._clear_user_notifications(student_user, teacher_user)

        teacher_client = APIClient()
        teacher_client.force_authenticate(user=teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))
        student_client = APIClient()
        student_client.force_authenticate(user=student_user)
        student_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            code="MAT101",
            teacher=teacher_user,
        )

        response = teacher_client.post(
            "/api/v1/courses/observations/",
            {
                "student_email": student_user.email,
                "subject": subject.id,
                "category": "MISBEHAVIOR",
                "title": "Interrumpe la clase",
                "description": "Se registró una observación de comportamiento.",
            },
        )

        assert response.status_code == 201

        notifications_response = student_client.get("/api/v1/courses/notifications/")

        assert notifications_response.status_code == 200
        assert len(notifications_response.data) == 1
        item = notifications_response.data[0]
        assert (
            item["notification_type"]
            == Notification.Type.OBSERVATION_CREATED
        )
        assert item["title"] == "📋 Nueva observación: Mal comportamiento"
        assert "Interrumpe la clase" in item["message"]
        assert item["link"] == "/observer"

    def test_list_notifications_without_active_tenant_returns_empty(
        self, authenticated_client, student_user
    ):
        Notification.objects.create(
            recipient=student_user,
            type=Notification.Type.GENERAL,
            title="Sin tenant",
            message="No debe listarse sin tenant activo.",
            is_read=False,
        )

        response = authenticated_client.get("/api/v1/courses/notifications/")

        assert response.status_code == 200
        assert response.data == []
