from django.contrib import admin
from .models import Conversation, Message


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("id", "get_participants", "created_at", "updated_at")
    search_fields = ("participants__email",)
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50

    def get_participants(self, obj):
        return ", ".join(u.email for u in obj.participants.all())

    get_participants.short_description = "Participantes"


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("id", "conversation", "sender", "is_read", "created_at")
    search_fields = ("sender__email", "content")
    list_filter = ("is_read", "created_at")
    readonly_fields = ("created_at",)
    list_per_page = 50
