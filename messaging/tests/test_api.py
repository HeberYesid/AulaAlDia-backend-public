import pytest
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.urls import reverse
from messaging.models import Conversation, Message
from accounts.models import Tenant
from courses.models import Subject, Enrollment
from courses.models_curriculum import GradeLevel, CourseSection, Course

User = get_user_model()


def create_tenant_with_members(assign_user_to_tenant, *users):
    slug_seed = uuid4().hex[:8]
    tenant = Tenant.objects.create(
        name=f"Tenant Test {slug_seed}",
        slug=f"tenant-test-{slug_seed}",
    )
    for user in users:
        assign_user_to_tenant(user, tenant)
    return tenant


@pytest.mark.django_db
class TestConversationAPI:
    def test_list_conversations(
        self, api_client, student_user, teacher_user, assign_user_to_tenant
    ):
        """Test listing conversations for a user"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)

        # Create a conversation
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        # Another conversation for teacher only (with another student)
        try:
            other_student = User.objects.get(username="other_student")
        except User.DoesNotExist:
            other_student = User.objects.create_user(
                username="other_student",
                email="other@test.com",
                password="password123",
                role="STUDENT",
            )

        assign_user_to_tenant(other_student, tenant)

        other_conv = Conversation.objects.create(tenant=tenant)
        other_conv.participants.add(teacher_user, other_student)

        # Login as student
        api_client.force_authenticate(user=student_user)

        url = reverse("conversation-list")
        response = api_client.get(url)

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["id"] == conversation.id
        assert response["X-Total-Count"] == "1"
        assert response["X-Limit"] == "100"
        assert response["X-Offset"] == "0"

    def test_start_conversation_success(
        self, api_client, student_user, teacher_user, assign_user_to_tenant
    ):
        """Test starting a new conversation"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)
        api_client.force_authenticate(user=student_user)

        url = reverse("conversation-start")
        data = {"recipient_id": teacher_user.id}

        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 403
        assert Conversation.objects.count() == 0

    def test_start_conversation_student_to_related_teacher_success(
        self, api_client, student_user, teacher_user, assign_user_to_tenant
    ):
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)
        grade = GradeLevel.objects.create(tenant=tenant, name="6", order=1)
        section = CourseSection.objects.create(tenant=tenant, name="A")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="6A",
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        api_client.force_authenticate(user=student_user)

        response = api_client.post(
            reverse("conversation-start"),
            {"recipient_id": teacher_user.id},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        assert Conversation.objects.count() == 1
        assert teacher_user in Conversation.objects.first().participants.all()

    def test_start_conversation_tutor_to_related_teacher_success(
        self,
        api_client,
        student_user,
        teacher_user,
        tutor_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(
            assign_user_to_tenant,
            student_user,
            teacher_user,
            tutor_user,
        )
        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        grade = GradeLevel.objects.create(tenant=tenant, name="7", order=2)
        section = CourseSection.objects.create(tenant=tenant, name="B")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="7B",
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Lenguaje",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        api_client.force_authenticate(user=tutor_user)
        response = api_client.post(
            reverse("conversation-start"),
            {"recipient_id": teacher_user.id},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        assert Conversation.objects.count() == 1

    def test_start_conversation_tutor_to_admin_success(
        self,
        api_client,
        tutor_user,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(assign_user_to_tenant, tutor_user, admin_user)
        api_client.force_authenticate(user=tutor_user)

        response = api_client.post(
            reverse("conversation-start"),
            {"recipient_id": admin_user.id},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201

    def test_start_conversation_tutor_to_unrelated_student_forbidden(
        self,
        api_client,
        tutor_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(assign_user_to_tenant, tutor_user, student_user)
        api_client.force_authenticate(user=tutor_user)

        response = api_client.post(
            reverse("conversation-start"),
            {"recipient_id": student_user.id},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 403

    def test_start_conversation_teacher_to_related_tutor_success(
        self,
        api_client,
        teacher_user,
        student_user,
        tutor_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(
            assign_user_to_tenant,
            teacher_user,
            student_user,
            tutor_user,
        )
        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        grade = GradeLevel.objects.create(tenant=tenant, name="8", order=3)
        section = CourseSection.objects.create(tenant=tenant, name="C")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="8C",
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Biología",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        api_client.force_authenticate(user=teacher_user)

        response = api_client.post(
            reverse("conversation-start"),
            {"recipient_id": tutor_user.id},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201

    def test_start_conversation_existing(
        self, api_client, student_user, teacher_user, assign_user_to_tenant
    ):
        """Test starting a conversation that already exists returns the existing one"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)

        grade = GradeLevel.objects.create(tenant=tenant, name="10", order=5)
        section = CourseSection.objects.create(tenant=tenant, name="E")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="10E",
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Física",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        api_client.force_authenticate(user=student_user)

        url = reverse("conversation-start")
        data = {"recipient_id": teacher_user.id}

        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        # View returns 200 for existing
        assert response.status_code == 200
        assert response.data["id"] == conversation.id
        # Should not create duplicate
        assert Conversation.objects.count() == 1

    def test_start_conversation_self_error(self, api_client, student_user, assign_user_to_tenant):
        """Test cannot start conversation with self"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user)
        api_client.force_authenticate(user=student_user)

        url = reverse("conversation-start")
        data = {"recipient_id": student_user.id}

        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert response.status_code == 400

    def test_read_all_messages(self, api_client, student_user, teacher_user, assign_user_to_tenant):
        """Test marking all messages as read"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        # Teacher sends message to student
        Message.objects.create(conversation=conversation, sender=teacher_user, content="Msg 1")
        Message.objects.create(conversation=conversation, sender=teacher_user, content="Msg 2")

        api_client.force_authenticate(user=student_user)

        url = reverse("conversation-read-all", args=[conversation.id])
        response = api_client.post(url, HTTP_X_TENANT_ID=str(tenant.public_id))

        assert response.status_code == 200
        assert Message.objects.filter(is_read=True).count() == 2


@pytest.mark.django_db
class TestMessageAPI:
    def test_send_message(self, api_client, student_user, teacher_user, assign_user_to_tenant):
        """Test sending a message"""
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, teacher_user)

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student_user, teacher_user)

        api_client.force_authenticate(user=student_user)

        url = reverse("message-list")
        data = {"conversation_id": conversation.id, "content": "Hello Professor"}

        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 201
        assert response.data["content"] == "Hello Professor"
        assert Message.objects.count() == 1
        assert Message.objects.first().sender == student_user

    def test_send_message_not_participant(self, api_client, student_user, assign_user_to_tenant):
        """Test cannot send message to conversation user is not part of"""
        # Create conversation between two others
        other1 = User.objects.create_user(
            username="u1", email="u1@t.com", password="p", role="STUDENT"
        )
        other2 = User.objects.create_user(
            username="u2", email="u2@t.com", password="p", role="TEACHER"
        )
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, other1, other2)

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(other1, other2)

        api_client.force_authenticate(user=student_user)

        url = reverse("message-list")
        data = {"conversation_id": conversation.id, "content": "Intruder message"}

        response = api_client.post(
            url,
            data,
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        # View returns 404 because it filters conversation by participants
        assert response.status_code == 404

    def test_list_messages_security(self, api_client, student_user, assign_user_to_tenant):
        """Test cannot verify messages of other conversations"""
        other3 = User.objects.create_user(
            username="u3", email="u3@t.com", password="p", role="STUDENT"
        )
        other4 = User.objects.create_user(
            username="u4", email="u4@t.com", password="p", role="TEACHER"
        )
        tenant = create_tenant_with_members(assign_user_to_tenant, student_user, other3, other4)

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(other3, other4)
        Message.objects.create(conversation=conversation, sender=other3, content="Private")

        api_client.force_authenticate(user=student_user)

        # Try to list messages filtering by that conversation ID
        url = reverse("message-list")
        response = api_client.get(
            f"{url}?conversation={conversation.id}",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert len(response.data) == 0


@pytest.mark.django_db
class TestUserSearchAPI:
    def test_search_users_returns_same_tenant_members(
        self, api_client, student_user, assign_user_to_tenant
    ):
        tenant = Tenant.objects.create(name="Tenant Search", slug="tenant-search")
        assign_user_to_tenant(student_user, tenant)

        visible_user = User.objects.create_user(
            username="admin-visible",
            email="admin-visible@example.com",
            password="password123",
            role="ADMIN",
        )
        assign_user_to_tenant(visible_user, tenant)

        hidden_user = User.objects.create_user(
            username="otro-tenant",
            email="otro@example.com",
            password="password123",
            role="ADMIN",
        )
        other_tenant = Tenant.objects.create(name="Tenant Hidden", slug="tenant-hidden")
        assign_user_to_tenant(hidden_user, other_tenant)

        api_client.force_authenticate(user=student_user)
        response = api_client.get(
            reverse("user-search-list"),
            {"search": "admin-visible"},
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        assert [item["id"] for item in response.data] == [visible_user.id]

    def test_user_search_tutor_returns_related_teachers_and_admin_only(
        self,
        api_client,
        tutor_user,
        student_user,
        teacher_user,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Tenant Tutor Search", slug="tenant-tutor-search")
        assign_user_to_tenant(tutor_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(admin_user, tenant)

        outsider_teacher = User.objects.create_user(
            username="teacher-out",
            email="teacher-out@example.com",
            password="password123",
            role="TEACHER",
        )
        assign_user_to_tenant(outsider_teacher, tenant)

        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        grade = GradeLevel.objects.create(tenant=tenant, name="9", order=4)
        section = CourseSection.objects.create(tenant=tenant, name="D")
        course = Course.objects.create(
            tenant=tenant,
            grade_level=grade,
            section=section,
            display_name="9D",
        )
        subject = Subject.objects.create(
            tenant=tenant,
            name="Química",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, student=student_user, subject=subject)

        api_client.force_authenticate(user=tutor_user)
        response = api_client.get(
            reverse("user-search-list"),
            {"search": ""},
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        returned_ids = {item["id"] for item in response.data}
        assert teacher_user.id in returned_ids
        assert admin_user.id in returned_ids
        assert outsider_teacher.id not in returned_ids
        assert student_user.id not in returned_ids


@pytest.mark.django_db
class TestConversationModerationAPI:
    def test_admin_can_lock_and_unlock_conversation(
        self,
        api_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(assign_user_to_tenant, admin_user, teacher_user)
        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(admin_user, teacher_user)

        api_client.force_authenticate(user=admin_user)

        lock_response = api_client.post(
            reverse("conversation-lock", args=[conversation.id]),
            {"reason": "Lenguaje inapropiado"},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert lock_response.status_code == 200
        assert lock_response.data["is_locked"] is True
        assert lock_response.data["moderation_reason"] == "Lenguaje inapropiado"

        unlock_response = api_client.post(
            reverse("conversation-unlock", args=[conversation.id]),
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )
        assert unlock_response.status_code == 200
        assert unlock_response.data["is_locked"] is False

    def test_locked_conversation_blocks_new_messages(
        self,
        api_client,
        admin_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = create_tenant_with_members(assign_user_to_tenant, admin_user, teacher_user)
        conversation = Conversation.objects.create(
            tenant=tenant,
            status=Conversation.ModerationStatus.LOCKED,
            moderation_reason="Investigación",
            moderated_by=admin_user,
        )
        conversation.participants.add(admin_user, teacher_user)

        api_client.force_authenticate(user=teacher_user)

        response = api_client.post(
            reverse("message-list"),
            {"conversation_id": conversation.id, "content": "Mensaje"},
            format="json",
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 403
        assert Message.objects.filter(conversation=conversation).count() == 0
