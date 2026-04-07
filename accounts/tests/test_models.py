import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta
from accounts.models import (
    EmailVerificationCode,
    TeacherInvitationCode,
    Tenant,
)

User = get_user_model()


@pytest.mark.django_db
class TestUserModel:
    """Tests for User model"""

    def test_create_user(self, user_data):
        """Test creating a regular user"""
        user = User.objects.create_user(
            username=user_data["email"],
            email=user_data["email"],
            password=user_data["password"],
        )
        assert user.email == user_data["email"]
        assert user.username == user_data["email"]
        assert user.check_password(user_data["password"])
        assert not user.is_staff
        assert not user.is_superuser
        assert user.is_active

    def test_create_superuser(self):
        """Test creating a superuser"""
        admin = User.objects.create_superuser(
            username="admin@example.com",
            email="admin@example.com",
            password="adminpass123",
        )
        assert admin.is_staff
        assert admin.is_superuser
        assert admin.is_active

    def test_user_roles(self, create_user):
        """Test user role assignment"""
        student = create_user(role=User.Roles.STUDENT)
        teacher = create_user(
            email="teacher@test.com",
            username="teacher@test.com",
            role=User.Roles.TEACHER,
        )

        assert student.role == User.Roles.STUDENT
        assert teacher.role == User.Roles.TEACHER

    def test_user_str_representation(self, student_user):
        """Test string representation of user"""
        assert str(student_user) == student_user.email


@pytest.mark.django_db
class TestEmailVerificationCode:
    """Tests for EmailVerificationCode model"""

    def test_create_verification_code(self, student_user):
        """Test creating a verification code"""
        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() + timedelta(minutes=15),
        )
        assert code.user == student_user
        assert code.code == "123456"
        assert not code.is_used

    def test_verification_code_is_valid(self, student_user):
        """Test if verification code is valid"""
        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() + timedelta(minutes=15),
        )
        assert code.is_valid()

    def test_verification_code_expired(self, student_user):
        """Test expired verification code"""
        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        assert not code.is_valid()

    def test_verification_code_used(self, student_user):
        """Test used verification code"""
        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() + timedelta(minutes=15),
            is_used=True,
        )
        assert not code.is_valid()

    def test_mark_code_as_used(self, student_user):
        """Test marking code as used"""
        code = EmailVerificationCode.objects.create(
            user=student_user,
            code="123456",
            expires_at=timezone.now() + timedelta(minutes=15),
        )
        code.mark_used()
        assert code.is_used


@pytest.mark.django_db
class TestTeacherInvitationCode:
    """Tests for TeacherInvitationCode model"""

    def test_create_invitation_code(self, admin_user, assign_user_to_tenant):
        """Test creating an invitation code"""
        tenant = Tenant.objects.create(name="Colegio Invitaciones", slug="colegio-invitaciones")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="newteacher@example.com",
            code="ABC123DEF456",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
        )
        assert invitation.email == "newteacher@example.com"
        assert invitation.code == "ABC123DEF456"
        assert not invitation.used

    def test_generate_code(self):
        """Test code generation"""
        code = TeacherInvitationCode.generate_code()
        assert len(code) == 12
        assert code.isupper()

    def test_invitation_is_valid(self, admin_user, assign_user_to_tenant):
        """Test if invitation is valid"""
        tenant = Tenant.objects.create(name="Colegio Valid", slug="colegio-valid")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="TEST12345678",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
        )
        assert invitation.is_valid()

    def test_invitation_expired(self, admin_user, assign_user_to_tenant):
        """Test expired invitation"""
        tenant = Tenant.objects.create(name="Colegio Exp", slug="colegio-exp")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="TEST12345678",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() - timedelta(days=1),
        )
        assert not invitation.is_valid()

    def test_invitation_already_used(self, admin_user, assign_user_to_tenant):
        """Test already used invitation"""
        tenant = Tenant.objects.create(name="Colegio Used", slug="colegio-used")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="TEST12345678",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
            used=True,
        )
        assert not invitation.is_valid()

    def test_mark_invitation_as_used(self, admin_user, teacher_user, assign_user_to_tenant):
        """Test marking invitation as used"""
        tenant = Tenant.objects.create(name="Colegio Mark", slug="colegio-mark")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="TEST12345678",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
        )
        invitation.mark_used(teacher_user)

        assert invitation.used
        assert invitation.used_by == teacher_user
        assert invitation.used_at is not None

    def test_invitation_str_representation(self, admin_user, assign_user_to_tenant):
        """Test string representation of invitation"""
        tenant = Tenant.objects.create(name="Colegio Str", slug="colegio-str")
        assign_user_to_tenant(admin_user, tenant)
        invitation = TeacherInvitationCode.objects.create(
            email="teacher@example.com",
            code="TEST12345678",
            created_by=admin_user,
            tenant=tenant,
            expires_at=timezone.now() + timedelta(days=7),
        )
        assert "teacher@example.com" in str(invitation)
        assert "TEST12345678" in str(invitation)
        assert "Disponible" in str(invitation)


@pytest.mark.django_db
class TestTenantDeletionCascade:
    def test_deleting_tenant_deletes_associated_users(
        self,
        create_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Purga", slug="colegio-purga")
        admin = create_user(
            email="admin-purga@test.com",
            username="admin-purga@test.com",
            role=User.Roles.ADMIN,
        )
        teacher = create_user(
            email="teacher-purga@test.com",
            username="teacher-purga@test.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(admin, tenant)
        assign_user_to_tenant(teacher, tenant)

        tenant.delete()

        assert User.objects.filter(id=admin.id).exists() is False
        assert User.objects.filter(id=teacher.id).exists() is False


@pytest.mark.django_db
class TestTenantCommercialLayer:
    def test_plan_defaults_for_school(self):
        defaults = Tenant.plan_quota_defaults(Tenant.Plan.SCHOOL)
        assert defaults["max_subjects"] == 80
        assert defaults["max_students"] == 2000
        assert defaults["max_teachers"] == 120
        assert defaults["max_members"] == 2300

    def test_apply_plan_defaults_enterprise_sets_unlimited(self):
        tenant = Tenant.objects.create(
            name="Tenant Enterprise",
            slug="tenant-enterprise",
            max_subjects=1,
            max_students=1,
            max_teachers=1,
            max_members=1,
        )

        tenant.apply_plan_defaults(plan=Tenant.Plan.ENTERPRISE)

        assert tenant.max_subjects is None
        assert tenant.max_students is None
        assert tenant.max_teachers is None
        assert tenant.max_members is None

    def test_teacher_limit_reached(self, create_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(
            name="Tenant Teachers",
            slug="tenant-teachers",
            max_teachers=1,
        )
        teacher = create_user(
            email="teacher-limit@test.com",
            username="teacher-limit@test.com",
            role=User.Roles.TEACHER,
        )
        assign_user_to_tenant(teacher, tenant)

        assert tenant.is_teacher_limit_reached() is True

    def test_member_limit_reached(self, create_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(
            name="Tenant Members",
            slug="tenant-members",
            max_members=2,
        )
        owner = create_user(email="own@test.com", username="own@test.com", role="ADMIN")
        student = create_user(
            email="student-limit@test.com",
            username="student-limit@test.com",
            role=User.Roles.STUDENT,
        )

        assign_user_to_tenant(owner, tenant)
        assign_user_to_tenant(student, tenant)

        assert tenant.is_member_limit_reached() is True
