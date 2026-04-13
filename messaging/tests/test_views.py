import pytest
from django.urls import reverse
from rest_framework import status
from messaging.models import Conversation, Message
from accounts.models import Tenant
from courses.models import Subject, Enrollment
from courses.models_curriculum import GradeLevel, CourseSection, Course


@pytest.fixture
def admin_tenant():
    return Tenant.objects.create(name="Test Tenant", slug="test-tenant")


@pytest.mark.django_db
class TestConversationViewSet:
    @staticmethod
    def _create_course(tenant, name_suffix="A"):
        grade = GradeLevel.objects.create(tenant=tenant, name=f"Grado-{name_suffix}", order=1)
        section = CourseSection.objects.create(tenant=tenant, name=f"Sec-{name_suffix}")
        return Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name=f"Curso-{name_suffix}",
        )

    def test_list_conversations_with_no_active_tenant(self, authenticated_client):
        # Student without active tenant
        url = reverse("conversation-list")
        response = authenticated_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 0

    def test_list_conversations(
        self, authenticated_client, student_user, teacher_user, admin_tenant
    ):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])

        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)

        url = reverse("conversation-list")
        response = authenticated_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1
        assert response.data[0]["id"] == conversation.id

    def test_read_all(self, authenticated_client, student_user, teacher_user, admin_tenant):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])

        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)

        Message.objects.create(
            conversation=conversation, sender=teacher_user, content="Test msg", is_read=False
        )

        url = reverse("conversation-read-all", kwargs={"pk": conversation.id})
        response = authenticated_client.post(url)

        assert response.status_code == status.HTTP_200_OK
        assert Message.objects.filter(is_read=False).count() == 0

    def test_start_conversation_no_tenant(self, authenticated_client):
        url = reverse("conversation-start")
        response = authenticated_client.post(url, {"recipient_id": 1})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_start_conversation_no_recipient(
        self, authenticated_client, student_user, admin_tenant
    ):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        url = reverse("conversation-start")
        response = authenticated_client.post(url, {})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_start_conversation_self(self, authenticated_client, student_user, admin_tenant):
        student_user.tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        url = reverse("conversation-start")
        response = authenticated_client.post(url, {"recipient_id": student_user.id})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_start_conversation_success(
        self, authenticated_client, student_user, teacher_user, admin_tenant
    ):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        teacher_user.tenant = admin_tenant
        teacher_user.active_tenant = admin_tenant
        teacher_user.save(update_fields=["tenant", "active_tenant"])

        course = self._create_course(admin_tenant)
        subject = Subject.objects.create(
            tenant=admin_tenant,
            name="Historia",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=admin_tenant, subject=subject, student=student_user)

        url = reverse("conversation-start")
        response = authenticated_client.post(url, {"recipient_id": teacher_user.id}, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        assert Conversation.objects.count() == 1

        # Test creating the same conversation returns existing
        response2 = authenticated_client.post(url, {"recipient_id": teacher_user.id}, format="json")
        assert response2.status_code == status.HTTP_200_OK
        assert Conversation.objects.count() == 1


@pytest.mark.django_db
class TestMessageViewSet:
    def test_list_messages(self, authenticated_client, student_user, teacher_user, admin_tenant):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])

        conversation = Conversation.objects.create(tenant=admin_tenant)
        conversation.participants.add(student_user, teacher_user)

        Message.objects.create(conversation=conversation, sender=teacher_user, content="Msg")

        url = reverse("message-list")
        response = authenticated_client.get(url, {"conversation": conversation.id})
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1

    def test_create_message_no_tenant(self, authenticated_client):
        url = reverse("message-list")
        response = authenticated_client.post(url, {})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_create_message_empty(self, authenticated_client, student_user, admin_tenant):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        url = reverse("message-list")
        response = authenticated_client.post(url, {"conversation_id": 1})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_create_message_invalid_conversation(
        self, authenticated_client, student_user, admin_tenant
    ):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        url = reverse("message-list")
        response = authenticated_client.post(url, {"conversation_id": 999, "content": "Test"})
        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
class TestUserSearchViewSet:
    def test_user_search(self, authenticated_client, student_user, teacher_user, admin_tenant):
        student_user.tenant = admin_tenant
        student_user.active_tenant = admin_tenant
        student_user.save(update_fields=["tenant", "active_tenant"])
        teacher_user.tenant = admin_tenant
        teacher_user.active_tenant = admin_tenant
        teacher_user.first_name = "TeacherSearch"
        teacher_user.save(update_fields=["tenant", "active_tenant", "first_name"])

        course = TestConversationViewSet._create_course(admin_tenant, name_suffix="Search")
        subject = Subject.objects.create(
            tenant=admin_tenant,
            name="Filosofía",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=admin_tenant, subject=subject, student=student_user)

        url = reverse("user-search-list")
        response = authenticated_client.get(url, {"search": "TeacherSearch"})
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1
        assert response.data[0]["id"] == teacher_user.id
