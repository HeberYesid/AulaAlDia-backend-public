import pytest
from messaging.models import Conversation, Message
from messaging.serializers import (
    UserSimpleSerializer,
    MessageSerializer,
    ConversationSerializer,
    CreateMessageSerializer
)

from accounts.models import Tenant

@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")

@pytest.mark.django_db
class TestMessagingSerializers:

    def test_user_simple_serializer(self, student_user):
        serializer = UserSimpleSerializer(student_user)
        data = serializer.data
        assert "id" in data
        assert data["email"] == student_user.email
        assert data["first_name"] == student_user.first_name
        assert data["last_name"] == student_user.last_name
        assert data["role"] == student_user.role

    def test_message_serializer(self, student_user, teacher_user, admin_tenant):
        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)
        
        message = Message.objects.create(
            conversation=conversation,
            sender=student_user,
            content="Hello test message"
        )
        
        serializer = MessageSerializer(message)
        data = serializer.data
        
        assert "id" in data
        assert data["conversation"] == conversation.id
        assert data["sender"]["email"] == student_user.email
        assert data["content"] == "Hello test message"
        assert data["is_read"] is False

    def test_conversation_serializer(self, rf, student_user, teacher_user, admin_tenant):
        request = rf.get("/")
        request.user = student_user
        
        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)
        
        # Test empty conversation
        serializer = ConversationSerializer(conversation, context={"request": request})
        data = serializer.data
        
        assert "id" in data
        assert len(data["participants"]) == 2
        assert data["last_message"] is None
        assert data["unread_count"] == 0
        
        # Add messages
        msg1 = Message.objects.create(conversation=conversation, sender=teacher_user, content="Msg 1")
        msg2 = Message.objects.create(conversation=conversation, sender=student_user, content="Msg 2")
        msg3 = Message.objects.create(conversation=conversation, sender=teacher_user, content="Msg 3", is_read=False)
        
        serializer_with_msgs = ConversationSerializer(conversation, context={"request": request})
        data_with_msgs = serializer_with_msgs.data
        
        assert data_with_msgs["last_message"]["id"] == msg3.id
        # Student user has 2 unread messages from teacher
        assert data_with_msgs["unread_count"] == 2

    def test_create_message_serializer(self):
        data = {"content": "New message"}
        serializer = CreateMessageSerializer(data=data)
        assert serializer.is_valid()
        assert serializer.validated_data["content"] == "New message"

