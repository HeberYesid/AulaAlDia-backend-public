"""Carga dos instituciones sintéticas en una base E2E vacía; nunca imprime credenciales."""

import json
import os
from datetime import date
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import Tenant
from courses.models import SchoolYear, Subject
from courses.models_curriculum import (
    Course,
    CourseSubject,
    Curriculum,
    CurriculumSubject,
    GradeLevel,
)


def seed():
    if settings.SETTINGS_MODULE != "config.settings.ci" or connection.vendor != "postgresql":
        raise RuntimeError("La carga E2E requiere el perfil PostgreSQL de CI.")
    connection.ensure_connection()
    if not connection.connection.info.dbname.startswith("aula_ci_e2e_"):
        raise RuntimeError("La carga E2E requiere una base desechable aula_ci_e2e_*.")
    password = os.environ["AULA_E2E_PASSWORD"]
    if len(password) < 20:
        raise RuntimeError("Genera una contraseña sintética de al menos 20 caracteres.")
    manifest = Path(os.environ["AULA_E2E_MANIFEST"])
    user_model = get_user_model()
    year = timezone.localdate().year
    with transaction.atomic():
        if manifest.exists() or Tenant.objects.exists() or user_model.objects.exists():
            raise RuntimeError("La carga E2E requiere una base vacía y un manifiesto nuevo.")
        institutions = {}
        for label in ("a", "b"):
            name = f"Institución E2E {label.upper()}"
            subject_name = f"Materia exclusiva E2E {label.upper()}"
            code = f"E2E-{label.upper()}"
            email = f"aula-e2e-{label}@example.test"
            tenant = Tenant.objects.create(name=name, slug=f"aula-e2e-{label}")
            admin = user_model.objects.create_user(
                username=email,
                email=email,
                password=password,
                role="ADMIN",
                is_email_verified=True,
                tenant=tenant,
                active_tenant=tenant,
            )
            school_year = SchoolYear.objects.create(
                tenant=tenant,
                start_date=date(year, 1, 1),
                end_date=date(year, 12, 31),
                enrollment_open_date=date(year, 1, 1),
                enrollment_close_date=date(year, 12, 31),
                evaluation_type=SchoolYear.EvaluationType.TRIMESTER,
                is_active=True,
                created_by=admin,
            )
            teacher_email = f"aula-e2e-docente-{label}@example.test"
            teacher = user_model.objects.create_user(
                username=teacher_email, email=teacher_email, role="TEACHER", tenant=tenant
            )
            grade = GradeLevel.objects.create(tenant=tenant, name="Sexto")
            course = Course.objects.create(
                tenant=tenant, grade_level=grade, display_name="Sexto A", school_year=school_year
            )
            subject = Subject.objects.create(
                tenant=tenant, name=subject_name, code=code, course=course, teacher=teacher
            )
            curriculum = Curriculum.objects.create(
                tenant=tenant, name="Malla E2E", grade_level=grade
            )
            curriculum_subject = CurriculumSubject.objects.create(
                tenant=tenant, curriculum=curriculum, name=subject_name, code=code
            )
            assignment = CourseSubject.objects.create(
                tenant=tenant,
                course=course,
                curriculum_subject=curriculum_subject,
                code=code,
                teacher=teacher,
            )
            institutions[label] = {
                "tenantId": str(tenant.public_id),
                "name": name,
                "email": email,
                "subjectId": subject.pk,
                "assignmentId": assignment.pk,
                "subjectName": subject_name,
            }
        with manifest.open("x", encoding="utf-8") as output:
            json.dump(institutions, output, ensure_ascii=False)


seed()
