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
        
        assert Notification.objects.count() == 0
        
        msg = Message.objects.create(
            conversation=conversation,
            sender=student_user,
            content=message_content
        )
        
        # Should create a notification for teacher_user
        assert Notification.objects.count() == 1
        notification = Notification.objects.first()
        
        assert notification.recipient == teacher_user
        assert notification.type == Notification.Type.NEW_MESSAGE
        assert "Nuevo mensaje" in notification.title
        assert len(notification.message) <= 53  # 50 chars + "..."
        assert "..." in notification.message
        assert str(conversation.id) in notification.link_url

    def test_notify_new_message_not_on_update(self, student_user, teacher_user, admin_tenant):
        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)
        msg = Message.objects.create(
            conversation=conversation,
            sender=student_user,
            content="Initial"
        )
        
        assert Notification.objects.count() == 1
        
        # update the message, shouldn't trigger new notification
        msg.is_read = True
        msg.save()
        
        assert Notification.objects.count() == 1
