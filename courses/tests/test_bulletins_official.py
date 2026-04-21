import pytest
import importlib
from django.core.files.base import ContentFile
from django.db.models import F
from django.utils import timezone

from accounts.models import Tenant
from courses.models import AcademicPeriod, Bulletin, StudentFinancialHold
from courses.services_bulletins_official import (
    BulletinStateError,
    approve_bulletin,
    build_financial_hold_lookup,
    can_download_official_pdf,
    has_active_financial_hold,
    issue_bulletin,
)


def test_migration_backfill_sets_legacy_issued_timestamps_from_created_at():
    migration_module = importlib.import_module(
        "courses.migrations.0032_bulletin_official_workflow_and_financial_hold"
    )

    class DummyQuerySet:
        def __init__(self):
            self.update_kwargs = None

        def update(self, **kwargs):
            self.update_kwargs = kwargs

    class DummyManager:
        def __init__(self):
            self.filter_kwargs = None
            self.queryset = DummyQuerySet()

        def filter(self, **kwargs):
            self.filter_kwargs = kwargs
            return self.queryset

    class DummyBulletin:
        objects = DummyManager()

    class DummyApps:
        @staticmethod
        def get_model(app_label, model_name):
            assert app_label == "courses"
            assert model_name == "Bulletin"
            return DummyBulletin

    migration_module.backfill_existing_bulletins_as_issued(DummyApps(), schema_editor=None)

    assert DummyBulletin.objects.filter_kwargs == {"official_status": "DRAFT"}
    assert DummyBulletin.objects.queryset.update_kwargs["official_status"] == "ISSUED"
    assert DummyBulletin.objects.queryset.update_kwargs["approved_at"] == F("created_at")
    assert DummyBulletin.objects.queryset.update_kwargs["issued_at"] == F("created_at")


@pytest.mark.django_db
class TestOfficialBulletinService:
    @pytest.fixture(autouse=True)
    def _setup(self, admin_user, student_user, assign_user_to_tenant):
        tenant = Tenant.objects.create(name="Colegio Oficial", slug="colegio-oficial")
        assign_user_to_tenant(admin_user, tenant)
        assign_user_to_tenant(student_user, tenant)

        self.tenant = tenant
        self.admin_user = admin_user
        self.student_user = student_user
        self.period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            period_number=1,
            sequence=1,
            is_closed=True,
            created_by=admin_user,
            closed_at=timezone.now(),
        )
        self.bulletin = Bulletin.objects.create(
            tenant=tenant,
            student=student_user,
            academic_period=self.period,
        )

    def test_approve_transitions_draft_to_approved(self):
        updated = approve_bulletin(
            self.bulletin, actor=self.admin_user, official_comment="Revisado"
        )

        assert updated.official_status == Bulletin.OfficialStatus.APPROVED
        assert updated.approved_at is not None
        assert updated.approved_by_id == self.admin_user.id
        assert updated.official_comment == "Revisado"

    def test_issue_requires_approved_state(self):
        with pytest.raises(BulletinStateError):
            issue_bulletin(self.bulletin, actor=self.admin_user)

    def test_issue_transitions_approved_to_issued_and_generates_pdf(self):
        approve_bulletin(self.bulletin, actor=self.admin_user)

        updated = issue_bulletin(self.bulletin, actor=self.admin_user)

        assert updated.official_status == Bulletin.OfficialStatus.ISSUED
        assert updated.issued_at is not None
        assert updated.issued_by_id == self.admin_user.id
        assert updated.official_pdf
        assert updated.official_pdf.name.endswith(".pdf")

    def test_has_active_financial_hold_handles_expired_hold(self):
        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=self.student_user,
            is_active=True,
            reason="Saldo pendiente",
            amount_due="120000.00",
            ends_at=timezone.now() - timezone.timedelta(days=1),
            created_by=self.admin_user,
        )

        assert has_active_financial_hold(student=self.student_user, tenant=self.tenant) is False

    def test_can_download_official_pdf_blocks_student_when_hold_is_active(self):
        approve_bulletin(self.bulletin, actor=self.admin_user)
        issue_bulletin(self.bulletin, actor=self.admin_user)
        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=self.student_user,
            is_active=True,
            reason="Cartera vencida",
            amount_due="220000.00",
            starts_at=timezone.now() - timezone.timedelta(days=3),
            created_by=self.admin_user,
        )

        can_download, message = can_download_official_pdf(
            user=self.student_user,
            bulletin=self.bulletin,
            allow_admin_override=False,
        )

        assert can_download is False
        assert "deuda" in message.lower()

    def test_can_download_official_pdf_allows_admin_override_even_with_hold(self):
        approve_bulletin(self.bulletin, actor=self.admin_user)
        issue_bulletin(self.bulletin, actor=self.admin_user)
        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=self.student_user,
            is_active=True,
            reason="Cartera vencida",
            amount_due="220000.00",
            starts_at=timezone.now() - timezone.timedelta(days=3),
            created_by=self.admin_user,
        )

        can_download, message = can_download_official_pdf(
            user=self.admin_user,
            bulletin=self.bulletin,
            allow_admin_override=True,
        )

        assert can_download is True
        assert message is None

    def test_issue_uses_existing_pdf_when_already_saved(self):
        approve_bulletin(self.bulletin, actor=self.admin_user)
        self.bulletin.official_pdf.save(
            "already.pdf", ContentFile(b"%PDF-1.4\n%existing\n"), save=True
        )
        existing_name = self.bulletin.official_pdf.name

        issued = issue_bulletin(self.bulletin, actor=self.admin_user)

        assert issued.official_pdf
        assert issued.official_pdf.name == existing_name

    def test_build_financial_hold_lookup_includes_only_active_pairs(self):
        StudentFinancialHold.objects.create(
            tenant=self.tenant,
            student=self.student_user,
            is_active=True,
            reason="Bloqueo vigente",
            amount_due="100000.00",
            starts_at=timezone.now() - timezone.timedelta(days=1),
            created_by=self.admin_user,
        )

        pairs = build_financial_hold_lookup(
            bulletins=Bulletin.objects.filter(pk=self.bulletin.pk)
        )

        assert (self.tenant.id, self.student_user.id) in pairs

    def test_can_download_uses_precomputed_hold_flag_when_provided(self, monkeypatch):
        approve_bulletin(self.bulletin, actor=self.admin_user)
        issue_bulletin(self.bulletin, actor=self.admin_user)

        def _should_not_be_called(*, student, tenant):
            raise AssertionError("get_financial_hold_message should not be called")

        monkeypatch.setattr(
            "courses.services_bulletins_official.get_financial_hold_message",
            _should_not_be_called,
        )

        allowed, message = can_download_official_pdf(
            user=self.student_user,
            bulletin=self.bulletin,
            allow_admin_override=False,
            has_active_hold=False,
        )

        assert allowed is True
        assert message is None
