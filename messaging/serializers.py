from rest_framework import serializers
from django.contrib.auth import get_user_model
from .models import Conversation, Message

User = get_user_model()


class UserSimpleSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role"]


class MessageSerializer(serializers.ModelSerializer):
    sender = UserSimpleSerializer(read_only=True)

    class Meta:
        model = Message
        fields = ["id", "conversation", "sender", "content", "is_read", "created_at"]
        read_only_fields = ["conversation", "sender", "is_read", "created_at"]


class ConversationSerializer(serializers.ModelSerializer):
    participants = UserSimpleSerializer(many=True, read_only=True)
    last_message = serializers.SerializerMethodField()
    unread_count = serializers.SerializerMethodField()
    is_locked = serializers.SerializerMethodField()
    moderation_reason = serializers.CharField(read_only=True)

    class Meta:
        model = Conversation
        fields = [
            "id",
            "participants",
            "last_message",
            "unread_count",
            "is_locked",
            "moderation_reason",
            "updated_at",
        ]

    def get_last_message(self, obj):
        prefetched_messages = getattr(obj, "prefetched_messages_desc", None)
        if prefetched_messages is not None:
            if not prefetched_messages:
                return None

            return MessageSerializer(prefetched_messages[0]).data

        last_msg = obj.messages.select_related("sender").order_by("-created_at").first()
        if last_msg:
            return MessageSerializer(last_msg).data

        return None

    def get_unread_count(self, obj):
        annotated_unread_count = getattr(obj, "unread_count", None)
        if annotated_unread_count is not None:
            return int(annotated_unread_count)

        user = self.context["request"].user
        return obj.messages.exclude(sender=user).filter(is_read=False).count()

    def get_is_locked(self, obj):
        return obj.status == Conversation.ModerationStatus.LOCKED


class CreateMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Message
        fields = ["content"]
