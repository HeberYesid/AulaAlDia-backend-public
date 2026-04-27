"""Profile and user-info views."""
import logging

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions, serializers

from django.contrib.auth import get_user_model
from django.conf import settings
from django.utils import timezone
from django.utils.decorators import method_decorator

from drf_spectacular.utils import (
    extend_schema,
    OpenApiParameter,
    OpenApiTypes,
    inline_serializer,
)

from accounts.serializers import (
    UserSerializer,
    ContactMessageSerializer,
    WaitlistEntrySerializer,
)
from accounts.utils import get_client_ip, verify_turnstile_token
from accounts.tenant_context import resolve_active_tenant
from accounts.audit import TenantOperationAuditMixin
from accounts.models import ContactMessage, WaitlistEntry
from accounts.ratelimit import apply_ratelimit

User = get_user_model()
logger = logging.getLogger(__name__)


class MeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Get current user",
        responses={200: UserSerializer},
    )
    def get(self, request):
        data = UserSerializer(request.user).data
        active_tenant = resolve_active_tenant(request, request.user)
        data["active_tenant_id"] = (
            str(active_tenant.public_id) if active_tenant else None
        )
        return Response(data)


class ProfileView(TenantOperationAuditMixin, APIView):
    """View para obtener y actualizar el perfil del usuario autenticado"""

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Get profile",
        responses={200: UserSerializer},
    )
    def get(self, request):
        """Obtener perfil del usuario"""
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    @extend_schema(
        summary="Update profile",
        request=UserSerializer,
        responses={200: UserSerializer},
    )
    def patch(self, request):
        """Actualizar perfil del usuario"""
        user = request.user
        serializer = UserSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        # Solo permitir actualizar first_name, last_name y session_timeout
        allowed_fields = ["first_name", "last_name", "session_timeout"]
        for field in request.data.keys():
            if field not in allowed_fields:
                return Response(
                    {"detail": "Solo puedes actualizar tu nombre y tiempo de sesión."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Validar session_timeout si se proporciona
        if "session_timeout" in request.data:
            timeout = request.data["session_timeout"]
            if not isinstance(timeout, int) or timeout < 5 or timeout > 120:
                return Response(
                    {
                        "session_timeout": [
                            "El timeout debe ser un número entre 5 y 120 minutos"
                        ]
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer.save()
        return Response(serializer.data)


class CheckUserExistsView(APIView):
    """
    Vista para verificar si un usuario existe en la plataforma por email.
    Útil para profesores que quieren saber si un estudiante ya tiene cuenta.
    """

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Check if user exists",
        parameters=[
            OpenApiParameter(name="email", type=str, required=True),
        ],
        responses={
            200: inline_serializer(
                name="UserExistsResponse",
                fields={
                    "exists": serializers.BooleanField(),
                    "email": serializers.EmailField(),
                    "first_name": serializers.CharField(),
                    "last_name": serializers.CharField(),
                    "role": serializers.CharField(),
                    "is_active": serializers.BooleanField(),
                    "is_verified": serializers.BooleanField(),
                },
            )
        },
    )
    def get(self, request):
        """
        Verifica si existe un usuario con el email proporcionado.
        Retorna información básica del usuario si existe.
        """
        if getattr(request.user, "role", None) not in {
            User.Roles.ADMIN,
            User.Roles.TEACHER,
        }:
            return Response(
                {"detail": "No tienes permisos para consultar usuarios."},
                status=status.HTTP_403_FORBIDDEN,
            )

        active_tenant = resolve_active_tenant(request, request.user)
        if active_tenant is None:
            return Response(
                {"detail": "No tienes una institución activa válida."},
                status=status.HTTP_403_FORBIDDEN,
            )

        email = request.query_params.get("email", "").strip().lower()

        if not email:
            return Response(
                {"detail": "El parámetro email es requerido"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.filter(email=email, tenant=active_tenant).first()
        if user is None:
            return Response(
                {"exists": False, "detail": "Usuario no encontrado"},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Retornar información básica del usuario dentro de la institución activa.
        return Response(
            {
                "exists": True,
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "role": getattr(user, "role", "STUDENT"),
                "is_active": user.is_active,
                "is_verified": getattr(user, "is_email_verified", True),
            },
            status=status.HTTP_200_OK,
        )


class ContactMessageView(APIView):
    """
    Vista para recibir mensajes del formulario de contacto público.
    No requiere autenticación pero sí verificación de Turnstile.
    """

    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Send contact message",
        request=ContactMessageSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        """Crear un nuevo mensaje de contacto"""
        serializer = ContactMessageSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                {"error": "Datos inválidos", "details": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verificar Turnstile
        turnstile_token = serializer.validated_data.get("turnstile_token")

        # Obtener IP del cliente (centralizada)
        remote_ip = get_client_ip(request)

        if not verify_turnstile_token(turnstile_token, remote_ip):
            return Response(
                {
                    "error": "Verificación de seguridad fallida. Por favor intenta de nuevo."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Guardar el mensaje en la base de datos
        contact_message = ContactMessage.objects.create(
            name=serializer.validated_data["name"],
            email=serializer.validated_data["email"],
            subject=serializer.validated_data["subject"],
            message=serializer.validated_data["message"],
            legal_consent_accepted=serializer.validated_data["legal_acceptance"],
            legal_consent_version=settings.LEGAL_CONSENT_VERSION,
            legal_consent_accepted_at=timezone.now(),
            legal_consent_ip=remote_ip,
            legal_consent_user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
        )

        return Response(
            {
                "message": "Mensaje enviado exitosamente. Te responderemos pronto.",
                "id": contact_message.id,
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(
    apply_ratelimit(key="ip", rate="10/m", method="POST", block=True),
    name="post",
)
class WaitlistJoinView(APIView):
    """Vista pública para unirse a la waitlist desde la landing."""

    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Join waitlist",
        request=WaitlistEntrySerializer,
        responses={200: OpenApiTypes.OBJECT, 201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = WaitlistEntrySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        name = serializer.validated_data["name"]
        email = serializer.validated_data["email"]

        waitlist_entry, created = WaitlistEntry.objects.get_or_create(
            email=email,
            defaults={"name": name},
        )

        if not created:
            return Response(
                {
                    "message": "Este correo ya estaba registrado en la waitlist.",
                    "already_joined": True,
                    "id": waitlist_entry.id,
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                "message": "Te uniste exitosamente a la waitlist.",
                "already_joined": False,
                "id": waitlist_entry.id,
            },
            status=status.HTTP_201_CREATED,
        )
