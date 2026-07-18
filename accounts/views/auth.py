"""Authentication views: register, login, verify, password reset, Google OAuth."""

import logging

from django.utils import timezone
from django.db import transaction
from django.utils.decorators import method_decorator
from django.conf import settings
from django.contrib.auth import get_user_model

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework_simplejwt.views import TokenRefreshView

from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

from drf_spectacular.utils import extend_schema, OpenApiTypes

from accounts.models import EmailVerificationCode, TenantAccessAudit
from notifications.models import Notification
from accounts.serializers import (
    RegisterSerializer,
    LoginSerializer,
    VerifyCodeSerializer,
    ResendCodeSerializer,
    RegisterTeacherSerializer,
    RegisterTutorSerializer,
    GoogleLoginSerializer,
    CompleteGoogleRegistrationSerializer,
    UserSerializer,
    TenantTokenRefreshSerializer,
)
from accounts.utils import send_verification_code_email, get_client_ip
from accounts.tenant_context import (
    resolve_invitation_tenant,
    resolve_request_tenant,
    resolve_active_tenant,
)
from accounts.ratelimit import (
    ratelimit_auth,
    ratelimit_strict_auth,
    ratelimit_email,
    apply_ratelimit,
    clear_failed_login_attempts,
    get_failed_login_lockout_seconds,
    register_failed_login_attempt,
)
from accounts.jwt_utils import issue_tenant_scoped_tokens
from accounts.audit import TenantOperationAuditMixin

from .helpers import (
    _auto_revoke_support_access,
    _failed_login_lockout_response,
    _get_google_registration_invitation,
    _request_ip_address,
)

User = get_user_model()
logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("aulaaldia.audit")


@method_decorator(ratelimit_auth, name="post")
class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new user",
        description="Register a new user and send verification code.",
        request=RegisterSerializer,
        responses={
            201: OpenApiTypes.OBJECT,
        },
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(ratelimit_auth, name="post")
class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Login",
        description="Login with email and password to get JWT tokens.",
        request=LoginSerializer,
        responses={200: LoginSerializer},
    )
    def post(self, request):
        email = request.data.get("email", "")
        client_ip = _request_ip_address(request)
        retry_after_seconds = get_failed_login_lockout_seconds(email, client_ip)
        if retry_after_seconds:
            return _failed_login_lockout_response(retry_after_seconds)

        serializer = LoginSerializer(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except AuthenticationFailed as exc:
            if exc.get_codes() == "invalid_credentials":
                retry_after_seconds = register_failed_login_attempt(email, client_ip)
                if retry_after_seconds:
                    return _failed_login_lockout_response(retry_after_seconds)
            raise

        clear_failed_login_attempts(email, client_ip)
        return Response(serializer.validated_data, status=status.HTTP_200_OK)


class LogoutView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="Logout",
        description="Records a logout event in the audit trail. On the client side, tokens should be discarded.",
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        user = request.user
        tenant = request.user.active_tenant

        if tenant:
            TenantAccessAudit.objects.create(
                user=user,
                tenant=tenant,
                action=TenantAccessAudit.Action.LOGOUT,
                ip_address=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000],
            )

            audit_logger.info(
                "logout_success",
                extra={
                    "event": "logout_success",
                    "user_id": user.id,
                    "tenant_id": str(tenant.public_id),
                    "ip": get_client_ip(request),
                },
            )

        return Response({"message": "Logout exitoso."}, status=status.HTTP_200_OK)


@method_decorator(ratelimit_strict_auth, name="post")
class VerifyCodeView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Verify email with 6-digit code",
        request=VerifyCodeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = VerifyCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = serializer.validated_data["user"]
        verification_code = serializer.validated_data["verification_code"]

        # Marcar el código como usado
        verification_code.mark_used()

        # Verificar el email del usuario
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])

        logger.info(
            "Usuario %s verificado exitosamente",
            user.email,
        )

        return Response(
            {"message": "Correo verificado exitosamente. Ya puedes iniciar sesión."},
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_email, name="post")
class ResendCodeView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Resend verification code",
        request=ResendCodeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = ResendCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"]
        user = User.objects.filter(email=email).first()

        if user and not user.is_email_verified:
            send_verification_code_email(user)

        return Response(
            {
                "message": "Si el email existe y no está verificado, recibirás un nuevo código de verificación."
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_auth, name="post")
class RegisterTeacherView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new teacher",
        request=RegisterTeacherSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = RegisterTeacherSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro de profesor exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(ratelimit_auth, name="post")
class RegisterTutorView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Register new caregiver",
        request=RegisterTutorSerializer,
        responses={201: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = RegisterTutorSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Registro de acudiente exitoso. Hemos enviado un código de verificación de 6 dígitos a tu correo."
            },
            status=status.HTTP_201_CREATED,
        )


