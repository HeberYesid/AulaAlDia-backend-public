from django.db import migrations, models
import django.db.models.deletion


def backfill_subject_course(apps, schema_editor):
    Subject = apps.get_model("courses", "Subject")
    Course = apps.get_model("courses", "Course")
    GradeLevel = apps.get_model("courses", "GradeLevel")
    SchoolYear = apps.get_model("courses", "SchoolYear")
    Enrollment = apps.get_model("courses", "Enrollment")
    Exercise = apps.get_model("courses", "Exercise")
    CalendarEvent = apps.get_model("courses", "CalendarEvent")
    Observation = apps.get_model("courses", "Observation")
    Tenant = apps.get_model("accounts", "Tenant")
    User = apps.get_model("accounts", "User")

    tenant_cache = {}
    grade_cache = {}
    course_cache = {}
    legacy_tenant = None

    def get_tenant(tenant_id):
        if tenant_id in tenant_cache:
            return tenant_cache[tenant_id]
        tenant = Tenant.objects.filter(id=tenant_id).first()
        tenant_cache[tenant_id] = tenant
        return tenant

    def get_legacy_tenant():
        nonlocal legacy_tenant
        if legacy_tenant is None:
            legacy_tenant, _ = Tenant.objects.get_or_create(
                slug="legacy-subjects",
                defaults={"name": "Institución Legacy"},
            )
        return legacy_tenant

    def get_grade_level(tenant):
        if tenant.id in grade_cache:
            return grade_cache[tenant.id]

        grade_level, _ = GradeLevel.objects.get_or_create(
            tenant=tenant,
            name="Grado Migrado",
            defaults={"order": 0, "is_active": True},
        )
        grade_cache[tenant.id] = grade_level
        return grade_level

    def get_active_school_year(tenant):
        return (
            SchoolYear.objects.filter(tenant=tenant, is_active=True)
            .order_by("-start_date", "-id")
            .first()
        )

    def get_or_create_fallback_course(tenant):
        if tenant.id in course_cache:
            return course_cache[tenant.id]

        grade_level = get_grade_level(tenant)
        active_school_year = get_active_school_year(tenant)
        school_year_id = active_school_year.id if active_school_year else None

        course = (
            Course.objects.filter(
                tenant=tenant,
                grade_level=grade_level,
                section__isnull=True,
                school_year_id=school_year_id,
            )
            .order_by("id")
            .first()
        )

        if course is None:
            suffix = active_school_year.start_date.year if active_school_year else "Legacy"
            course = Course.objects.create(
                tenant=tenant,
                grade_level=grade_level,
                section=None,
                display_name=f"Curso General {suffix}",
                school_year=active_school_year,
                is_active=True,
            )

        course_cache[tenant.id] = course
        return course

    def infer_course_from_relations(subject_id):
        for relation_model in (Enrollment, Exercise, CalendarEvent, Observation):
            course_id = (
                relation_model.objects.filter(
                    subject_id=subject_id,
                    course_subject__isnull=False,
                )
                .values_list("course_subject__course_id", flat=True)
                .order_by("course_subject__course_id")
                .first()
            )
            if course_id:
                return course_id
        return None

    for subject in Subject.objects.filter(course__isnull=True).iterator():
        inferred_course_id = infer_course_from_relations(subject.id)
        if inferred_course_id:
            updates = ["course"]
            subject.course_id = inferred_course_id

            if subject.tenant_id is None:
                inferred_tenant_id = (
                    Course.objects.filter(id=inferred_course_id)
                    .values_list("tenant_id", flat=True)
                    .first()
                )
                if inferred_tenant_id:
                    subject.tenant_id = inferred_tenant_id
                    updates.append("tenant")

            subject.save(update_fields=updates)
            continue

        tenant = get_tenant(subject.tenant_id) if subject.tenant_id else None
        if tenant is None and subject.teacher_id:
            teacher_tenant_id = (
                User.objects.filter(id=subject.teacher_id)
                .values_list("tenant_id", flat=True)
                .first()
            )
            if teacher_tenant_id:
                tenant = get_tenant(teacher_tenant_id)

        if tenant is None:
            tenant = get_legacy_tenant()

        fallback_course = get_or_create_fallback_course(tenant)
        updates = ["course"]
        subject.course_id = fallback_course.id

        if subject.tenant_id is None:
            subject.tenant_id = tenant.id
            updates.append("tenant")

        subject.save(update_fields=updates)


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0034_course_school_year"),
    ]

    operations = [
        migrations.AddField(
            model_name="subject",
            name="course",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="subjects",
                to="courses.course",
            ),
        ),
        migrations.RunPython(backfill_subject_course, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="subject",
            name="course",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="subjects",
                to="courses.course",
            ),
        ),
    ]
