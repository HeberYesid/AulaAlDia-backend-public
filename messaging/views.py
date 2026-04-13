from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, permissions, status, filters, serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema, inline_serializer, OpenApiTypes
from accounts.tenant_context import resolve_active_tenant
from courses.models import Enrollment
from .models import Conversation, Message
from .serializers import ConversationSerializer, MessageSerializer, UserSimpleSerializer

User = get_user_model()


def _student_ids_for_teacher(user, tenant):
    return (
        Enrollment.objects.filter(tenant=tenant)
        .filter(Q(subject__teacher=user) | Q(course_subject__teacher=user))
        .values_list("student_id", flat=True)
    )


def _teacher_ids_for_student(student, tenant):
    return (
        Enrollment.objects.filter(
            tenant=tenant,
            student=student,
        )
        .filter(Q(subject__teacher__isnull=False) | Q(course_subject__teacher__isnull=False))
        .values_list(
            "subject__teacher_id",
            "course_subject__teacher_id",
        )
    )


def _normalize_active_tenant_on_user(user, tenant):
    if getattr(user, "active_tenant_id", None) == tenant.id:
        return
    user.active_tenant = tenant
    user.save(update_fields=["active_tenant"])


def _allowed_recipient_queryset(user, tenant):
    _normalize_active_tenant_on_user(user, tenant)
    base_queryset = User.objects.filter(tenant=tenant, is_active=True).exclude(id=user.id)
    role = getattr(user, "role", None)

    if role == User.Roles.ADMIN:
        return base_queryset.distinct()

    if role == User.Roles.TUTOR:
        teacher_ids_from_subject = Enrollment.objects.filter(
            tenant=tenant,
            student__tutor=user,
            subject__teacher__isnull=False,
        ).values_list("subject__teacher_id", flat=True)
        teacher_ids_from_course_subject = Enrollment.objects.filter(
            tenant=tenant,
            student__tutor=user,
            course_subject__teacher__isnull=False,
        ).values_list("course_subject__teacher_id", flat=True)

        return base_queryset.filter(
            Q(role=User.Roles.ADMIN)
            | Q(id__in=teacher_ids_from_subject)
            | Q(id__in=teacher_ids_from_course_subject)
        ).distinct()

    if role == User.Roles.TEACHER:
        student_ids = _student_ids_for_teacher(user, tenant)
        tutor_ids = User.objects.filter(
            tenant=tenant,
            role=User.Roles.STUDENT,
            id__in=student_ids,
            tutor__isnull=False,
        ).values_list("tutor_id", flat=True)

        return base_queryset.filter(
            Q(role=User.Roles.ADMIN) | Q(id__in=student_ids) | Q(id__in=tutor_ids)
        ).distinct()

    if role == User.Roles.STUDENT:
        teacher_pairs = _teacher_ids_for_student(user, tenant)
        teacher_ids = set()
        for subject_teacher_id, course_subject_teacher_id in teacher_pairs:
            if subject_teacher_id:
                teacher_ids.add(subject_teacher_id)
            if course_subject_teacher_id:
                teacher_ids.add(course_subject_teacher_id)

        allowed_ids = set(teacher_ids)
        if getattr(user, "tutor_id", None):
            allowed_ids.add(user.tutor_id)

        return base_queryset.filter(Q(role=User.Roles.ADMIN) | Q(id__in=allowed_ids)).distinct()

    return base_queryset.none()


class ConversationViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ConversationSerializer

    def get_queryset(self):
        active_tenant = resolve_active_tenant(self.request, self.request.user)
        if not active_tenant:
            return Conversation.objects.none()

        return (
            Conversation.objects.filter(
                participants=self.request.user,
                tenant=active_tenant,
            )
            .prefetch_related(
                "participants",
                Prefetch(
                    "messages",
                    queryset=Message.objects.select_related("sender").order_by("-created_at"),
                    to_attr="prefetched_messages_desc",
                ),
            )
            .annotate(
                unread_count=Count(
                    "messages",
                    filter=Q(messages__is_read=False) & ~Q(messages__sender=self.request.user),
                    distinct=True,
                )
            )
            .order_by("-updated_at")
        )

    @extend_schema(
        summary="Mark conversation as read",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["post"])
    def read_all(self, request, pk=None):
        conversation = self.get_object()
        if conversation.status == Conversation.ModerationStatus.LOCKED:
            return Response(
                {
                    "detail": (
                        "La conversación está bloqueada por moderación y no permite nuevos mensajes."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )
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
                {"detail": "No tienes una institución activa válida."},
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
                tenant=active_tenant,
                is_active=True,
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

        if (
            not _allowed_recipient_queryset(request.user, active_tenant)
            .filter(id=recipient.id)
            .exists()
        ):
            return Response(
                {"detail": ("No tienes permiso para iniciar conversaciones con este usuario.")},
                status=status.HTTP_403_FORBIDDEN,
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
                ConversationSerializer(conversations.first(), context={"request": request}).data
            )

        # Create new conversation
        conversation = Conversation.objects.create(tenant=active_tenant)
        conversation.participants.add(request.user, recipient)
        return Response(
            ConversationSerializer(conversation, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    def _resolve_moderation_conversation(self, request, pk):
        active_tenant = resolve_active_tenant(request, request.user)
        if not active_tenant:
            return None, Response(
                {"detail": "No tienes una institución activa válida."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if getattr(request.user, "role", None) != User.Roles.ADMIN:
            return None, Response(
                {"detail": "Solo los administradores pueden moderar conversaciones."},
                status=status.HTTP_403_FORBIDDEN,
            )

        conversation = get_object_or_404(Conversation, id=pk, tenant=active_tenant)
        return conversation, None

    @action(detail=True, methods=["post"])
    def lock(self, request, pk=None):
        conversation, error_response = self._resolve_moderation_conversation(request, pk)
        if error_response is not None:
            return error_response

        reason = (request.data.get("reason") or "").strip()
        if not reason:
            return Response(
                {"detail": "Debes indicar un motivo para bloquear la conversación."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        conversation.status = Conversation.ModerationStatus.LOCKED
        conversation.moderation_reason = reason
        conversation.moderated_by = request.user
        conversation.moderated_at = timezone.now()
        conversation.save(
            update_fields=[
                "status",
                "moderation_reason",
                "moderated_by",
                "moderated_at",
                "updated_at",
            ]
        )

        return Response(ConversationSerializer(conversation, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def unlock(self, request, pk=None):
        conversation, error_response = self._resolve_moderation_conversation(request, pk)
        if error_response is not None:
            return error_response

        conversation.status = Conversation.ModerationStatus.ACTIVE
        conversation.moderation_reason = ""
        conversation.moderated_by = request.user
        conversation.moderated_at = timezone.now()
        conversation.save(
            update_fields=[
                "status",
                "moderation_reason",
                "moderated_by",
                "moderated_at",
                "updated_at",
            ]
        )

        return Response(ConversationSerializer(conversation, context={"request": request}).data)


class MessageViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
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
        ).select_related("sender")
        conversation_id = self.request.query_params.get("conversation")
        if conversation_id:
            queryset = queryset.filter(conversation_id=conversation_id)
        return queryset

    def create(self, request, *args, **kwargs):
        active_tenant = resolve_active_tenant(request, request.user)
        if not active_tenant:
            return Response(
                {"detail": "No tienes una institución activa válida."},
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

        if conversation.status == Conversation.ModerationStatus.LOCKED:
            return Response(
                {
                    "detail": (
                        "La conversación está bloqueada por moderación y no permite nuevos mensajes."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        message = Message.objects.create(
            conversation=conversation, sender=request.user, content=content
        )
        return Response(MessageSerializer(message).data, status=status.HTTP_201_CREATED)


class UserSearchViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = UserSimpleSerializer
    queryset = User.objects.none()
    filter_backends = [filters.SearchFilter]
    search_fields = ["email", "username", "first_name", "last_name"]

    def get_queryset(self):
        active_tenant = resolve_active_tenant(self.request, self.request.user)
        if not active_tenant:
            return User.objects.none()

        return _allowed_recipient_queryset(self.request.user, active_tenant)
