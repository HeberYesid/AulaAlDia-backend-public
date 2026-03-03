from rest_framework import viewsets, permissions, status, filters, serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema, inline_serializer, OpenApiTypes
from accounts.tenant_context import resolve_active_tenant
from .models import Conversation, Message
from .serializers import ConversationSerializer, MessageSerializer, UserSimpleSerializer

User = get_user_model()


class IsNotTutor(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and getattr(request.user, "role", None) != "TUTOR"
        )


class ConversationViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsNotTutor]
    serializer_class = ConversationSerializer

    def get_queryset(self):
        active_tenant = resolve_active_tenant(self.request, self.request.user)
        if not active_tenant:
            return Conversation.objects.none()

        return Conversation.objects.filter(
            participants=self.request.user,
            tenant=active_tenant,
        )

    @extend_schema(
        summary="Mark conversation as read",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["post"])
    def read_all(self, request, pk=None):
        conversation = self.get_object()
        conversation.messages.exclude(sender=request.user).update(is_read=True)
        return Response({"message": "Conversación marcada como leída."})

    @extend_schema(
        summary="Start conversation",
        request=inline_serializer(
            name="StartConversationRequest",
            fields={"recipient_id": serializers.IntegerField()},
        ),
        responses={201: ConversationSerializer},
    )
    @action(detail=False, methods=["post"])
    def start(self, request):
        active_tenant = resolve_active_tenant(request, request.user)
        if not active_tenant:
            return Response(
                {"detail": "No tienes un tenant activo válido."},
                status=status.HTTP_404_NOT_FOUND,
            )

        recipient_id = request.data.get("recipient_id")
        if not recipient_id:
            return Response(
                {"detail": "Debes seleccionar un destinatario."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            recipient = User.objects.get(
                id=recipient_id,
                memberships__tenant=active_tenant,
                memberships__is_active=True,
            )
        except User.DoesNotExist:
            return Response(
                {"detail": "El usuario seleccionado no existe."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if recipient == request.user:
            return Response(
                {"detail": "No puedes enviarte mensajes a ti mismo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check if conversation already exists
        conversations = (
            Conversation.objects.filter(tenant=active_tenant)
            .filter(participants=request.user)
            .filter(participants=recipient)
            .distinct()
        )
        if conversations.exists():
            return Response(
                ConversationSerializer(
                    conversations.first(), context={"request": request}
                ).data
            )

        # Create new conversation
        conversation = Conversation.objects.create(tenant=active_tenant)
        conversation.participants.add(request.user, recipient)
        return Response(
            ConversationSerializer(conversation, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class MessageViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsNotTutor]
    serializer_class = MessageSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at"]

    def get_queryset(self):
        active_tenant = resolve_active_tenant(self.request, self.request.user)
        if not active_tenant:
            return Message.objects.none()

        queryset = Message.objects.filter(
            conversation__participants=self.request.user,
            conversation__tenant=active_tenant,
        )
        conversation_id = self.request.query_params.get("conversation")
        if conversation_id:
            queryset = queryset.filter(conversation_id=conversation_id)
        return queryset

    def create(self, request, *args, **kwargs):
        active_tenant = resolve_active_tenant(request, request.user)
        if not active_tenant:
            return Response(
                {"detail": "No tienes un tenant activo válido."},
                status=status.HTTP_404_NOT_FOUND,
            )

        conversation_id = request.data.get("conversation_id")
        content = request.data.get("content")

        if not conversation_id or not content:
            return Response(
                {"detail": "El mensaje no puede estar vacío."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            conversation = Conversation.objects.get(
                id=conversation_id,
                participants=request.user,
                tenant=active_tenant,
            )
        except Conversation.DoesNotExist:
            return Response(
                {"detail": "La conversación no existe o no tienes acceso a ella."},
                status=status.HTTP_404_NOT_FOUND,
            )

        message = Message.objects.create(
            conversation=conversation, sender=request.user, content=content
        )
        return Response(MessageSerializer(message).data, status=status.HTTP_201_CREATED)


class UserSearchViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsNotTutor]
    serializer_class = UserSimpleSerializer
    queryset = User.objects.none()
    filter_backends = [filters.SearchFilter]
    search_fields = ["email", "first_name", "last_name"]

    def get_queryset(self):
        active_tenant = resolve_active_tenant(self.request, self.request.user)
        if not active_tenant:
            return User.objects.none()

        return (
            User.objects.filter(
                memberships__tenant=active_tenant,
                memberships__is_active=True,
            )
            .exclude(id=self.request.user.id)
            .distinct()
        )