@method_decorator(
    apply_ratelimit(key="user_or_ip", rate="3/m", method="POST", block=True),
    name="post",
)
class ChangePasswordView(APIView):
    """View para cambiar la contraseña del usuario autenticado"""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user = request.user
        current_password = request.data.get("current_password")
        new_password = request.data.get("new_password")

        if not current_password or not new_password:
            return Response(
                {
                    "detail": "Debes proporcionar tu contraseña actual y la nueva contraseña."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verificar contraseña actual
        if not user.check_password(current_password):
            return Response(
                {"current_password": ["La contraseña actual es incorrecta"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validar nueva contraseña
        try:
            from accounts.validators import validate_password_strength

            validate_password_strength(new_password)
        except ValidationError as e:
            return Response(
                {"new_password": e.detail},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cambiar contraseña
        user.set_password(new_password)
        user.save()

        _auto_revoke_support_access(
            user,
            reason="Revocación automática por cambio de contraseña.",
            request=request,
        )

        # Crear notificación de seguridad
        Notification.objects.create(
            recipient=user,
            type=Notification.Type.GENERAL,
            title=" Contraseña actualizada",
            message=f"Tu contraseña fue cambiada exitosamente el {timezone.now().strftime('%d/%m/%Y a las %H:%M')}. Si no fuiste tú, contacta al administrador inmediatamente.",
            is_read=False,
        )

        return Response(
            {"message": "Contraseña cambiada exitosamente"}, status=status.HTTP_200_OK
        )


@method_decorator(ratelimit_email, name="post")
class ForgotPasswordView(APIView):
    """Envía un código de verificación para recuperar contraseña"""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get("email", "").strip().lower()

        if not email:
            return Response(
                {"detail": "Debes ingresar tu correo electrónico para continuar."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            # Por seguridad, no revelamos si el email existe o no
            return Response(
                {"message": "Si el email existe, recibirás un código de verificación"},
                status=status.HTTP_200_OK,
            )

        # Enviar email con código de verificación
        send_verification_code_email(user, is_password_reset=True)

        return Response(
            {"message": "Si el email existe, recibirás un código de verificación"},
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_strict_auth, name="post")
class ResetPasswordView(APIView):
    """Restablece la contraseña usando el código de verificación"""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get("email", "").strip().lower()
        code = request.data.get("code", "").strip()
        new_password = request.data.get("new_password", "")

        if not all([email, code, new_password]):
            return Response(
                {
                    "detail": "Debes ingresar tu correo, el código de verificación y la nueva contraseña."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validar longitud de contraseña
        try:
            from accounts.validators import validate_password_strength

            validate_password_strength(new_password)
        except ValidationError as e:
            return Response(
                {
                    "detail": str(e.detail[0])
                    if isinstance(e.detail, list)
                    else str(e.detail)
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return Response(
                {"detail": "Código inválido o expirado"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Buscar código válido
        try:
            verification_code = EmailVerificationCode.objects.get(
                user=user, code=code, code_type="PASSWORD_RESET", is_used=False
            )

            if not verification_code.is_valid():
                return Response(
                    {"detail": "El código ha expirado. Solicita uno nuevo"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        except EmailVerificationCode.DoesNotExist:
            return Response(
                {"detail": "Código inválido o expirado"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Cambiar contraseña
        user.set_password(new_password)
        user.save()

        _auto_revoke_support_access(
            user,
            reason="Revocación automática por restablecimiento de contraseña.",
            request=request,
        )

        # Marcar código como usado
        verification_code.mark_used()

        # Crear notificación de seguridad
        Notification.objects.create(
            recipient=user,
            type=Notification.Type.GENERAL,
            title="🔐 Contraseña restablecida",
            message=f"Tu contraseña fue restablecida exitosamente el {timezone.now().strftime('%d/%m/%Y a las %H:%M')}. Si no fuiste tú, contacta al administrador inmediatamente.",
            is_read=False,
        )

        return Response(
            {
                "message": "Contraseña restablecida exitosamente. Ya puedes iniciar sesión"
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(ratelimit_auth, name="post")
class GoogleLoginView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        summary="Google Login",
        request=GoogleLoginSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["id_token"]

        try:
            client_id = getattr(settings, "GOOGLE_CLIENT_ID", None)
            logger.debug("Verifying Google Token. Client ID: %s", client_id)

            # Specify the CLIENT_ID of the app that accesses the backend:
            # Added clock_skew_in_seconds to handle local dev time differences
            id_info = id_token.verify_oauth2_token(
                token, google_requests.Request(), client_id, clock_skew_in_seconds=300
            )

            # ID token is valid. Get the user's Google Account ID from the decoded token.
            email = id_info["email"].lower()
            first_name = id_info.get("given_name", "")
            last_name = id_info.get("family_name", "")

            user = User.objects.filter(email=email).first()
            is_new_user = not user

            if not user:
                tenant = resolve_request_tenant(request)
                if tenant is None:
                    return Response(
                        {
                            "detail": (
                                "Debes iniciar el registro desde una institución activa."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Create as STUDENT by default; role can be upgraded via
                # the complete-google-registration endpoint after authentication
                user = User.objects.create(
                    username=email,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    role=User.Roles.STUDENT,
                    is_email_verified=True,
                    tenant=tenant,
                    active_tenant=tenant,
                )
                user.set_unusable_password()
                user.save()

            # If user exists but wasn't verified, verify them now
            if not user.is_email_verified:
                user.is_email_verified = True
                user.save()

            # Capture previous login info before updating
            prev_last_login = user.last_login
            prev_last_login_ip = getattr(user, "last_login_ip", None)

            # Extract client IP
            client_ip = get_client_ip(request)

            # Update last login fields
            user.last_login = timezone.now()
            user.last_login_ip = client_ip
            user.save(update_fields=["last_login", "last_login_ip"])

            active_tenant = resolve_active_tenant(request, user)

            if active_tenant:
                TenantAccessAudit.objects.create(
                    user=user,
                    tenant=active_tenant,
                    action=TenantAccessAudit.Action.LOGIN,
                    ip_address=client_ip,
                    user_agent=request.META.get("HTTP_USER_AGENT", "")[:1000]
                    if request
                    else "",
                )

            token_data = issue_tenant_scoped_tokens(user, active_tenant)

            return Response(
                {
                    "refresh": token_data["refresh"],
                    "access": token_data["access"],
                    "user": UserSerializer(user).data,
                    "active_tenant_id": token_data["active_tenant_id"],
                    "is_new_user": is_new_user,
                    "last_login_at": prev_last_login.isoformat()
                    if prev_last_login
                    else None,
                    "last_login_ip": prev_last_login_ip,
                }
            )

        except ValueError as e:
            # Invalid token
            logger.warning("Google Token Verification Failed: %s", e)
            return Response(
                {
                    "detail": "La verificación con Google falló. Por favor, intenta de nuevo."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error("Google Login Error: %s", e, exc_info=True)
            return Response(
                {
                    "detail": "Ocurrió un error inesperado al iniciar sesión con Google. Por favor, intenta de nuevo más tarde."
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


@method_decorator(ratelimit_auth, name="post")
class TenantTokenRefreshView(TokenRefreshView):
    serializer_class = TenantTokenRefreshSerializer


class CompleteGoogleRegistrationView(APIView):
    """
    Upgrades a Google-authenticated user's role only when a valid
    teacher/tutor invitation exists for the authenticated email.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = CompleteGoogleRegistrationSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        invitation_code = serializer.validated_data["invitation_code"]
        user = request.user
        role, invitation, error = _get_google_registration_invitation(
            invitation_code,
            user.email,
        )
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        tenant = resolve_invitation_tenant(invitation)
        request_tenant = resolve_request_tenant(request)
        if request_tenant and request_tenant.id != tenant.id:
            return Response(
                {"error": "Esta invitación pertenece a otra institución activa."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if user.tenant_id and user.tenant_id != tenant.id:
            return Response(
                {
                    "error": (
                        "Ya perteneces a otra institución y no puedes unirte a una segunda."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if role == User.Roles.TUTOR and invitation.student_id:
            student = invitation.student
            if student.tutor_id and student.tutor_id != user.id:
                return Response(
                    {"error": "El estudiante ya tiene un acudiente asociado."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        with transaction.atomic():
            user.role = role
            user.tenant = tenant
            user.active_tenant = tenant
            user.save(update_fields=["role", "tenant", "active_tenant"])

            if getattr(invitation, "tenant_id", None) != tenant.id:
                invitation.tenant = tenant
                invitation.save(update_fields=["tenant"])

            if role == User.Roles.TUTOR and invitation.student_id:
                if student.tutor_id != user.id:
                    student.tutor = user
                    student.save(update_fields=["tutor"])

            invitation.mark_used(user)

        return Response(
            {
                "message": f"Rol actualizado a {role} exitosamente.",
                "user": UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )
