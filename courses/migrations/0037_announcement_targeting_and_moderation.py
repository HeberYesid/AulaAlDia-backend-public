from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0036_enforce_tenant_cascade_core_models"),
    ]

    operations = [
        migrations.AddField(
            model_name="announcement",
            name="published_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="published_announcements",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="announcement",
            name="target_roles",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="announcement",
            name="target_scope",
            field=models.CharField(
                choices=[
                    ("ALL", "Toda la institución"),
                    ("ROLES", "Por roles"),
                    ("COURSES", "Por cursos"),
                ],
                default="ALL",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="announcement",
            name="target_courses",
            field=models.ManyToManyField(
                blank=True,
                related_name="announcements",
                to="courses.course",
            ),
        ),
    ]
