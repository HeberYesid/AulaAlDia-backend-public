import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Tenant
from courses.models import (
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
    Enrollment,
    Exercise,
    SchoolYear,
    StudentFinancialHold,
    StudentExerciseResult,
    Subject,
)


def _create_active_school_year(tenant, created_by):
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
class TestAdminBulletinsAPI:
    @pytest.fixture(autouse=True)
    def _tenant_context(
        self,
        admin_user,
        teacher_user,
        student_user,
        assign_user_to_tenant,
    ):
        tenant = Tenant.objects.create(
            name="Colegio Admin Boletines",
            slug="colegio-admin-boletines",
        )
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(teacher_user, tenant)
        assign_user_to_tenant(student_user, tenant)
        _create_active_school_year(tenant, admin_user)
        self.tenant = tenant

    def _create_bulletin_for_year(
        self,
        admin_user,
        teacher_user,
        student_user,
        *,
        year,
        period_number,
        score,
        grade,
        code,
    ):
        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=year,
            period_number=period_number,
            sequence=period_number,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=admin_user,
        )
        subject = Subject.objects.create(
            tenant=self.tenant,
            name=f"Subject {code}",
            code=code,
            teacher=teacher_user,
        )
        enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=subject,
        )
        bulletin = Bulletin.objects.create(
            tenant=self.tenant,
            student=student_user,
            academic_period=period,
        )
        BulletinEntry.objects.create(
            tenant=self.tenant,
            bulletin=bulletin,
            enrollment=enrollment,
            grade=grade,
            average_score=score,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )
        return bulletin

    def test_close_groups_multiple_subjects(
        self, admin_client, admin_user, teacher_user, student_user
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        period = AcademicPeriod.objects.create(
            tenant=self.tenant,
            year=2026,
            period_number=1,
            sequence=1,
            created_by=admin_user,
        )

        chemistry = Subject.objects.create(
            tenant=self.tenant,
            name="Chemistry",
            code="CHEM-T",
            teacher=teacher_user,
        )
        chemistry_enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=chemistry,
        )
        chemistry_exercise = Exercise.objects.create(
            tenant=self.tenant,
            subject=chemistry,
            name="Ex1",
            order=1,
            academic_period=period,
        )
        StudentExerciseResult.objects.create(
            tenant=self.tenant,
            enrollment=chemistry_enrollment,
            exercise=chemistry_exercise,
            score=4.8,
            status=None,
        )
        chemistry_enrollment.manual_final_grade = 5.0
        chemistry_enrollment.save(update_fields=["manual_final_grade"])

        biology = Subject.objects.create(
            tenant=self.tenant,
            name="Biology",
            code="BIO-T",
            teacher=teacher_user,
        )
        biology_enrollment = Enrollment.objects.create(
            tenant=self.tenant,
            student=student_user,
            subject=biology,
        )
        biology_exercise = Exercise.objects.create(
            tenant=self.tenant,
            subject=biology,
            name="Ex2",
            order=1,
            academic_period=period,
        )
        StudentExerciseResult.objects.create(
            tenant=self.tenant,
            enrollment=biology_enrollment,
            exercise=biology_exercise,
            score=4.2,
            status=None,
        )
        biology_enrollment.manual_final_grade = 4.4
        biology_enrollment.save(update_fields=["manual_final_grade"])

        close_url = reverse("academic-period-close", kwargs={"pk": period.pk})
        response = admin_client.post(close_url)

        assert response.status_code == 200
        assert response.data["bulletins_created"] == 1

        bulletin = Bulletin.objects.get(student=student_user, academic_period=period)
        assert bulletin.entries.count() == 2
        subject_codes = set(bulletin.entries.values_list("enrollment__subject__code", flat=True))
        assert subject_codes == {"CHEM-T", "BIO-T"}

    def test_admin_list_only_active_school_year(
        self,
        admin_client,
        admin_user,
        teacher_user,
        student_user,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-2026",
        )
        self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2025,
            period_number=2,
            score=3.0,
            grade=3.2,
            code="HIS-ALFA",
        )

        list_url = reverse("admin-bulletins")
        response = admin_client.get(list_url)

        assert response.status_code == 200
        assert len(response.data["bulletins"]) == 1
        assert response.data["bulletins"][0]["year"] == 2026

    def test_admin_can_filter_list(
        self,
        admin_client,
        admin_user,
        teacher_user,
        student_user,
        create_user,
        assign_user_to_tenant,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-STU",
        )

        other_student = create_user(
            email="otro.boletin@example.com",
            username="otro.boletin@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_student, self.tenant)
        self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            other_student,
            year=2026,
            period_number=2,
            score=3.1,
            grade=3.3,
            code="ADM-OTH",
        )

        list_url = reverse("admin-bulletins")
        response = admin_client.get(
            list_url,
            {
                "search": "otro.boletin",
                "period_number": 2,
                "year": 2026,
            },
        )

        assert response.status_code == 200
        assert len(response.data["bulletins"]) == 1
        assert response.data["bulletins"][0]["period_number"] == 2
        assert response.data["bulletins"][0]["student_email"] == "otro.boletin@example.com"

    def test_admin_can_view_detail(self, admin_client, admin_user, teacher_user, student_user):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        bulletin = self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-DET",
        )

        detail_url = reverse("admin-bulletin-detail", kwargs={"pk": bulletin.pk})
        response = admin_client.get(detail_url)

        assert response.status_code == 200
        assert response.data["id"] == bulletin.id
        assert len(response.data["entries"]) == 1
        assert response.data["entries"][0]["subject_code"] == "ADM-DET"

    def test_admin_list_is_tenant_scoped(
        self,
        admin_client,
        admin_user,
        teacher_user,
        student_user,
        create_user,
        assign_user_to_tenant,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-TENANT-A",
        )

        other_tenant = Tenant.objects.create(
            name="Colegio Admin Boletines B",
            slug="colegio-admin-boletines-b",
        )
        other_admin = create_user(
            email="other.admin@example.com",
            username="other.admin@example.com",
            role="ADMIN",
        )
        other_teacher = create_user(
            email="other.teacher@example.com",
            username="other.teacher@example.com",
            role="TEACHER",
        )
        other_student = create_user(
            email="other.student@example.com",
            username="other.student@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_admin, other_tenant)
        assign_user_to_tenant(other_teacher, other_tenant)
        assign_user_to_tenant(other_student, other_tenant)
        _create_active_school_year(other_tenant, other_admin)

        other_period = AcademicPeriod.objects.create(
            tenant=other_tenant,
            year=2026,
            period_number=1,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=other_admin,
        )
        other_subject = Subject.objects.create(
            tenant=other_tenant,
            name="Other Subject",
            code="ADM-TENANT-B",
            teacher=other_teacher,
        )
        other_enrollment = Enrollment.objects.create(
            tenant=other_tenant,
            student=other_student,
            subject=other_subject,
        )
        other_bulletin = Bulletin.objects.create(
            tenant=other_tenant,
            student=other_student,
            academic_period=other_period,
        )
        BulletinEntry.objects.create(
            tenant=other_tenant,
            bulletin=other_bulletin,
            enrollment=other_enrollment,
            grade=3.9,
            average_score=3.9,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )

        list_url = reverse("admin-bulletins")
        response = admin_client.get(list_url)

        assert response.status_code == 200
        assert len(response.data["bulletins"]) == 1
        assert response.data["bulletins"][0]["student_email"] == student_user.email

    def test_student_cannot_access_admin_endpoints(
        self,
        authenticated_client,
        admin_user,
        teacher_user,
        student_user,
    ):
        authenticated_client.force_authenticate(user=student_user)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        bulletin = self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-DET-403",
        )

        list_url = reverse("admin-bulletins")
        list_response = authenticated_client.get(list_url)
        assert list_response.status_code == 403

        detail_url = reverse("admin-bulletin-detail", kwargs={"pk": bulletin.pk})
        detail_response = authenticated_client.get(detail_url)
        assert detail_response.status_code == 403

    def test_admin_can_approve_and_issue_bulletin(
        self,
        admin_client,
        admin_user,
        teacher_user,
        student_user,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        bulletin = self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-APP-ISS",
        )

        approve_url = reverse("admin-bulletin-approve", kwargs={"pk": bulletin.pk})
        approve_response = admin_client.post(
            approve_url,
            {"official_comment": "Boletín aprobado por coordinación"},
            format="json",
        )

        assert approve_response.status_code == 200
        assert approve_response.data["official_status"] == "APPROVED"
        assert approve_response.data["approved_by"] == admin_user.id

        issue_url = reverse("admin-bulletin-issue", kwargs={"pk": bulletin.pk})
        issue_response = admin_client.post(issue_url, format="json")

        assert issue_response.status_code == 200
        assert issue_response.data["official_status"] == "ISSUED"
        assert issue_response.data["issued_by"] == admin_user.id

    def test_admin_can_download_official_pdf_even_when_hold_is_active(
        self,
        admin_client,
        admin_user,
        teacher_user,
        student_user,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        bulletin = self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-PDF-01",
        )

        admin_client.post(
            reverse("admin-bulletin-approve", kwargs={"pk": bulletin.pk}), format="json"
        )
        admin_client.post(
            reverse("admin-bulletin-issue", kwargs={"pk": bulletin.pk}), format="json"
        )

        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=student_user,
            is_active=True,
            reason="Cartera vencida",
            amount_due="120000.00",
            starts_at=timezone.now() - timezone.timedelta(days=1),
            created_by=admin_user,
        )

        download_url = reverse("admin-bulletin-official-pdf", kwargs={"pk": bulletin.pk})
        response = admin_client.get(download_url)

        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"

    def test_teacher_cannot_approve_or_issue_bulletin(
        self,
        teacher_client,
        admin_user,
        teacher_user,
        student_user,
    ):
        teacher_client.force_authenticate(user=teacher_user)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        bulletin = self._create_bulletin_for_year(
            admin_user,
            teacher_user,
            student_user,
            year=2026,
            period_number=1,
            score=4.2,
            grade=4.4,
            code="ADM-403-01",
        )

        approve_url = reverse("admin-bulletin-approve", kwargs={"pk": bulletin.pk})
        issue_url = reverse("admin-bulletin-issue", kwargs={"pk": bulletin.pk})

        assert teacher_client.post(approve_url, format="json").status_code == 403
        assert teacher_client.post(issue_url, format="json").status_code == 403

    def test_admin_cannot_approve_bulletin_from_other_tenant(
        self,
        admin_client,
        admin_user,
        create_user,
        assign_user_to_tenant,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        other_tenant = Tenant.objects.create(
            name="Colegio Tenant Externo",
            slug="colegio-tenant-externo",
        )
        other_admin = create_user(
            email="other.tenant.admin@example.com",
            username="other.tenant.admin@example.com",
            role="ADMIN",
        )
        other_teacher = create_user(
            email="other.tenant.teacher@example.com",
            username="other.tenant.teacher@example.com",
            role="TEACHER",
        )
        other_student = create_user(
            email="other.tenant.student@example.com",
            username="other.tenant.student@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_admin, other_tenant)
        assign_user_to_tenant(other_teacher, other_tenant)
        assign_user_to_tenant(other_student, other_tenant)
        _create_active_school_year(other_tenant, other_admin)

        other_period = AcademicPeriod.objects.create(
            tenant=other_tenant,
            year=2026,
            period_number=1,
            sequence=1,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=other_admin,
        )
        other_subject = Subject.objects.create(
            tenant=other_tenant,
            name="Other Tenant Subject",
            code="OTH-TENANT-01",
            teacher=other_teacher,
        )
        other_enrollment = Enrollment.objects.create(
            tenant=other_tenant,
            student=other_student,
            subject=other_subject,
        )
        other_bulletin = Bulletin.objects.create(
            tenant=other_tenant,
            student=other_student,
            academic_period=other_period,
        )
        BulletinEntry.objects.create(
            tenant=other_tenant,
            bulletin=other_bulletin,
            enrollment=other_enrollment,
            grade=4.0,
            average_score=4.0,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )

        approve_url = reverse("admin-bulletin-approve", kwargs={"pk": other_bulletin.pk})
        response = admin_client.post(approve_url, format="json")

        assert response.status_code == 404

    def test_admin_cannot_issue_bulletin_from_other_tenant(
        self,
        admin_client,
        admin_user,
        create_user,
        assign_user_to_tenant,
    ):
        admin_client.force_authenticate(user=admin_user)
        admin_client.credentials(HTTP_X_TENANT_ID=str(self.tenant.public_id))

        other_tenant = Tenant.objects.create(
            name="Colegio Tenant Externo 2",
            slug="colegio-tenant-externo-2",
        )
        other_admin = create_user(
            email="other.tenant.admin2@example.com",
            username="other.tenant.admin2@example.com",
            role="ADMIN",
        )
        other_teacher = create_user(
            email="other.tenant.teacher2@example.com",
            username="other.tenant.teacher2@example.com",
            role="TEACHER",
        )
        other_student = create_user(
            email="other.tenant.student2@example.com",
            username="other.tenant.student2@example.com",
            role="STUDENT",
        )
        assign_user_to_tenant(other_admin, other_tenant)
        assign_user_to_tenant(other_teacher, other_tenant)
        assign_user_to_tenant(other_student, other_tenant)
        _create_active_school_year(other_tenant, other_admin)

        other_period = AcademicPeriod.objects.create(
            tenant=other_tenant,
            year=2026,
            period_number=2,
            sequence=2,
            is_closed=True,
            closed_at=timezone.now(),
            created_by=other_admin,
        )
        other_subject = Subject.objects.create(
            tenant=other_tenant,
            name="Other Tenant Subject 2",
            code="OTH-TENANT-02",
            teacher=other_teacher,
        )
        other_enrollment = Enrollment.objects.create(
            tenant=other_tenant,
            student=other_student,
            subject=other_subject,
        )
        other_bulletin = Bulletin.objects.create(
            tenant=other_tenant,
            student=other_student,
            academic_period=other_period,
            official_status=Bulletin.OfficialStatus.APPROVED,
            approved_at=timezone.now(),
            approved_by=other_admin,
        )
        BulletinEntry.objects.create(
            tenant=other_tenant,
            bulletin=other_bulletin,
            enrollment=other_enrollment,
            grade=3.8,
            average_score=3.8,
            graded_count=2,
            submitted_count=0,
            total_exercises=2,
        )

        issue_url = reverse("admin-bulletin-issue", kwargs={"pk": other_bulletin.pk})
        response = admin_client.post(issue_url, format="json")

        assert response.status_code == 404
