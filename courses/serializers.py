from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import serializers
from accounts.tenant_context import resolve_active_tenant

from .models import (
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    CalendarEvent,
    Observation,
    Absence,
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
)
from notifications.models import Notification
from .validators import validate_file_content

User = get_user_model()


class SimpleUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role"]


class SubjectSerializer(serializers.ModelSerializer):
    teacher = SimpleUserSerializer(read_only=True)
    enrollments_count = serializers.SerializerMethodField()

    class Meta:
        model = Subject
        fields = ["id", "name", "code", "teacher", "created_at", "enrollments_count"]
        read_only_fields = ["teacher", "created_at", "enrollments_count"]

    def get_enrollments_count(self, obj):
        """Return the number of students enrolled in this subject"""
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user and getattr(user, "role", None) == "TUTOR":
            return obj.enrollments.filter(student__tutor=user).count()
        return obj.enrollments.count()

    def create(self, validated_data):
        request = self.context["request"]
        active_tenant = resolve_active_tenant(request, request.user)
        if active_tenant and active_tenant.is_subject_limit_reached():
            raise serializers.ValidationError(
                {"detail": "Este tenant alcanzó el límite de materias de su plan."}
            )
        validated_data["teacher"] = request.user
        validated_data["tenant"] = active_tenant
        return super().create(validated_data)


class EnrollmentSerializer(serializers.ModelSerializer):
    student = SimpleUserSerializer(read_only=True)
    student_email = serializers.EmailField(write_only=True, required=True)

    class Meta:
        model = Enrollment
        fields = [
            "id",
            "subject",
            "student",
            "student_email",
            "manual_final_grade",
            "created_at",
        ]
        read_only_fields = ["student", "created_at", "subject"]

    def validate_student_email(self, value):
        """Validate and clean email"""
        if not value:
            raise serializers.ValidationError("El email es requerido.")
        return value.lower().strip()

    def validate(self, attrs):
        # Get subject from context (set by the view)
        subject = self.context.get("subject")
        if subject is None:
            raise serializers.ValidationError(
                {"detail": "Materia (subject) no encontrada en el contexto."}
            )

        # Check permissions
        request = self.context.get("request")
        if not request or not request.user:
            raise serializers.ValidationError({"detail": "Usuario no autenticado."})

        user_role = getattr(request.user, "role", None)
        if user_role not in ["ADMIN", "TEACHER"]:
            raise serializers.ValidationError(
                {
                    "detail": "No tienes permisos para inscribir estudiantes. Solo profesores y administradores pueden hacerlo."
                }
            )

        if user_role == "TEACHER" and subject.teacher_id != request.user.id:
            raise serializers.ValidationError(
                {
                    "detail": "Solo el profesor dueño de la materia puede inscribir estudiantes."
                }
            )

        # Store subject in attrs for create method
        attrs["subject"] = subject
        return attrs

    def create(self, validated_data):
        email = validated_data.pop("student_email")
        subject = validated_data["subject"]
        tenant = subject.tenant

        # Get or create student user
        student, created = User.objects.get_or_create(
            email=email,
            defaults={
                "username": email,
                "role": "STUDENT",
                "is_active": True,
            },
        )

        # If student has no usable password, set one
        if not student.has_usable_password():
            student.set_unusable_password()
            student.save(update_fields=["password"])

        if (
            tenant
            and not Enrollment.objects.filter(tenant=tenant, student=student).exists()
        ):
            if tenant.is_student_limit_reached():
                raise serializers.ValidationError(
                    {
                        "detail": "Este tenant alcanzó el límite de estudiantes activos de su plan."
                    }
                )

        # Create enrollment (or get if already exists)
        enrollment, was_created = Enrollment.objects.get_or_create(
            subject=subject,
            student=student,
            defaults={"tenant": tenant},
        )

        if not was_created:
            raise serializers.ValidationError(
                {"detail": f"El estudiante {email} ya está inscrito en esta materia."}
            )

        return enrollment


