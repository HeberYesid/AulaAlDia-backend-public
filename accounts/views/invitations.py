"""Invitation detail views for teachers, tutors, and student-tutor invitations."""

import logging
from datetime import timedelta

from django.utils import timezone
from django.contrib.auth import get_user_model

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

from drf_spectacular.utils import extend_schema, OpenApiTypes

from accounts.models import TeacherInvitationCode, TutorInvitationCode
from accounts.serializers import StudentTutorInvitationSerializer
from accounts.utils import send_tutor_invitation_email
from accounts.tenant_context import resolve_active_tenant
from accounts.permissions import IsStudent
from accounts.audit import TenantOperationAuditMixin

from .helpers import _serialize_invitation_preview

User = get_user_model()
logger = logging.getLogger(__name__)


class TeacherInvitationDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, code):
        invitation = (
            TeacherInvitationCode.objects.select_related("tenant")
            .filter(code=code.strip().upper())
            .first()
        )
        data = _serialize_invitation_preview(invitation, User.Roles.TEACHER)
        if data is None:
            return Response(
                {"detail": "Invitación inválida o expirada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(data)


class TutorInvitationDetailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, code):
        invitation = (
            TutorInvitationCode.objects.select_related("tenant", "student")
            .filter(code=code.strip().upper())
            .first()
        )
        data = _serialize_invitation_preview(invitation, User.Roles.TUTOR)
        if data is None:
            return Response(
                {"detail": "Invitación inválida o expirada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(data)


class StudentTutorInvitationView(TenantOperationAuditMixin, APIView):
    permission_classes = [permissions.IsAuthenticated, IsStudent]

    def get(self, request):
        student = request.user
        pending_invitation = (
            TutorInvitationCode.objects.select_related("student")
            .filter(student=student, used=False, expires_at__gt=timezone.now())
            .order_by("-created_at")
            .first()
        )

        data = {
            "has_tutor": bool(student.tutor_id),
            "tutor": None,
            "pending_invitation": None,
        }

        if student.tutor_id:
            tutor_name = f"{student.tutor.first_name} {student.tutor.last_name}".strip()
            data["tutor"] = {
                "email": student.tutor.email,
                "name": tutor_name or student.tutor.email,
            }

        if pending_invitation:
            preview = _serialize_invitation_preview(pending_invitation, User.Roles.TUTOR)
            if preview:
                data["pending_invitation"] = {
                    "email": preview["email"],
                    "expires_at": preview["expires_at"],
                    "student_name": preview.get("student_name", ""),
                }

        return Response(data)

    def post(self, request):
        serializer = StudentTutorInvitationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        student = request.user
        if student.tutor_id:
            return Response(
                {"detail": "Ya tienes un acudiente asociado."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        tenant = resolve_active_tenant(request, student)
        if tenant is None:
            return Response(
                {"detail": "Debes pertenecer a una institución activa para invitar acudientes."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"]
        pending_invitation = (
            TutorInvitationCode.objects.filter(
                student=student,
                used=False,
                expires_at__gt=timezone.now(),
            )
            .order_by("-created_at")
            .first()
        )

        expires_at = timezone.now() + timedelta(days=30)
        status_code = status.HTTP_201_CREATED
        message = "Invitación enviada correctamente al acudiente."

        if pending_invitation:
            if pending_invitation.email.lower() != email:
                return Response(
                    {
                        "detail": (
                            "Ya tienes una invitación pendiente para otro correo. Usa el mismo correo para reenviar."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            pending_invitation.code = TutorInvitationCode.generate_code()
            pending_invitation.created_by = student
            pending_invitation.tenant = tenant
            pending_invitation.expires_at = expires_at
            pending_invitation.student = student
            pending_invitation.save(
                update_fields=[
                    "code",
                    "created_by",
                    "tenant",
                    "expires_at",
                    "student",
                ]
            )
            invitation = pending_invitation
            status_code = status.HTTP_200_OK
            message = "Invitación reenviada correctamente al acudiente."
        else:
            invitation = TutorInvitationCode.objects.create(
                email=email,
                code=TutorInvitationCode.generate_code(),
                created_by=student,
                tenant=tenant,
                student=student,
                expires_at=expires_at,
            )

        send_tutor_invitation_email(invitation)

        return Response(
            {
                "message": message,
                "invitation_code": invitation.code,
                "tenant_id": (
                    str(invitation.tenant.public_id)
                    if getattr(invitation, "tenant_id", None)
                    else None
                ),
                "invitation": {
                    "email": invitation.email,
                    "expires_at": invitation.expires_at,
                },
            },
            status=status_code,
        )
