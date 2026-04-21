import pytest
from django.contrib.auth import get_user_model
from messaging.models import Conversation, Message
from accounts.models import Tenant

User = get_user_model()


@pytest.mark.django_db
class TestConversationModel:
    def test_create_conversation(self, student_user, teacher_user, assign_user_to_tenant):
        """Test creating a conversation between two users"""
        tenant = Tenant.objects.create(name="Colegio Chat", slug="colegio-chat")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        assert conversation.participants.count() == 2
        assert student_user in conversation.participants.all()
        assert teacher_user in conversation.participants.all()

    def test_conversation_str(self):
        """Test string representation of conversation"""
        tenant = Tenant.objects.create(name="Colegio Chat Str", slug="colegio-chat-str")
        conversation = Conversation.objects.create(tenant=tenant)
        assert f"Conversation {conversation.id}" == str(conversation)


@pytest.mark.django_db
class TestMessageModel:
    def test_create_message(self, student_user, teacher_user, assign_user_to_tenant):
        """Test creating a message"""
        tenant = Tenant.objects.create(name="Colegio Msg", slug="colegio-msg")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        message = Message.objects.create(
            conversation=conversation, sender=student_user, content="Hello teacher"
        )

        assert message.conversation == conversation
        assert message.sender == student_user
        assert message.content == "Hello teacher"
        assert message.is_read is False

    def test_message_str(self, student_user, teacher_user, assign_user_to_tenant):
        """Test string representation of message"""
        tenant = Tenant.objects.create(name="Colegio Msg Str", slug="colegio-msg-str")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        message = Message.objects.create(
            conversation=conversation, sender=student_user, content="Hello"
        )

        assert str(student_user) in str(message)
        assert str(message.created_at) in str(message)

    def test_message_has_timeline_index(self):
        """Message model should have a composite index for conversation timeline queries."""
        index_fields = {tuple(index.fields) for index in Message._meta.indexes}
        assert ("conversation", "created_at") in index_fields
