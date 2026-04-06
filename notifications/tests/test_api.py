import pytest
from django.urls import reverse
from uuid import uuid4

from accounts.models import Tenant
from notifications.models import Notification


@pytest.mark.django_db
class TestNotificationAPI:
    """Tests for Notification API endpoints"""

    @pytest.fixture(autouse=True)
    def _assign_tenant_context(
        self,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Tenant Notificaciones API",
            slug=f"tenant-notifs-api-{uuid4().hex[:8]}",
        )
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        return tenant
    
    def test_list_my_notifications(self, authenticated_client, student_user):
        """Test listing user's notifications"""
        Notification.objects.create(
            recipient=student_user,
            title='Notification 1',
            message='Message 1',
            type=Notification.Type.GENERAL
        )
        Notification.objects.create(
            recipient=student_user,
            title='Notification 2',
            message='Message 2',
            type=Notification.Type.ENROLLMENT_CREATED
        )
        
        url = reverse('notification-list')
        response = authenticated_client.get(url)
        
        assert response.status_code == 200
        titles = {item['title'] for item in response.data}
        assert 'Notification 1' in titles
        assert 'Notification 2' in titles
        assert all(item['recipient'] == student_user.id for item in response.data)
    
    def test_unread_count(self, authenticated_client, student_user):
        """Test getting unread notifications count"""
        baseline_unread = Notification.objects.filter(
            recipient=student_user,
            is_read=False,
        ).count()

        Notification.objects.create(
            recipient=student_user,
            title='Unread 1',
            message='Message',
            is_read=False
        )
        Notification.objects.create(
            recipient=student_user,
            title='Unread 2',
            message='Message',
            is_read=False
        )
        Notification.objects.create(
            recipient=student_user,
            title='Read',
            message='Message',
            is_read=True
        )
        
        url = reverse('notification-unread-count')
        response = authenticated_client.get(url)
        
        assert response.status_code == 200
        assert response.data['unread'] == baseline_unread + 2
    
    def test_mark_notification_as_read(self, authenticated_client, student_user):
        """Test marking notification as read"""
        notification = Notification.objects.create(
            recipient=student_user,
            title='Test',
            message='Message',
            is_read=False
        )
        
        url = reverse('notification-mark-read', kwargs={'pk': notification.pk})
        response = authenticated_client.post(url)
        
        assert response.status_code == 200
        notification.refresh_from_db()
        assert notification.is_read
    
    def test_mark_all_as_read(self, authenticated_client, student_user):
        """Test marking all notifications as read"""
        Notification.objects.create(
            recipient=student_user,
            title='Notification 1',
            message='Message',
            is_read=False
        )
        Notification.objects.create(
            recipient=student_user,
            title='Notification 2',
            message='Message',
            is_read=False
        )
        
        url = reverse('notification-mark-all-read')
        response = authenticated_client.post(url)
        
        assert response.status_code == 200
        unread = Notification.objects.filter(recipient=student_user, is_read=False).count()
        assert unread == 0
    
    def test_cannot_see_other_users_notifications(self, authenticated_client, student_user, teacher_user):
        """Test that users can only see their own notifications"""
        Notification.objects.create(
            recipient=teacher_user,
            title='Teacher Notification',
            message='Message'
        )
        
        url = reverse('notification-list')
        response = authenticated_client.get(url)
        
        assert response.status_code == 200
        assert all(item['recipient'] == student_user.id for item in response.data)
        assert all(item['title'] != 'Teacher Notification' for item in response.data)

    def test_list_returns_empty_for_invalid_tenant_header(
        self,
        authenticated_client,
        student_user,
    ):
        """Invalid tenant context must not expose notifications."""
        Notification.objects.create(
            recipient=student_user,
            title='Scoped Notification',
            message='Message',
            is_read=False,
        )

        other_tenant = Tenant.objects.create(
            name='Tenant Invalido Notifs',
            slug=f'tenant-invalid-notifs-{uuid4().hex[:8]}',
        )
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(other_tenant.public_id))

        url = reverse('notification-list')
        response = authenticated_client.get(url)

        assert response.status_code == 200
        assert response.data == []
