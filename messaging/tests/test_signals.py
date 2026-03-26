import pytest
from messaging.models import Conversation, Message
from notifications.models import Notification
from accounts.models import Tenant

@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")

@pytest.mark.django_db
class TestMessagingSignals:
    
    def test_notify_new_message_signal(self, student_user, teacher_user, admin_tenant):
        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)
        
        message_content = "This is a very long message. " * 5
        
        scoped_notifications = Notification.objects.filter(
            recipient=teacher_user,
            type=Notification.Type.NEW_MESSAGE,
            link_url=f"/messages/{conversation.id}",
        )

        assert scoped_notifications.count() == 0
        
        msg = Message.objects.create(
            conversation=conversation,
            sender=student_user,
            content=message_content
        )
        
        # Should create a NEW_MESSAGE notification for teacher_user
        assert scoped_notifications.count() == 1
        notification = scoped_notifications.first()
        
        assert notification.recipient == teacher_user
        assert notification.type == Notification.Type.NEW_MESSAGE
        assert "Nuevo mensaje" in notification.title
        assert len(notification.message) <= 53  # 50 chars + "..."
        assert "..." in notification.message
        assert str(conversation.id) in notification.link_url

    def test_notify_new_message_not_on_update(self, student_user, teacher_user, admin_tenant):
        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)

        scoped_notifications = Notification.objects.filter(
            recipient=teacher_user,
            type=Notification.Type.NEW_MESSAGE,
            link_url=f"/messages/{conversation.id}",
        )

        msg = Message.objects.create(
            conversation=conversation,
            sender=student_user,
            content="Initial"
        )
        
        assert scoped_notifications.count() == 1
        
        # update the message, shouldn't trigger new notification
        msg.is_read = True
        msg.save()
        
        assert scoped_notifications.count() == 1
