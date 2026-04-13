import pytest
from django.urls import reverse
from unittest.mock import patch

from accounts.models import Tenant, TutorInvitationCode


@pytest.mark.django_db
class TestStudentTutorInvitationAPI:
    @patch("accounts.views.invitations.send_tutor_invitation_email")
    def test_student_can_create_tutor_invitation(
        self,
        mock_send_tutor_invitation_email,
        authenticated_client,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Invitacion", slug="colegio-invitacion")
        assign_user_to_tenant(student_user, tenant)

        response = authenticated_client.post(
            reverse("student-tutor-invitation"),
            {"email": "caregiver@example.com"},
            format="json",
        )

        assert response.status_code == 201
        invitation = TutorInvitationCode.objects.get(email="caregiver@example.com")
        assert invitation.student == student_user
        assert invitation.tenant == tenant
        assert response.data["invitation_code"] == invitation.code
        assert response.data["tenant_id"] == str(tenant.public_id)
        mock_send_tutor_invitation_email.assert_called_once_with(invitation)
