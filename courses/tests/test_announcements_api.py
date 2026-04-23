import pytest
from django.urls import reverse

from accounts.models import Tenant
from courses.models import Announcement, Subject, Enrollment
from courses.models_curriculum import GradeLevel, CourseSection, Course


def _create_course(tenant, grade_name, section_name, display_name):
    grade, _ = GradeLevel.objects.get_or_create(
        tenant=tenant,
        name=grade_name,
        defaults={"order": 1},
    )
    section, _ = CourseSection.objects.get_or_create(tenant=tenant, name=section_name)
    return Course.objects.create(
        tenant=tenant,
        grade_level=grade,
        section=section,
        display_name=display_name,
    )


def _create_school_year(tenant, created_by):
    from courses.models import SchoolYear

    return SchoolYear.objects.create(
        tenant=tenant,
        start_date="2026-01-01",
        end_date="2026-12-31",
        enrollment_open_date="2026-01-10",
        enrollment_close_date="2026-03-10",
        evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
        is_active=True,
        created_by=created_by,
    )


@pytest.mark.django_db
class TestAnnouncementTargetingAPI:
    def test_admin_can_create_role_targeted_announcement(
        self,
        admin_client,
        admin_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Roles", slug="colegio-roles")
        assign_user_to_tenant(admin_user, tenant)
        _create_school_year(tenant, admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = admin_client.post(
            reverse("announcement-list"),
            {
                "title": "Comunicado docente",
                "content": "Solo para profesores",
                "target_scope": "ROLES",
                "target_roles": ["TEACHER"],
                "target_courses": [],
            },
            format="json",
        )

        assert response.status_code == 201
        assert response.data["target_scope"] == "ROLES"
        assert response.data["target_roles"] == ["TEACHER"]

    def test_teacher_cannot_create_announcement(
        self,
        teacher_client,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Teacher No", slug="colegio-teacher-no")
        assign_user_to_tenant(teacher_user, tenant)
        _create_school_year(tenant, teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        response = teacher_client.post(
            reverse("announcement-list"),
            {
                "title": "No permitido",
                "content": "X",
                "target_scope": "ALL",
                "target_roles": [],
                "target_courses": [],
            },
            format="json",
        )

        assert response.status_code == 403

    def test_student_sees_role_targeted_announcement_only_if_role_matches(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Target Role", slug="colegio-target-role")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        _create_school_year(tenant, teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        Announcement.objects.create(
            tenant=tenant,
            title="Solo docentes",
            content="No visible para estudiantes",
            target_scope=Announcement.TargetScope.ROLES,
            target_roles=["TEACHER"],
            is_active=True,
        )
        Announcement.objects.create(
            tenant=tenant,
            title="Solo estudiantes",
            content="Visible para estudiantes",
            target_scope=Announcement.TargetScope.ROLES,
            target_roles=["STUDENT"],
            is_active=True,
        )

        response = authenticated_client.get(reverse("announcement-list"))

        assert response.status_code == 200
        titles = {item["title"] for item in response.data}
        assert "Solo estudiantes" in titles
        assert "Solo docentes" not in titles

    def test_student_sees_course_targeted_announcement_only_if_enrolled(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Target Course", slug="colegio-target-course")
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        _create_school_year(tenant, teacher_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant.public_id))

        course_a = _create_course(tenant, "6", "A", "6A")
        course_b = _create_course(tenant, "6", "B", "6B")

        subject = Subject.objects.create(
            tenant=tenant,
            name="Matemáticas",
            teacher=teacher_user,
            course=course_a,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)

        visible = Announcement.objects.create(
            tenant=tenant,
            title="Curso A",
            content="Visible",
            target_scope=Announcement.TargetScope.COURSES,
            is_active=True,
        )
        visible.target_courses.set([course_a])

        hidden = Announcement.objects.create(
            tenant=tenant,
            title="Curso B",
            content="No visible",
            target_scope=Announcement.TargetScope.COURSES,
            is_active=True,
        )
        hidden.target_courses.set([course_b])

        response = authenticated_client.get(reverse("announcement-list"))

        assert response.status_code == 200
        titles = {item["title"] for item in response.data}
        assert "Curso A" in titles
        assert "Curso B" not in titles

    def test_tutor_sees_course_targeted_announcement_for_linked_student_course(
        self,
        api_client,
        tutor_user,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(name="Colegio Tutor Course", slug="colegio-tutor-course")
        assign_user_to_tenant(tutor_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        _create_school_year(tenant, teacher_user)
        student_user.tutor = tutor_user
        student_user.save(update_fields=["tutor"])

        course = _create_course(tenant, "7", "A", "7A")
        subject = Subject.objects.create(
            tenant=tenant,
            name="Inglés",
            teacher=teacher_user,
            course=course,
        )
        Enrollment.objects.create(tenant=tenant, subject=subject, student=student_user)

        targeted = Announcement.objects.create(
            tenant=tenant,
            title="Reunión 7A",
            content="Dirigido a 7A",
            target_scope=Announcement.TargetScope.COURSES,
            is_active=True,
        )
        targeted.target_courses.set([course])

        api_client.force_authenticate(user=tutor_user)
        response = api_client.get(
            reverse("announcement-list"),
            HTTP_X_TENANT_ID=str(tenant.public_id),
        )

        assert response.status_code == 200
        titles = {item["title"] for item in response.data}
        assert "Reunión 7A" in titles