class ExerciseSerializer(serializers.ModelSerializer):
    deadline_status = serializers.SerializerMethodField()
    days_until_deadline = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField()
    has_attachment = serializers.SerializerMethodField()
    attachment_download_url = serializers.SerializerMethodField()

    class Meta:
        model = Exercise
        fields = [
            "id",
            "subject",
            "academic_period",
            "name",
            "order",
            "deadline",
            "description",
            "attachment",
            "has_attachment",
            "attachment_download_url",
            "deadline_status",
            "days_until_deadline",
            "is_overdue",
        ]
        extra_kwargs = {
            "attachment": {"write_only": True},
        }

    def get_deadline_status(self, obj):
        return obj.deadline_status()

    def get_days_until_deadline(self, obj):
        return obj.days_until_deadline()

    def get_is_overdue(self, obj):
        return obj.is_overdue()

    def get_has_attachment(self, obj):
        return bool(obj.attachment)

    def get_attachment_download_url(self, obj):
        if not obj.attachment:
            return None

        request = self.context.get("request")
        relative_url = reverse("exercise-download-attachment", args=[obj.id])
        if request:
            return request.build_absolute_uri(relative_url)
        return relative_url

    def create(self, validated_data):
        request = self.context.get("request")
        subject = validated_data.get("subject")
        if subject is not None:
            validated_data.setdefault("tenant", subject.tenant)
        exercise = Exercise(**validated_data)
        if request and request.user and request.user.is_authenticated:
            exercise._tenant_for_storage = resolve_active_tenant(request, request.user)
        exercise.save()
        return exercise

    def update(self, instance, validated_data):
        request = self.context.get("request")
        subject = validated_data.get("subject", instance.subject)
        if instance.tenant_id is None and subject is not None:
            validated_data.setdefault("tenant", subject.tenant)
        if request and request.user and request.user.is_authenticated:
            instance._tenant_for_storage = resolve_active_tenant(request, request.user)
        return super().update(instance, validated_data)


class StudentExerciseResultSerializer(serializers.ModelSerializer):
    student_email = serializers.EmailField(
        source="enrollment.student.email", read_only=True
    )
    student_name = serializers.SerializerMethodField()
    exercise_name = serializers.CharField(source="exercise.name", read_only=True)
    subject_id = serializers.IntegerField(
        source="enrollment.subject.id", read_only=True
    )
    has_submission_file = serializers.SerializerMethodField()
    submission_download_url = serializers.SerializerMethodField()

    class Meta:
        model = StudentExerciseResult
        fields = [
            "id",
            "enrollment",
            "exercise",
            "status",
            "score",
            "submission_file",
            "has_submission_file",
            "submission_download_url",
            "submission_text",
            "comment",
            "student_email",
            "student_name",
            "exercise_name",
            "subject_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at", "enrollment", "exercise"]
        extra_kwargs = {
            "submission_file": {"write_only": True},
        }

    def get_student_name(self, obj):
        return f"{obj.enrollment.student.first_name} {obj.enrollment.student.last_name}".strip()

    def get_has_submission_file(self, obj):
        return bool(obj.submission_file)

    def get_submission_download_url(self, obj):
        if not obj.submission_file:
            return None

        request = self.context.get("request")
        relative_url = reverse("result-download-submission", args=[obj.id])
        if request:
            return request.build_absolute_uri(relative_url)
        return relative_url

    def validate_submission_file(self, value):
        if value:
            # Lista de extensiones permitidas comunes para tareas académicas
            allowed = [
                "pdf",
                "zip",
                "rar",
                "tar",
                "gz",
                "doc",
                "docx",
                "xls",
                "xlsx",
                "ppt",
                "pptx",
                "jpg",
                "jpeg",
                "png",
                "txt",
                "py",
                "js",
                "html",
                "css",
                "java",
                "c",
                "cpp",
            ]
            validate_file_content(value, allowed_types=allowed)
        return value


class CSVUploadSerializer(serializers.Serializer):
    file = serializers.FileField()

    def validate_file(self, value):
        validate_file_content(value, allowed_types=["csv"])
        return value


class EnrollmentStatsSerializer(serializers.Serializer):
    enrollment_id = serializers.IntegerField()
    student_email = serializers.EmailField()
    total_exercises = serializers.IntegerField()
    graded_count = serializers.IntegerField()
    submitted_count = serializers.IntegerField()
    average_score = serializers.FloatField()
    grade = serializers.FloatField()
    has_manual_grade = serializers.BooleanField()


class SubjectDashboardSerializer(serializers.Serializer):
    subject_id = serializers.IntegerField()
    subject_code = serializers.CharField()
    subject_name = serializers.CharField()
    total_exercises = serializers.IntegerField()
    enrollments = EnrollmentStatsSerializer(many=True)
    aggregates = serializers.DictField(child=serializers.FloatField(), allow_empty=True)


class NotificationSerializer(serializers.ModelSerializer):
    time_ago = serializers.SerializerMethodField()
    notification_type = serializers.SerializerMethodField()
    link = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id",
            "notification_type",
            "title",
            "message",
            "is_read",
            "link",
            "created_at",
            "time_ago",
        ]
        read_only_fields = ["created_at", "notification_type", "link"]

    def get_time_ago(self, obj):
        """Return human-readable time difference"""
        from django.utils import timezone
        from datetime import timedelta

        now = timezone.now()
        diff = now - obj.created_at

        if diff < timedelta(minutes=1):
            return "Hace un momento"
        elif diff < timedelta(hours=1):
            minutes = int(diff.total_seconds() / 60)
            return f"Hace {minutes} minuto{'s' if minutes > 1 else ''}"
        elif diff < timedelta(days=1):
            hours = int(diff.total_seconds() / 3600)
            return f"Hace {hours} hora{'s' if hours > 1 else ''}"
        elif diff < timedelta(days=7):
            days = diff.days
            return f"Hace {days} día{'s' if days > 1 else ''}"
        else:
            return obj.created_at.strftime("%d/%m/%Y %H:%M")

    def get_notification_type(self, obj):
        value = getattr(obj, "type", None)
        if value is None:
            value = getattr(obj, "notification_type", None)
        return str(value) if value is not None else None

    def get_link(self, obj):
        value = getattr(obj, "link_url", None)
        if value is None:
            value = getattr(obj, "link", None)
        return value


class CalendarEventSerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(source="subject.name", read_only=True)

    class Meta:
        model = CalendarEvent
        fields = [
            "id",
            "subject",
            "subject_name",
            "title",
            "description",
            "start_time",
            "end_time",
            "event_type",
            "created_at",
        ]
        read_only_fields = ["created_at"]


class ObservationSerializer(serializers.ModelSerializer):
    teacher_name = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    student_email = serializers.EmailField(write_only=True, required=True)
    student_email_display = serializers.EmailField(
        source="student.email", read_only=True
    )
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    category_display = serializers.CharField(
        source="get_category_display", read_only=True
    )

    class Meta:
        model = Observation
        fields = [
            "id",
            "teacher",
            "teacher_name",
            "student",
            "student_name",
            "student_email",
            "student_email_display",
            "subject",
            "subject_name",
            "category",
            "category_display",
            "title",
            "description",
            "created_at",
        ]
        read_only_fields = ["teacher", "student", "created_at"]

    def get_teacher_name(self, obj):
        return f"{obj.teacher.first_name} {obj.teacher.last_name}".strip()

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}".strip()

    def validate_student_email(self, value):
        """Validate that the email belongs to an existing student"""
        email = value.lower().strip()
        try:
            student = User.objects.get(email=email)
        except User.DoesNotExist:
            raise serializers.ValidationError(
                f"No se encontr\u00f3 ning\u00fan usuario con el email {email}."
            )
        if student.role != "STUDENT":
            raise serializers.ValidationError(
                f"El usuario {email} no es un estudiante."
            )
        return email

    def validate_subject(self, value):
        """If a subject is provided, validate it exists"""
        if value is None:
            return value
        request = self.context.get("request")
        user = request.user if request else None
        if user and user.role == "TEACHER" and value.teacher_id != user.id:
            raise serializers.ValidationError(
                "Solo puedes crear observaciones en materias que te pertenecen."
            )
        return value

    def create(self, validated_data):
        email = validated_data.pop("student_email")
        student = User.objects.get(email=email)
        request = self.context["request"]
        subject = validated_data.get("subject")
        validated_data["teacher"] = request.user
        validated_data["student"] = student
        if subject is not None:
            validated_data["tenant"] = subject.tenant
        return super().create(validated_data)


class AbsenceSerializer(serializers.ModelSerializer):
    """Serializer for student absences."""

    student_email = serializers.EmailField(write_only=True, required=True)
    student_email_display = serializers.EmailField(
        source="enrollment.student.email", read_only=True
    )
    student_name = serializers.SerializerMethodField()
    subject_id = serializers.IntegerField(write_only=True, required=True)
    subject_name = serializers.CharField(
        source="enrollment.subject.name", read_only=True
    )
    subject_code = serializers.CharField(
        source="enrollment.subject.code", read_only=True
    )
    recorded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Absence
        fields = [
            "id",
            "enrollment",
            "student_email",
            "student_email_display",
            "student_name",
            "subject_id",
            "subject_name",
            "subject_code",
            "date",
            "justified",
            "reason",
            "recorded_by",
            "recorded_by_name",
            "created_at",
        ]
        read_only_fields = ["enrollment", "recorded_by", "created_at"]

    def get_student_name(self, obj):
        student = obj.enrollment.student
        return f"{student.first_name} {student.last_name}".strip()

    def get_recorded_by_name(self, obj):
        if not obj.recorded_by:
            return ""
        return f"{obj.recorded_by.first_name} {obj.recorded_by.last_name}".strip()

    def validate_student_email(self, value):
        email = value.lower().strip()
        try:
            student = User.objects.get(email=email)
        except User.DoesNotExist:
            raise serializers.ValidationError(
                f"No se encontr\u00f3 ning\u00fan usuario con el email {email}."
            )
        if student.role != "STUDENT":
            raise serializers.ValidationError(
                f"El usuario {email} no es un estudiante."
            )
        return email

    def validate(self, attrs):
        email = attrs.get("student_email")
        subject_id = attrs.get("subject_id")
        date = attrs.get("date")

        if email and subject_id:
            student = User.objects.get(email=email)
            try:
                enrollment = Enrollment.objects.get(
                    student=student, subject_id=subject_id
                )
            except Enrollment.DoesNotExist:
                raise serializers.ValidationError(
                    {"detail": "El estudiante no est\u00e1 inscrito en esa materia."}
                )

            # Check teacher owns the subject
            request = self.context.get("request")
            user = request.user if request else None
            if (
                user
                and user.role == "TEACHER"
                and enrollment.subject.teacher_id != user.id
            ):
                raise serializers.ValidationError(
                    {
                        "detail": "Solo puedes registrar faltas en materias que te pertenecen."
                    }
                )

            # Check for duplicate
            if (
                date
                and Absence.objects.filter(enrollment=enrollment, date=date).exists()
            ):
                if not self.instance:  # Only check on create, not update
                    raise serializers.ValidationError(
                        {
                            "detail": f"Ya existe una falta registrada para este estudiante en la fecha {date}."
                        }
                    )

            attrs["_enrollment"] = enrollment

        return attrs

    def create(self, validated_data):
        validated_data.pop("student_email")
        validated_data.pop("subject_id")
        enrollment = validated_data.pop("_enrollment")
        request = self.context["request"]
        validated_data["enrollment"] = enrollment
        validated_data["tenant"] = enrollment.tenant
        validated_data["recorded_by"] = request.user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # Only allow updating justified + reason fields
        validated_data.pop("student_email", None)
        validated_data.pop("subject_id", None)
        validated_data.pop("_enrollment", None)
        return super().update(instance, validated_data)


