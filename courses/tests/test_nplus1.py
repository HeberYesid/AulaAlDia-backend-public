import uuid
import pytest
from datetime import date
from django.urls import reverse
from django.test.utils import CaptureQueriesContext
from django.db import connection

from accounts.models import Tenant
from courses.models import Subject, Enrollment, AcademicPeriod, StudentExerciseResult, Exercise, SchoolYear
from django.contrib.auth import get_user_model

User = get_user_model()

@pytest.mark.django_db
class TestCoursesNPlusOne:
    def _create_active_school_year(self, tenant, teacher_user):
        return SchoolYear.objects.create(
            tenant=tenant,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
            enrollment_open_date=date(2025, 12, 1),
            enrollment_close_date=date(2026, 2, 28),
            is_active=True,
            created_by=teacher_user,
        )

    def _seed_dashboard_dataset(self, student_user, teacher_user, tenant, enrollment_count):
        self._create_active_school_year(tenant, teacher_user)
        period = AcademicPeriod.objects.create(
            tenant=tenant,
            year=2026,
            sequence=1,
            name="Periodo 1",
            start_date=date(2026, 1, 15),
            end_date=date(2026, 3, 15),
            created_by=teacher_user,
        )

        for index in range(enrollment_count):
            subject = Subject.objects.create(
                tenant=tenant,
                name=uuid.uuid4().hex,
                code=f"SUB-{tenant.id}-{enrollment_count:02d}-{index:03d}",
                teacher=teacher_user,
            )
            enrollment = Enrollment.objects.create(
                tenant=tenant,
                student=student_user,
                subject=subject,
            )
            exercise = Exercise.objects.create(
                tenant=tenant,
                subject=subject,
                academic_period=period,
                name=f"Ejercicio {index}",
                order=1,
            )

            StudentExerciseResult.objects.create(
                tenant=tenant,
                enrollment=enrollment,
                exercise=exercise,
                status=StudentExerciseResult.Status.SUBMITTED,
                score=4.0,
            )

        return tenant

    def test_subject_list_query_count_is_constant(
        self,
        teacher_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_id_small = uuid.uuid4().hex[:8]
        tenant1 = Tenant.objects.create(name=f"Small Tenant {tenant_id_small}", slug=f"small-{tenant_id_small}", max_members=100)
        assign_user_to_tenant(teacher_user, tenant1)
        assign_user_to_tenant(student_user, tenant1)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant1.public_id))

        self._seed_dashboard_dataset(student_user, teacher_user, tenant1, 2)
        teacher_client.get(reverse('subject-list')) # prime
        
        with CaptureQueriesContext(connection) as small_ctx:
            response_small = teacher_client.get(reverse('subject-list'))
        small_queries = len(small_ctx.captured_queries)

        tenant_id_large = uuid.uuid4().hex[:8]
        tenant2 = Tenant.objects.create(name=f"Large Tenant {tenant_id_large}", slug=f"large-{tenant_id_large}", max_members=100)
        assign_user_to_tenant(teacher_user, tenant2)
        assign_user_to_tenant(student_user, tenant2)
        teacher_client.credentials(HTTP_X_TENANT_ID=str(tenant2.public_id))

        self._seed_dashboard_dataset(student_user, teacher_user, tenant2, 10)
        teacher_client.get(reverse('subject-list')) # prime
        
        with CaptureQueriesContext(connection) as large_ctx:
            response_large = teacher_client.get(reverse('subject-list'))
        large_queries = len(large_ctx.captured_queries)

        assert response_small.status_code == 200
        assert response_large.status_code == 200
        
        # It's okay if results are paginated, but if not, data size is larger
        
        # Constant query behavior (O(1)) test
        assert large_queries <= small_queries + 4

    def test_my_enrollments_query_count_is_constant(
        self,
        authenticated_client,
        student_user,
        teacher_user,
        assign_user_to_tenant,
    ):
        tenant_id_small = uuid.uuid4().hex[:8]
        tenant1 = Tenant.objects.create(name=f"Small Tenant EN {tenant_id_small}", slug=f"small-en-{tenant_id_small}", max_members=100)
        assign_user_to_tenant(teacher_user, tenant1)
        assign_user_to_tenant(student_user, tenant1)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant1.public_id))

        self._seed_dashboard_dataset(student_user, teacher_user, tenant1, 2)
        authenticated_client.get(reverse('my-enrollments')) # prime
        
        with CaptureQueriesContext(connection) as small_ctx:
            response_small = authenticated_client.get(reverse('my-enrollments'))
        small_queries = len(small_ctx.captured_queries)

        tenant_id_large = uuid.uuid4().hex[:8]
        tenant2 = Tenant.objects.create(name=f"Large Tenant EN {tenant_id_large}", slug=f"large-en-{tenant_id_large}", max_members=100)
        assign_user_to_tenant(teacher_user, tenant2)
        assign_user_to_tenant(student_user, tenant2)
        authenticated_client.credentials(HTTP_X_TENANT_ID=str(tenant2.public_id))

        self._seed_dashboard_dataset(student_user, teacher_user, tenant2, 10)
        authenticated_client.get(reverse('my-enrollments')) # prime
        
        with CaptureQueriesContext(connection) as large_ctx:
            response_large = authenticated_client.get(reverse('my-enrollments'))
        large_queries = len(large_ctx.captured_queries)

        assert response_small.status_code == 200
        assert response_large.status_code == 200
        assert len(response_large.data.get('enrollments', [])) > len(response_small.data.get('enrollments', []))
        
        # Constant query behavior (O(1)) test
        assert large_queries <= small_queries + 4