# ---------------------------------------------------------------------------
# Academic Period & Bulletin serializers
# ---------------------------------------------------------------------------


class AcademicPeriodSerializer(serializers.ModelSerializer):
    label = serializers.SerializerMethodField()

    class Meta:
        model = AcademicPeriod
        fields = [
            "id",
            "year",
            "period_number",
            "is_closed",
            "closed_at",
            "created_by",
            "created_at",
            "label",
        ]
        read_only_fields = ["is_closed", "closed_at", "created_by", "created_at"]

    def get_label(self, obj):
        return str(obj)

    def create(self, validated_data):
        request = self.context.get("request")
        if request and request.user:
            validated_data["created_by"] = request.user
        return super().create(validated_data)


class BulletinEntrySerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(
        source="enrollment.subject.name", read_only=True
    )
    subject_code = serializers.CharField(
        source="enrollment.subject.code", read_only=True
    )
    student_email = serializers.EmailField(
        source="enrollment.student.email", read_only=True
    )

    class Meta:
        model = BulletinEntry
        fields = [
            "id",
            "enrollment",
            "subject_name",
            "subject_code",
            "student_email",
            "grade",
            "average_score",
            "graded_count",
            "submitted_count",
            "total_exercises",
            "observations_summary",
            "absence_count",
            "unjustified_absence_count",
        ]
        read_only_fields = fields


class BulletinSerializer(serializers.ModelSerializer):
    entries = BulletinEntrySerializer(many=True, read_only=True)
    period_label = serializers.SerializerMethodField()
    year = serializers.IntegerField(source="academic_period.year", read_only=True)
    period_number = serializers.IntegerField(
        source="academic_period.period_number", read_only=True
    )
    average_grade = serializers.SerializerMethodField()
    student_email = serializers.EmailField(source="student.email", read_only=True)
    student_name = serializers.SerializerMethodField()

    class Meta:
        model = Bulletin
        fields = [
            "id",
            "student",
            "student_email",
            "student_name",
            "academic_period",
            "period_label",
            "year",
            "period_number",
            "average_grade",
            "created_at",
            "entries",
        ]
        read_only_fields = fields

    def get_period_label(self, obj):
        return str(obj.academic_period)

    def get_average_grade(self, obj):
        return obj.average_grade()

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}".strip()


class BulletinListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for bulletin list view (no nested entries)."""

    period_label = serializers.SerializerMethodField()
    year = serializers.IntegerField(source="academic_period.year", read_only=True)
    period_number = serializers.IntegerField(
        source="academic_period.period_number", read_only=True
    )
    average_grade = serializers.SerializerMethodField()
    total_subjects = serializers.SerializerMethodField()

    class Meta:
        model = Bulletin
        fields = [
            "id",
            "academic_period",
            "period_label",
            "year",
            "period_number",
            "average_grade",
            "total_subjects",
            "created_at",
        ]
        read_only_fields = fields

    def get_period_label(self, obj):
        return str(obj.academic_period)

    def get_average_grade(self, obj):
        return obj.average_grade()

    def get_total_subjects(self, obj):
        return obj.entries.count()
