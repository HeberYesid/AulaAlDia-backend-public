from django.contrib.auth import get_user_model
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers
from accounts.tenant_context import resolve_active_tenant
from accounts.utils import ALLOWED_SUBMISSION_FILE_TYPES

from .models import (
    SchoolYear,
    AcademicPeriod,
    AcademicSettings,
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Observation,
    Bulletin,
    BulletinEntry,
    Absence,
    TeacherEvaluation,
    TeacherEvaluationQuestion,
    TeacherEvaluationExtraResponse,
    ensure_default_teacher_evaluation_questions,
    TeacherAttendanceShift,
    CalendarEvent,
    Announcement,
    ScheduleSlot,
    validate_grade_value_for_tenant,
)
from .models_curriculum import Course, CourseSubject
from .services_bulletins_official import (
    can_download_official_pdf,
    financial_hold_message_for_state,
    get_financial_hold_message,
)
from .services_schedules import (
    AcademicPeriodRequired,
    InvalidTimeRange,
    validate_schedule_conflicts,
)

from notifications.models import Notification
from .validators import (
    build_subject_name_conflict_message,
    clean_subject_name,
    find_similar_subject_name,
    normalize_subject_name,
    validate_file_content,
)
from .news_utils import normalize_target_roles, validate_target_scope_payload

User = get_user_model()


def _coerce_boolean_value(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "on"}
    return bool(value)


class TargetScopeSerializerMixin:
    target_roles = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_empty=True,
    )
    target_courses = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Course.objects.all(),
        required=False,
    )

    def validate_target_roles(self, value):
        return normalize_target_roles(value)

    def _apply_target_scope_validation(self, attrs, *, default_scope):
        request = self.context.get("request")
        active_tenant = resolve_active_tenant(request, request.user) if request else None
        scope = attrs.get("target_scope", getattr(self.instance, "target_scope", default_scope))
        target_roles = attrs.get("target_roles") if "target_roles" in attrs else None
        target_courses = attrs.get("target_courses") if "target_courses" in attrs else None
        existing_target_roles = getattr(self.instance, "target_roles", None)
        existing_target_courses = (
            list(self.instance.target_courses.all()) if self.instance else None
        )

        normalized_scope, normalized_roles, validated_courses = validate_target_scope_payload(
            scope=scope,
            target_roles=target_roles,
            target_courses=target_courses,
            existing_target_roles=existing_target_roles,
            existing_target_courses=existing_target_courses,
            active_tenant=active_tenant,
        )
        attrs["target_scope"] = normalized_scope
        attrs["target_roles"] = normalized_roles
        attrs["_validated_target_courses"] = validated_courses
        return attrs

    def _pop_target_courses(self, validated_data):
        target_courses = validated_data.pop("_validated_target_courses", None)
        validated_data.pop("target_courses", None)
        return list(target_courses or [])


class SimpleUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role"]


class SubjectSerializer(serializers.ModelSerializer):
    teacher = SimpleUserSerializer(read_only=True)
    teacher_id = serializers.PrimaryKeyRelatedField(
        source="teacher",
        queryset=User.objects.filter(role=User.Roles.TEACHER),
        write_only=True,
        required=True,
    )
    course_id = serializers.PrimaryKeyRelatedField(
        source="course",
        queryset=Course.objects.all(),
        write_only=True,
        required=True,
    )
    course = serializers.SerializerMethodField()
    enrollments_count = serializers.SerializerMethodField()
    # Compatibilidad temporal: Exponer el contexto de malla y curso si están vinculados.
    course_context = serializers.SerializerMethodField()

    class Meta:
        model = Subject
        fields = [
            "id",
            "name",
            "code",
            "teacher",
            "teacher_id",
            "course",
            "course_id",
            "created_at",
            "enrollments_count",
            "course_context",
        ]
        read_only_fields = [
            "code",
            "teacher",
            "course",
            "created_at",
            "enrollments_count",
            "course_context",
        ]

    def get_course(self, obj):
        course = getattr(obj, "course", None)
        if not course:
            return None

        school_year = getattr(course, "school_year", None)
        grade_level = getattr(course, "grade_level", None)
        section = getattr(course, "section", None)

        return {
            "id": course.id,
            "display_name": course.display_name,
            "grade_level_id": grade_level.id if grade_level else None,
            "grade_level": grade_level.name if grade_level else None,
            "section_id": section.id if section else None,
            "section": section.name if section else None,
            "school_year_id": school_year.id if school_year else None,
            "school_year_label": school_year.label if school_year else None,
        }

    def validate(self, attrs):
        request = self.context.get("request")
        teacher = attrs.get("teacher", getattr(self.instance, "teacher", None))
        course = attrs.get("course", getattr(self.instance, "course", None))

        if course is None:
            raise serializers.ValidationError({"course_id": "Este campo es obligatorio."})

        if request and request.user:
            active_tenant = resolve_active_tenant(request, request.user)

            if active_tenant and getattr(course, "tenant_id", None) != active_tenant.id:
                raise serializers.ValidationError(
                    {
                        "course_id": "El curso debe pertenecer a la institución activa para crear la materia."
                    }
                )

            if active_tenant:
                active_school_year = (
                    SchoolYear.objects.filter(tenant=active_tenant, is_active=True)
                    .order_by("-start_date")
                    .first()
                )
                if (
                    active_school_year
                    and getattr(course, "school_year_id", None) != active_school_year.id
                ):
                    raise serializers.ValidationError(
                        {
                            "course_id": (
                                "La materia debe vincularse a un curso del año escolar activo."
                            )
                        }
                    )

            if (
                teacher is not None
                and getattr(teacher, "tenant_id", None) is not None
                and getattr(course, "tenant_id", None) is not None
                and teacher.tenant_id != course.tenant_id
            ):
                raise serializers.ValidationError(
                    {
                        "teacher_id": (
                            "El docente y el curso deben pertenecer a la misma institución."
                        )
                    }
                )

        # teacher_id is only required on create; updates should not reassign teacher.
        if self.instance:
            return attrs

        if teacher is None:
            raise serializers.ValidationError({"teacher_id": "Este campo es obligatorio."})

        active_tenant = resolve_active_tenant(request, request.user)
        if active_tenant and getattr(teacher, "tenant_id", None) != active_tenant.id:
            raise serializers.ValidationError(
                {
                    "teacher_id": "El docente debe pertenecer a la institución activa para crear la materia."
                }
            )

        return attrs

    def get_course_context(self, obj):
        """Retorna información enriquecida del curso asociado a la materia."""
        course = getattr(obj, "course", None)
        if not course:
            return None

        return {
            "course_id": course.id if course else None,
            "course_name": course.display_name if course else None,
            "grade_level": course.grade_level.name if course and course.grade_level else None,
            "section": course.section.name if course and course.section else None,
            "curriculum_subject_id": None,
            "curriculum_id": None,
            "curriculum_name": None,
        }

    def get_enrollments_count(self, obj):
        """Return the number of students enrolled in this subject"""
        annotated_count = getattr(obj, "enrollments_count", None)
        if annotated_count is not None:
            return annotated_count

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user and getattr(user, "role", None) == "TUTOR":
            return obj.enrollments.filter(student__tutor=user).count()
        return obj.enrollments.count()

    def validate_name(self, value):
        cleaned_name = clean_subject_name(value)
        if not cleaned_name:
            raise serializers.ValidationError("Este campo no puede estar en blanco.")

        current_name = getattr(self.instance, "name", "")
        if self.instance and normalize_subject_name(current_name) == normalize_subject_name(
            cleaned_name
        ):
            return cleaned_name

        request = self.context.get("request")
        tenant = getattr(self.instance, "tenant", None)
        course = getattr(self.instance, "course", None)
        course = self.initial_data.get("course_id", course)
        if request and request.user:
            tenant = resolve_active_tenant(request, request.user)

        conflicting_name = find_similar_subject_name(
            cleaned_name,
            tenant,
            exclude_pk=getattr(self.instance, "pk", None),
            course=course,
        )
        if conflicting_name:
            raise serializers.ValidationError(build_subject_name_conflict_message(conflicting_name))

        return cleaned_name

    def create(self, validated_data):
        request = self.context["request"]
        active_tenant = resolve_active_tenant(request, request.user)
        if active_tenant and active_tenant.is_subject_limit_reached():
            raise serializers.ValidationError(
                {"detail": "Esta institución alcanzó el límite de materias de su plan."}
            )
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
            "course_subject",
            "student",
            "student_email",
            "manual_final_grade",
            "created_at",
        ]
        read_only_fields = ["student", "created_at", "subject", "course_subject"]

    def validate_student_email(self, value):
        """Validate and clean email"""
        if not value:
            raise serializers.ValidationError("El email es requerido.")
        return value.lower().strip()

    def validate(self, attrs):
        # Get subject or course_subject from context (set by the view)
        subject = self.context.get("subject")
        course_subject = self.context.get("course_subject")

        if subject is None and course_subject is None:
            raise serializers.ValidationError(
                {"detail": "Materia (subject) no encontrada en el contexto."}
            )

        # Check permissions
        request = self.context.get("request")
        if not request or not request.user:
            raise serializers.ValidationError({"detail": "Usuario no autenticado."})

        user_role = getattr(request.user, "role", None)
        if user_role == "ADMIN":
            pass
        elif user_role == "TEACHER":
            if subject is not None and getattr(subject, "teacher_id", None) != request.user.id:
                raise serializers.ValidationError(
                    {"detail": ("Solo el docente dueño de la materia puede inscribir estudiantes.")}
                )

            if (
                course_subject is not None
                and getattr(course_subject, "teacher_id", None) != request.user.id
            ):
                raise serializers.ValidationError(
                    {"detail": ("Solo el docente dueño de la materia puede inscribir estudiantes.")}
                )
        else:
            raise serializers.ValidationError(
                {"detail": "No tienes permisos para inscribir estudiantes."}
            )

        if course_subject:
            tenant = course_subject.course.tenant
        else:
            tenant = subject.tenant

        # Store subject in attrs for create method
        if subject:
            attrs["subject"] = subject
        if course_subject:
            attrs["course_subject"] = course_subject

        manual_grade = attrs.get("manual_final_grade")
        if manual_grade is not None:
            validate_grade_value_for_tenant(manual_grade, tenant)
        return attrs

    def create(self, validated_data):
        email = validated_data.pop("student_email")
        subject = validated_data.get("subject")
        course_subject = validated_data.get("course_subject")
        tenant = course_subject.course.tenant if course_subject else subject.tenant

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

        if tenant and not Enrollment.objects.filter(tenant=tenant, student=student).exists():
            if tenant.is_student_limit_reached():
                raise serializers.ValidationError(
                    {
                        "detail": "Esta institución alcanzó el límite de estudiantes activos de su plan."
                    }
                )

        # Create enrollment (or get if already exists)
        enrollment_kwargs = {
            "student": student,
            "defaults": {"tenant": tenant},
        }
        if course_subject:
            enrollment_kwargs["course_subject"] = course_subject
        if subject:
            enrollment_kwargs["subject"] = subject

        enrollment, was_created = Enrollment.objects.get_or_create(**enrollment_kwargs)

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
    course_subject = serializers.PrimaryKeyRelatedField(
        queryset=CourseSubject.objects.all(), required=False, allow_null=True
    )
    subject = serializers.PrimaryKeyRelatedField(
        queryset=Subject.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = Exercise
        fields = [
            "id",
            "subject",
            "course_subject",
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

    def validate(self, attrs):
        subject = attrs.get("subject", getattr(self.instance, "subject", None))
        course_subject = attrs.get("course_subject", getattr(self.instance, "course_subject", None))

        # Must have exactly one of subject or course_subject
        if not subject and not course_subject:
            raise serializers.ValidationError(
                {
                    "detail": "Se requiere una materia (subject) o una materia de curso (course_subject)."
                }
            )
        if subject and course_subject:
            raise serializers.ValidationError(
                {"detail": "No se puede proporcionar subject y course_subject al mismo tiempo."}
            )

        academic_period = attrs.get(
            "academic_period", getattr(self.instance, "academic_period", None)
        )

        if academic_period is None:
            return attrs

        period_tenant_id = getattr(academic_period, "tenant_id", None)

        if subject is not None:
            subject_tenant_id = getattr(subject, "tenant_id", None)
            if subject_tenant_id != period_tenant_id:
                raise serializers.ValidationError(
                    {
                        "academic_period": (
                            "El periodo académico debe pertenecer a la misma institución de la materia."
                        )
                    }
                )

        if course_subject is not None:
            course_subject_tenant_id = getattr(course_subject, "tenant_id", None)
            if course_subject_tenant_id != period_tenant_id:
                raise serializers.ValidationError(
                    {
                        "academic_period": (
                            "El periodo académico debe pertenecer a la misma institución de la materia del curso."
                        )
                    }
                )

        if academic_period.is_grade_locked():
            raise serializers.ValidationError(
                {
                    "academic_period": (
                        "No puedes asociar ejercicios a un periodo académico bloqueado."
                    )
                }
            )

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        subject = validated_data.get("subject")
        course_subject = validated_data.get("course_subject")

        if course_subject is not None:
            validated_data.setdefault("tenant", course_subject.tenant)
        elif subject is not None:
            validated_data.setdefault("tenant", subject.tenant)

        exercise = Exercise(**validated_data)
        if request and request.user and request.user.is_authenticated:
            exercise._tenant_for_storage = resolve_active_tenant(request, request.user)
        exercise.save()
        return exercise

    def update(self, instance, validated_data):
        request = self.context.get("request")
        subject = validated_data.get("subject", instance.subject)
        course_subject = validated_data.get("course_subject", instance.course_subject)

        if instance.tenant_id is None:
            if course_subject is not None:
                validated_data.setdefault("tenant", course_subject.tenant)
            elif subject is not None:
                validated_data.setdefault("tenant", subject.tenant)

        if request and request.user and request.user.is_authenticated:
            instance._tenant_for_storage = resolve_active_tenant(request, request.user)
        return super().update(instance, validated_data)


class StudentExerciseResultSerializer(serializers.ModelSerializer):
    student_email = serializers.EmailField(source="enrollment.student.email", read_only=True)
    student_name = serializers.SerializerMethodField()
    exercise_name = serializers.CharField(source="exercise.name", read_only=True)
    subject_id = serializers.IntegerField(source="enrollment.subject.id", read_only=True)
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
            validate_file_content(value, allowed_types=ALLOWED_SUBMISSION_FILE_TYPES)
        return value

    def validate(self, attrs):
        score = attrs.get("score")
        enrollment = attrs.get("enrollment") or getattr(self.instance, "enrollment", None)
        tenant = getattr(enrollment, "tenant", None)
        if score is not None:
            validate_grade_value_for_tenant(score, tenant)
        return attrs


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


class CalendarEventSerializer(TargetScopeSerializerMixin, serializers.ModelSerializer):
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    course_subject_name = serializers.CharField(
        source="course_subject.curriculum_subject.name", read_only=True
    )
    course_subject = serializers.PrimaryKeyRelatedField(
        queryset=CourseSubject.objects.all(), required=False, allow_null=True
    )
    subject = serializers.PrimaryKeyRelatedField(
        queryset=Subject.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = CalendarEvent
        fields = [
            "id",
            "subject",
            "subject_name",
            "course_subject",
            "course_subject_name",
            "title",
            "description",
            "start_time",
            "end_time",
            "event_type",
            "target_scope",
            "target_roles",
            "target_courses",
            "created_at",
        ]
        read_only_fields = ["created_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        subject = attrs.get("subject", getattr(self.instance, "subject", None))
        course_subject = attrs.get("course_subject", getattr(self.instance, "course_subject", None))

        # Enforce that only one is provided if either is provided
        if subject and course_subject:
            raise serializers.ValidationError(
                {"detail": "No se puede proporcionar subject y course_subject al mismo tiempo."}
            )
        if subject is None and course_subject is None:
            attrs["event_type"] = CalendarEvent.EventType.OTHER

        initial_data = getattr(self, "initial_data", {}) or {}
        explicit_scope = "target_scope" in initial_data
        if (
            self.instance is None
            and not explicit_scope
            and (subject is not None or course_subject is not None)
        ):
            attrs["target_scope"] = CalendarEvent.TargetScope.COURSES

        if "target_courses" not in attrs and (
            attrs.get("target_scope") == CalendarEvent.TargetScope.COURSES
            or (
                self.instance is None
                and not explicit_scope
                and (subject is not None or course_subject is not None)
            )
        ):
            related_course = getattr(subject, "course", None) if subject is not None else None
            if related_course is None and course_subject is not None:
                related_course = getattr(course_subject, "course", None)
            if related_course is not None:
                attrs["target_courses"] = [related_course]

        return self._apply_target_scope_validation(
            attrs, default_scope=CalendarEvent.TargetScope.ALL
        )

    def create(self, validated_data):
        target_courses = self._pop_target_courses(validated_data)
        subject = validated_data.get("subject")
        course_subject = validated_data.get("course_subject")

        if course_subject is not None:
            validated_data.setdefault("tenant", course_subject.tenant)
        elif subject is not None:
            validated_data.setdefault("tenant", subject.tenant)

        event = super().create(validated_data)
        event.target_courses.set(target_courses)
        return event

    def update(self, instance, validated_data):
        target_courses = self._pop_target_courses(validated_data)
        subject = validated_data.get("subject", instance.subject)
        course_subject = validated_data.get("course_subject", instance.course_subject)

        if instance.tenant_id is None:
            if course_subject is not None:
                validated_data.setdefault("tenant", course_subject.tenant)
            elif subject is not None:
                validated_data.setdefault("tenant", subject.tenant)

        event = super().update(instance, validated_data)
        event.target_courses.set(target_courses)
        return event


class AnnouncementSerializer(TargetScopeSerializerMixin, serializers.ModelSerializer):
    published_by = SimpleUserSerializer(read_only=True)

    class Meta:
        model = Announcement
        fields = [
            "id",
            "title",
            "content",
            "target_scope",
            "target_roles",
            "target_courses",
            "published_by",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at", "published_by"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        return self._apply_target_scope_validation(
            attrs, default_scope=Announcement.TargetScope.ALL
        )

    def create(self, validated_data):
        target_courses = self._pop_target_courses(validated_data)
        announcement = super().create(validated_data)
        announcement.target_courses.set(target_courses)
        return announcement

    def update(self, instance, validated_data):
        target_courses = self._pop_target_courses(validated_data)
        announcement = super().update(instance, validated_data)
        announcement.target_courses.set(target_courses)
        return announcement


class ObservationSerializer(serializers.ModelSerializer):
    allowed_creation_categories = {
        Observation.Category.MISBEHAVIOR,
        Observation.Category.OTHER,
    }

    teacher_name = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    student_email = serializers.EmailField(write_only=True, required=True)
    student_email_display = serializers.EmailField(source="student.email", read_only=True)
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    course_subject_name = serializers.CharField(
        source="course_subject.curriculum_subject.name", read_only=True
    )
    course_subject = serializers.PrimaryKeyRelatedField(
        queryset=CourseSubject.objects.all(), required=False, allow_null=True
    )
    subject = serializers.PrimaryKeyRelatedField(
        queryset=Subject.objects.all(), required=False, allow_null=True
    )
    occurred_on = serializers.DateField(required=True)
    category_display = serializers.CharField(source="get_category_display", read_only=True)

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
            "course_subject",
            "course_subject_name",
            "category",
            "category_display",
            "occurred_on",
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
            raise serializers.ValidationError(f"El usuario {email} no es un estudiante.")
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

    def validate_course_subject(self, value):
        """If a course subject is provided, validate it exists"""
        if value is None:
            return value
        request = self.context.get("request")
        user = request.user if request else None
        if user and user.role == "TEACHER" and value.teacher_id != user.id:
            raise serializers.ValidationError(
                "Solo puedes crear observaciones en materias que te pertenecen."
            )
        return value

    def validate(self, attrs):
        subject = attrs.get("subject", getattr(self.instance, "subject", None))
        course_subject = attrs.get("course_subject", getattr(self.instance, "course_subject", None))

        # Enforce that only one is provided if either is provided
        if subject and course_subject:
            raise serializers.ValidationError(
                {"detail": "No se puede proporcionar subject y course_subject al mismo tiempo."}
            )
        return attrs

    def validate_category(self, value):
        if value not in self.allowed_creation_categories:
            raise serializers.ValidationError(
                "La categoría seleccionada no está disponible para nuevas observaciones."
            )
        return value

    def validate_occurred_on(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("La fecha de los hechos no puede estar en el futuro.")
        return value

    def create(self, validated_data):
        email = validated_data.pop("student_email")
        student = User.objects.get(email=email)
        request = self.context["request"]
        subject = validated_data.get("subject")
        course_subject = validated_data.get("course_subject")
        active_tenant = resolve_active_tenant(request, request.user)
        validated_data["teacher"] = request.user
        validated_data["student"] = student

        if course_subject is not None:
            validated_data["tenant"] = course_subject.tenant
        elif subject is not None:
            validated_data["tenant"] = subject.tenant
        else:
            validated_data["tenant"] = active_tenant

        return super().create(validated_data)


class AbsenceSerializer(serializers.ModelSerializer):
    """Serializer for student absences."""

    student_id = serializers.IntegerField(write_only=True, required=False)
    student_email = serializers.EmailField(write_only=True, required=False)
    student_email_display = serializers.EmailField(
        source="enrollment.student.email", read_only=True
    )
    student_name = serializers.SerializerMethodField()
    course_subject_id = serializers.IntegerField(write_only=True, required=False)
    course_subject_name = serializers.CharField(
        source="enrollment.course_subject.name", read_only=True
    )
    subject_id = serializers.IntegerField(write_only=True, required=False)
    subject_name = serializers.CharField(source="enrollment.subject.name", read_only=True)
    subject_code = serializers.CharField(source="enrollment.subject.code", read_only=True)
    recorded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Absence
        fields = [
            "id",
            "enrollment",
            "student_id",
            "student_email",
            "student_email_display",
            "student_name",
            "course_subject_id",
            "course_subject_name",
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

    def validate_student_id(self, value):
        try:
            student = User.objects.get(id=value)
        except User.DoesNotExist:
            raise serializers.ValidationError(f"No se encontró ningún estudiante con id {value}.")
        if student.role != "STUDENT":
            raise serializers.ValidationError(f"El usuario con id {value} no es un estudiante.")
        return value

    def validate_student_email(self, value):
        email = value.lower().strip()
        try:
            student = User.objects.get(email=email)
        except User.DoesNotExist:
            raise serializers.ValidationError(
                f"No se encontr\u00f3 ning\u00fan usuario con el email {email}."
            )
        if student.role != "STUDENT":
            raise serializers.ValidationError(f"El usuario {email} no es un estudiante.")
        return email

    def validate(self, attrs):
        student_id = attrs.get("student_id")
        email = attrs.get("student_email")
        course_subject_id = attrs.get("course_subject_id")
        subject_id = attrs.get("subject_id")
        date = attrs.get("date")

        if not student_id and not email:
            raise serializers.ValidationError(
                {"detail": "Debes seleccionar un estudiante para registrar la falta."}
            )

        if not course_subject_id and not subject_id:
            raise serializers.ValidationError(
                {"detail": "Debes especificar la asignatura (course_subject_id o subject_id)."}
            )

        if (course_subject_id or subject_id) and (student_id or email):
            if student_id:
                student = User.objects.get(id=student_id)
            else:
                student = User.objects.get(email=email)

            if course_subject_id:
                try:
                    course_subject = CourseSubject.objects.get(id=course_subject_id)
                    enrollment = Enrollment.objects.get(
                        student=student, course_subject=course_subject
                    )
                except CourseSubject.DoesNotExist:
                    raise serializers.ValidationError(
                        {"detail": f"La asignatura con id {course_subject_id} no existe."}
                    )
                except Enrollment.DoesNotExist:
                    raise serializers.ValidationError(
                        {
                            "detail": "El estudiante seleccionado no est\u00e1 inscrito en esta asignatura."
                        }
                    )
            else:
                try:
                    subject = Subject.objects.get(id=subject_id)
                    enrollment = Enrollment.objects.get(student=student, subject=subject)
                except Subject.DoesNotExist:
                    raise serializers.ValidationError(
                        {"detail": f"La asignatura con id {subject_id} no existe."}
                    )
                except Enrollment.DoesNotExist:
                    raise serializers.ValidationError(
                        {
                            "detail": "El estudiante seleccionado no est\u00e1 inscrito en esta asignatura."
                        }
                    )

            # Check teacher owns the subject
            request = self.context.get("request")
            user = request.user if request else None
            if user and user.role == "TEACHER":
                if course_subject_id and enrollment.course_subject.teacher_id != user.id:
                    raise serializers.ValidationError(
                        {"detail": "Solo puedes registrar faltas en materias que te pertenecen."}
                    )
                elif subject_id and enrollment.subject.teacher_id != user.id:
                    raise serializers.ValidationError(
                        {"detail": "Solo puedes registrar faltas en materias que te pertenecen."}
                    )

            # Check for duplicate
            if date and Absence.objects.filter(enrollment=enrollment, date=date).exists():
                if not self.instance:  # Only check on create, not update
                    raise serializers.ValidationError(
                        {
                            "detail": f"Ya existe una falta registrada para este estudiante en la fecha {date}."
                        }
                    )

            attrs["_enrollment"] = enrollment

        return attrs

    def create(self, validated_data):
        _enrollment = validated_data.pop("_enrollment", None)
        student_id = validated_data.pop("student_id", None)
        email = validated_data.pop("student_email", None)
        course_subject_id = validated_data.pop("course_subject_id", None)
        subject_id = validated_data.pop("subject_id", None)

        if student_id:
            student = User.objects.get(id=student_id)
        else:
            student = User.objects.get(email=email)

        course_subject = None
        subject = None

        if course_subject_id:
            course_subject = CourseSubject.objects.get(id=course_subject_id)
            enrollment = Enrollment.objects.get(student=student, course_subject=course_subject)
        else:
            subject = Subject.objects.get(id=subject_id)
            enrollment = Enrollment.objects.get(student=student, subject=subject)

        validated_data["enrollment"] = enrollment

        active_tenant = getattr(self.context["request"].user, "active_tenant", None)
        if course_subject is not None:
            validated_data["tenant"] = course_subject.tenant
        elif subject is not None:
            validated_data["tenant"] = subject.tenant
        else:
            validated_data["tenant"] = active_tenant

        return super().create(validated_data)

    def update(self, instance, validated_data):
        # Only allow updating justified + reason fields
        validated_data.pop("student_id", None)
        validated_data.pop("student_email", None)
        validated_data.pop("subject_id", None)
        validated_data.pop("_enrollment", None)
        return super().update(instance, validated_data)


class TeacherEvaluationSerializer(serializers.ModelSerializer):
    answers = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
    )
    extra_answers = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
    )
    responses = serializers.SerializerMethodField()
    enrollment_id = serializers.PrimaryKeyRelatedField(
        source="enrollment",
        queryset=Enrollment.objects.select_related(
            "student",
            "subject",
            "subject__teacher",
            "course_subject",
            "course_subject__teacher",
            "course_subject__curriculum_subject",
        ),
        write_only=True,
    )
    subject_id = serializers.SerializerMethodField()
    course_subject_id = serializers.SerializerMethodField()
    subject_name = serializers.SerializerMethodField()
    subject_code = serializers.SerializerMethodField()
    teacher_id = serializers.IntegerField(source="teacher.id", read_only=True)
    teacher_name = serializers.SerializerMethodField()
    overall_score = serializers.SerializerMethodField()

    class Meta:
        model = TeacherEvaluation
        fields = [
            "id",
            "enrollment_id",
            "subject_id",
            "course_subject_id",
            "subject_name",
            "subject_code",
            "teacher_id",
            "teacher_name",
            "academic_period",
            "overall_score",
            "answers",
            "extra_answers",
            "responses",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "subject_id",
            "course_subject_id",
            "subject_name",
            "subject_code",
            "teacher_id",
            "teacher_name",
            "academic_period",
            "overall_score",
            "responses",
            "created_at",
            "updated_at",
        ]

    @staticmethod
    def _active_questions_for_tenant(active_tenant, *, created_by=None):
        if active_tenant is None:
            return TeacherEvaluationQuestion.objects.none()

        ensure_default_teacher_evaluation_questions(active_tenant, created_by=created_by)
        return TeacherEvaluationQuestion.objects.filter(
            tenant=active_tenant,
            is_active=True,
        ).order_by("display_order", "id")

    def get_responses(self, obj):
        responses_qs = list(obj.extra_responses.all())
        responses_qs.sort(
            key=lambda response: (
                response.question.display_order,
                response.question_id,
                response.id,
            )
        )

        payload = []
        for response in responses_qs:
            question = response.question
            payload.append(
                {
                    "question_id": question.id,
                    "code": question.code,
                    "prompt": question.prompt,
                    "question_type": question.question_type,
                    "is_required": question.is_required,
                    "display_order": question.display_order,
                    "numeric_score": response.numeric_score,
                    "text_answer": response.text_answer,
                }
            )
        return payload

    def _validate_answers(self, attrs, enrollment):
        active_tenant = self.context.get("active_tenant")
        request = self.context.get("request")
        created_by = getattr(request, "user", None)
        raw_answers = attrs.pop("answers", None)
        legacy_answers = attrs.pop("extra_answers", None)
        if raw_answers is None:
            raw_answers = legacy_answers if legacy_answers is not None else []
        raw_answers = raw_answers or []

        active_questions = list(
            self._active_questions_for_tenant(active_tenant, created_by=created_by)
        )
        if not active_questions:
            if raw_answers:
                raise serializers.ValidationError(
                    {"answers": "No hay preguntas activas para responder en este momento."}
                )

            attrs["_validated_answers"] = []
            return

        if not isinstance(raw_answers, list):
            raise serializers.ValidationError(
                {"answers": "Este campo debe ser una lista de respuestas."}
            )

        question_by_id = {question.id: question for question in active_questions}
        answers_by_question_id = {}

        for index, item in enumerate(raw_answers):
            if not isinstance(item, dict):
                raise serializers.ValidationError(
                    {"answers": (f"La respuesta en la posición {index + 1} debe ser un objeto.")}
                )

            question_id = item.get("question_id")
            if question_id is None:
                raise serializers.ValidationError(
                    {
                        "answers": (
                            f"La respuesta en la posición {index + 1} debe incluir question_id."
                        )
                    }
                )

            try:
                question_id = int(question_id)
            except (TypeError, ValueError):
                raise serializers.ValidationError(
                    {"answers": (f"question_id inválido en la posición {index + 1}.")}
                )

            question = question_by_id.get(question_id)
            if question is None:
                raise serializers.ValidationError(
                    {"answers": ("Incluiste una pregunta que no está activa para la institución.")}
                )

            if question_id in answers_by_question_id:
                raise serializers.ValidationError(
                    {"answers": ("No puedes enviar más de una respuesta para la misma pregunta.")}
                )

            numeric_score = item.get("numeric_score")
            text_answer = (item.get("text_answer") or "").strip()

            if question.question_type == TeacherEvaluationQuestion.QuestionType.SCALE_1_5:
                if numeric_score in (None, ""):
                    if question.is_required:
                        raise serializers.ValidationError(
                            {
                                "answers": (
                                    f"La pregunta '{question.prompt}' requiere un valor numérico."
                                )
                            }
                        )
                    normalized = {
                        "question": question,
                        "numeric_score": None,
                        "text_answer": "",
                    }
                    answers_by_question_id[question_id] = normalized
                    continue
                try:
                    numeric_score = int(numeric_score)
                except (TypeError, ValueError):
                    raise serializers.ValidationError(
                        {
                            "answers": (
                                f"La pregunta '{question.prompt}' requiere un número entre 1 y 5."
                            )
                        }
                    )
                if numeric_score < 1 or numeric_score > 5:
                    raise serializers.ValidationError(
                        {
                            "answers": (
                                f"La pregunta '{question.prompt}' requiere un número entre 1 y 5."
                            )
                        }
                    )
                normalized = {
                    "question": question,
                    "numeric_score": numeric_score,
                    "text_answer": "",
                }
            else:
                if question.is_required and not text_answer:
                    raise serializers.ValidationError(
                        {"answers": (f"La pregunta '{question.prompt}' es obligatoria.")}
                    )

                if len(text_answer) > 1200:
                    raise serializers.ValidationError(
                        {
                            "answers": (
                                f"La respuesta de '{question.prompt}' no puede superar 1200 caracteres."
                            )
                        }
                    )

                normalized = {
                    "question": question,
                    "numeric_score": None,
                    "text_answer": text_answer,
                }

            answers_by_question_id[question_id] = normalized

        missing_required_questions = [
            question.prompt
            for question in active_questions
            if question.is_required and question.id not in answers_by_question_id
        ]
        if missing_required_questions:
            raise serializers.ValidationError(
                {"answers": "Debes responder todas las preguntas obligatorias activas."}
            )

        attrs["_validated_answers"] = list(answers_by_question_id.values())

    @staticmethod
    def _subject_from_enrollment(enrollment):
        if enrollment.subject_id and enrollment.subject:
            return {
                "subject_id": enrollment.subject.id,
                "course_subject_id": None,
                "subject_name": enrollment.subject.name,
                "subject_code": enrollment.subject.code,
            }

        if enrollment.course_subject_id and enrollment.course_subject:
            curriculum_subject = enrollment.course_subject.curriculum_subject
            return {
                "subject_id": None,
                "course_subject_id": enrollment.course_subject.id,
                "subject_name": (
                    curriculum_subject.name
                    if curriculum_subject is not None
                    else enrollment.course_subject.code
                ),
                "subject_code": enrollment.course_subject.code,
            }

        return {
            "subject_id": None,
            "course_subject_id": None,
            "subject_name": "Materia no disponible",
            "subject_code": "SIN_MATERIA",
        }

    @staticmethod
    def _teacher_from_enrollment(enrollment):
        if (
            enrollment.course_subject_id
            and enrollment.course_subject
            and enrollment.course_subject.teacher_id
        ):
            return enrollment.course_subject.teacher

        if enrollment.subject_id and enrollment.subject and enrollment.subject.teacher_id:
            return enrollment.subject.teacher

        return None

    @staticmethod
    def _is_enrollment_active_in_school_year(enrollment, school_year):
        if school_year is None:
            return False

        created_date = enrollment.created_at.date()
        if school_year.start_date <= created_date <= school_year.end_date:
            return True

        if (
            enrollment.course_subject_id
            and enrollment.course_subject
            and enrollment.course_subject.course
            and enrollment.course_subject.course.academic_period
        ):
            year = enrollment.course_subject.course.academic_period.year
            return school_year.start_date.year <= year <= school_year.end_date.year

        return False

    def get_subject_id(self, obj):
        return self._subject_from_enrollment(obj.enrollment)["subject_id"]

    def get_course_subject_id(self, obj):
        return self._subject_from_enrollment(obj.enrollment)["course_subject_id"]

    def get_subject_name(self, obj):
        return self._subject_from_enrollment(obj.enrollment)["subject_name"]

    def get_subject_code(self, obj):
        return self._subject_from_enrollment(obj.enrollment)["subject_code"]

    def get_teacher_name(self, obj):
        teacher = obj.teacher
        if teacher is None:
            return ""
        return f"{teacher.first_name} {teacher.last_name}".strip() or teacher.email

    def get_overall_score(self, obj):
        return obj.overall_score

    def validate(self, attrs):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None or getattr(user, "role", None) != "STUDENT":
            raise serializers.ValidationError(
                {"detail": ("Solo los estudiantes pueden registrar evaluaciones docentes.")}
            )

        enrollment = attrs.get("enrollment")
        if enrollment is None:
            raise serializers.ValidationError({"enrollment_id": "Este campo es requerido."})

        if enrollment.student_id != user.id:
            raise serializers.ValidationError(
                {"detail": ("Solo puedes evaluar materias en las que estás inscrito.")}
            )

        active_tenant = self.context.get("active_tenant")
        if active_tenant and enrollment.tenant_id != active_tenant.id:
            raise serializers.ValidationError(
                {"detail": ("La inscripción no pertenece a la institución activa.")}
            )

        active_school_year = self.context.get("active_school_year")
        if not self._is_enrollment_active_in_school_year(enrollment, active_school_year):
            raise serializers.ValidationError(
                {"detail": ("Solo puedes evaluar materias activas del año escolar vigente.")}
            )

        teacher = self._teacher_from_enrollment(enrollment)
        if teacher is None:
            raise serializers.ValidationError(
                {"detail": ("Esta materia no tiene docente asignado para ser evaluado.")}
            )

        active_period = self.context.get("active_period")
        duplicate_qs = TeacherEvaluation.objects.filter(enrollment=enrollment)
        if active_tenant is not None:
            duplicate_qs = duplicate_qs.filter(tenant=active_tenant)
        else:
            duplicate_qs = duplicate_qs.filter(tenant__isnull=True)

        if active_period is None:
            duplicate_qs = duplicate_qs.filter(academic_period__isnull=True)
        else:
            duplicate_qs = duplicate_qs.filter(academic_period=active_period)

        if duplicate_qs.exists():
            raise serializers.ValidationError(
                {
                    "detail": (
                        "Ya registraste una evaluación para esta materia en el periodo vigente."
                    )
                }
            )

        self._validate_answers(attrs, enrollment)

        attrs["_resolved_teacher"] = teacher
        return attrs

    def create(self, validated_data):
        teacher = validated_data.pop("_resolved_teacher")
        validated_answers = validated_data.pop("_validated_answers", [])
        enrollment = validated_data["enrollment"]
        active_tenant = self.context.get("active_tenant")
        active_period = self.context.get("active_period")

        validated_data["teacher"] = teacher
        validated_data["tenant"] = active_tenant or enrollment.tenant
        validated_data["academic_period"] = active_period

        evaluation = super().create(validated_data)

        if validated_answers:
            TeacherEvaluationExtraResponse.objects.bulk_create(
                [
                    TeacherEvaluationExtraResponse(
                        tenant=evaluation.tenant,
                        evaluation=evaluation,
                        question=item["question"],
                        numeric_score=item["numeric_score"],
                        text_answer=item["text_answer"],
                    )
                    for item in validated_answers
                ]
            )

        return evaluation


class TeacherEvaluationQuestionSerializer(serializers.ModelSerializer):
    class Meta:
        model = TeacherEvaluationQuestion
        fields = [
            "id",
            "code",
            "prompt",
            "help_text",
            "question_type",
            "is_required",
            "is_active",
            "display_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "code",
            "created_at",
            "updated_at",
        ]

    def validate_prompt(self, value):
        trimmed = (value or "").strip()
        if not trimmed:
            raise serializers.ValidationError("El enunciado no puede estar vacío.")
        if len(trimmed) > 240:
            raise serializers.ValidationError("El enunciado no puede superar los 240 caracteres.")
        return trimmed

    def validate_help_text(self, value):
        trimmed = (value or "").strip()
        if len(trimmed) > 500:
            raise serializers.ValidationError("La ayuda no puede superar los 500 caracteres.")
        return trimmed

    def validate_display_order(self, value):
        if value < 1:
            raise serializers.ValidationError("El orden visual debe ser mayor o igual a 1.")
        return value


class TeacherEvaluationQuestionStudentSerializer(serializers.ModelSerializer):
    class Meta:
        model = TeacherEvaluationQuestion
        fields = [
            "id",
            "code",
            "prompt",
            "help_text",
            "question_type",
            "is_required",
            "display_order",
        ]
        read_only_fields = fields


# ---------------------------------------------------------------------------
# Academic Period & Bulletin serializers
# ---------------------------------------------------------------------------


class SchoolYearSerializer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True)

    class Meta:
        model = SchoolYear
        fields = [
            "id",
            "tenant",
            "start_date",
            "end_date",
            "enrollment_open_date",
            "enrollment_close_date",
            "evaluation_type",
            "is_active",
            "created_by",
            "created_at",
            "updated_at",
            "label",
        ]
        read_only_fields = [
            "tenant",
            "created_by",
            "created_at",
            "updated_at",
            "label",
        ]

    def _resolved_tenant(self):
        request = self.context.get("request")
        if request and request.user:
            return resolve_active_tenant(request, request.user)
        if self.instance is not None:
            return self.instance.tenant
        return None

    def validate(self, attrs):
        tenant = self._resolved_tenant()
        if tenant is None:
            raise serializers.ValidationError(
                {"detail": "No hay una institución activa para gestionar años escolares."}
            )

        start_date = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end_date = attrs.get("end_date", getattr(self.instance, "end_date", None))
        enrollment_open_date = attrs.get(
            "enrollment_open_date", getattr(self.instance, "enrollment_open_date", None)
        )
        enrollment_close_date = attrs.get(
            "enrollment_close_date",
            getattr(self.instance, "enrollment_close_date", None),
        )
        is_active = attrs.get("is_active", getattr(self.instance, "is_active", False))

        if start_date and end_date and start_date > end_date:
            raise serializers.ValidationError(
                {"end_date": "La fecha fin debe ser posterior o igual a la fecha inicio."}
            )

        if (
            enrollment_open_date
            and enrollment_close_date
            and enrollment_open_date > enrollment_close_date
        ):
            raise serializers.ValidationError(
                {
                    "enrollment_close_date": (
                        "El cierre de matrícula debe ser posterior o igual a la apertura."
                    )
                }
            )

        if is_active and start_date and end_date:
            current_year = timezone.localdate().year
            if not (start_date.year <= current_year <= end_date.year):
                raise serializers.ValidationError(
                    {
                        "is_active": (
                            "Solo puedes activar un año escolar que incluya el año actual "
                            f"({current_year})."
                        )
                    }
                )

        if start_date and end_date:
            overlap_qs = SchoolYear.objects.filter(
                tenant=tenant,
                start_date__lte=end_date,
                end_date__gte=start_date,
            )
            if self.instance is not None:
                overlap_qs = overlap_qs.exclude(pk=self.instance.pk)
            if overlap_qs.exists():
                raise serializers.ValidationError(
                    {"start_date": ("El rango de fechas se solapa con otro año escolar existente.")}
                )

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        if request and request.user:
            validated_data["tenant"] = resolve_active_tenant(request, request.user)
            validated_data["created_by"] = request.user
        return super().create(validated_data)


class AcademicPeriodSerializer(serializers.ModelSerializer):
    sequence = serializers.IntegerField(required=False, min_value=1)
    label = serializers.SerializerMethodField()
    is_grade_locked = serializers.SerializerMethodField()

    class Meta:
        model = AcademicPeriod
        fields = [
            "id",
            "tenant",
            "year",
            "sequence",
            "name",
            "start_date",
            "end_date",
            "grading_deadline",
            "lock_after_deadline",
            "is_closed",
            "closed_at",
            "created_by",
            "created_at",
            "label",
            "is_grade_locked",
        ]
        read_only_fields = [
            "tenant",
            "is_closed",
            "closed_at",
            "created_by",
            "created_at",
            "is_grade_locked",
        ]

    def get_label(self, obj):
        return str(obj)

    def get_is_grade_locked(self, obj):
        return obj.is_grade_locked()

    def _resolve_next_sequence(self, tenant, year):
        max_sequence = (
            AcademicPeriod.objects.filter(tenant=tenant, year=year)
            .aggregate(max_sequence=Max("sequence"))
            .get("max_sequence")
        )
        return int(max_sequence or 0) + 1

    def validate(self, attrs):
        year = attrs.get("year", getattr(self.instance, "year", None))
        sequence = attrs.get("sequence", getattr(self.instance, "sequence", None))
        if sequence is None:
            sequence = getattr(self.instance, "sequence", None)

        if self.instance is None:
            is_closed = _coerce_boolean_value(self.initial_data.get("is_closed"), False)
        else:
            is_closed = getattr(self.instance, "is_closed", False)

        request = self.context.get("request")
        tenant = None
        if request and request.user:
            tenant = resolve_active_tenant(request, request.user)
        elif self.instance is not None:
            tenant = self.instance.tenant

        if self.instance is None:
            if tenant is None:
                raise serializers.ValidationError(
                    {
                        "detail": (
                            "Debes tener una institución activa para crear periodos académicos."
                        )
                    }
                )

            active_school_year = (
                SchoolYear.objects.filter(tenant=tenant, is_active=True)
                .order_by("-start_date")
                .first()
            )
            if active_school_year is None:
                raise serializers.ValidationError(
                    {
                        "detail": (
                            "Para crear un periodo académico, primero debes activar un año escolar."
                        )
                    }
                )

            if year is not None:
                start_year = active_school_year.start_date.year
                end_year = active_school_year.end_date.year
                if year < start_year or year > end_year:
                    raise serializers.ValidationError(
                        {
                            "year": (
                                "El año del periodo debe estar dentro del año escolar activo "
                                f"({active_school_year.label})."
                            )
                        }
                    )

        if self.instance is None and sequence is None and tenant is not None and year is not None:
            sequence = attrs["sequence"] = self._resolve_next_sequence(tenant, year)

        if year is None or sequence is None:
            return attrs

        conflict_qs = AcademicPeriod.objects.filter(
            tenant=tenant,
            year=year,
            sequence=sequence,
        )
        if self.instance is not None:
            conflict_qs = conflict_qs.exclude(pk=self.instance.pk)
        if conflict_qs.exists():
            raise serializers.ValidationError(
                {"sequence": "Ya existe un periodo con ese orden para el año seleccionado."}
            )

        if not is_closed:
            open_periods_qs = AcademicPeriod.objects.filter(
                tenant=tenant,
                is_closed=False,
            )
            if self.instance is not None:
                open_periods_qs = open_periods_qs.exclude(pk=self.instance.pk)

            if open_periods_qs.exists():
                raise serializers.ValidationError(
                    {
                        "is_closed": (
                            "Solo puede haber un periodo abierto por institución. "
                            "Cierra el periodo abierto antes de crear o editar otro."
                        )
                    }
                )
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        if request and request.user:
            validated_data["created_by"] = request.user
            validated_data["tenant"] = resolve_active_tenant(request, request.user)
        if validated_data.get("sequence") is None:
            validated_data["sequence"] = self._resolve_next_sequence(
                validated_data["tenant"],
                validated_data["year"],
            )
        is_closed = _coerce_boolean_value(self.initial_data.get("is_closed"), False)
        validated_data["is_closed"] = is_closed
        if is_closed:
            validated_data["closed_at"] = timezone.now()
        return super().create(validated_data)


class AcademicSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AcademicSettings
        fields = [
            "id",
            "period_scheme",
            "min_grade",
            "max_grade",
            "passing_grade",
            "lock_grades_after_deadline",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def create(self, validated_data):
        request = self.context.get("request")
        tenant = resolve_active_tenant(request, request.user)
        return AcademicSettings.objects.create(tenant=tenant, **validated_data)


class AcademicSettingsDetailSerializer(AcademicSettingsSerializer):
    pass


class BulletinEntrySerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(source="enrollment.subject.name", read_only=True)
    subject_code = serializers.CharField(source="enrollment.subject.code", read_only=True)
    student_email = serializers.EmailField(source="enrollment.student.email", read_only=True)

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


class _BulletinHoldContextMixin:
    def _hold_lookup(self):
        return self.context.get("financial_hold_pairs")

    def _has_active_hold(self, obj):
        hold_lookup = self._hold_lookup()
        if hold_lookup is None:
            return bool(get_financial_hold_message(student=obj.student, tenant=obj.tenant))
        return (obj.tenant_id, obj.student_id) in hold_lookup

    def _hold_message(self, obj):
        hold_lookup = self._hold_lookup()
        if hold_lookup is None:
            return get_financial_hold_message(student=obj.student, tenant=obj.tenant)
        return financial_hold_message_for_state(
            has_active_hold=(obj.tenant_id, obj.student_id) in hold_lookup
        )


class BulletinSerializer(_BulletinHoldContextMixin, serializers.ModelSerializer):
    entries = BulletinEntrySerializer(many=True, read_only=True)
    period_label = serializers.SerializerMethodField()
    year = serializers.IntegerField(source="academic_period.year", read_only=True)
    sequence = serializers.IntegerField(source="academic_period.sequence", read_only=True)
    average_grade = serializers.SerializerMethodField()
    student_email = serializers.EmailField(source="student.email", read_only=True)
    student_name = serializers.SerializerMethodField()
    official_status = serializers.CharField(read_only=True)
    teacher_comment = serializers.CharField(read_only=True)
    official_comment = serializers.CharField(read_only=True)
    approved_at = serializers.DateTimeField(read_only=True)
    approved_by = serializers.IntegerField(source="approved_by_id", read_only=True)
    issued_at = serializers.DateTimeField(read_only=True)
    issued_by = serializers.IntegerField(source="issued_by_id", read_only=True)
    can_download_official_pdf = serializers.SerializerMethodField()
    financial_hold_active = serializers.SerializerMethodField()
    financial_hold_message = serializers.SerializerMethodField()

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
            "sequence",
            "average_grade",
            "created_at",
            "official_status",
            "teacher_comment",
            "official_comment",
            "approved_at",
            "approved_by",
            "issued_at",
            "issued_by",
            "can_download_official_pdf",
            "financial_hold_active",
            "financial_hold_message",
            "entries",
        ]
        read_only_fields = fields

    def get_period_label(self, obj):
        return str(obj.academic_period)

    def get_average_grade(self, obj):
        return obj.average_grade()

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}".strip()

    def _download_policy(self, obj):
        request = self.context.get("request")
        if request is None or getattr(request, "user", None) is None:
            return False, None
        has_active_hold = self._has_active_hold(obj)
        return can_download_official_pdf(
            user=request.user,
            bulletin=obj,
            allow_admin_override=False,
            has_active_hold=has_active_hold,
        )

    def get_can_download_official_pdf(self, obj):
        allowed, _ = self._download_policy(obj)
        return allowed and bool(obj.official_pdf)

    def get_financial_hold_message(self, obj):
        _, message = self._download_policy(obj)
        return message

    def get_financial_hold_active(self, obj):
        return self._has_active_hold(obj)


class BulletinListSerializer(_BulletinHoldContextMixin, serializers.ModelSerializer):
    """Lightweight serializer for bulletin list view (no nested entries)."""

    period_label = serializers.SerializerMethodField()
    year = serializers.IntegerField(source="academic_period.year", read_only=True)
    sequence = serializers.IntegerField(source="academic_period.sequence", read_only=True)
    average_grade = serializers.SerializerMethodField()
    total_subjects = serializers.SerializerMethodField()
    official_status = serializers.CharField(read_only=True)
    can_download_official_pdf = serializers.SerializerMethodField()
    financial_hold_active = serializers.SerializerMethodField()
    financial_hold_message = serializers.SerializerMethodField()

    class Meta:
        model = Bulletin
        fields = [
            "id",
            "academic_period",
            "period_label",
            "year",
            "sequence",
            "average_grade",
            "total_subjects",
            "official_status",
            "can_download_official_pdf",
            "financial_hold_active",
            "financial_hold_message",
            "created_at",
        ]
        read_only_fields = fields

    def get_period_label(self, obj):
        return str(obj.academic_period)

    def get_average_grade(self, obj):
        return obj.average_grade()

    def get_total_subjects(self, obj):
        return obj.entries.count()

    def _download_policy(self, obj):
        request = self.context.get("request")
        if request is None or getattr(request, "user", None) is None:
            return False, None
        has_active_hold = self._has_active_hold(obj)
        return can_download_official_pdf(
            user=request.user,
            bulletin=obj,
            allow_admin_override=False,
            has_active_hold=has_active_hold,
        )

    def get_can_download_official_pdf(self, obj):
        allowed, _ = self._download_policy(obj)
        return allowed and bool(obj.official_pdf)

    def get_financial_hold_message(self, obj):
        _, message = self._download_policy(obj)
        return message

    def get_financial_hold_active(self, obj):
        return self._has_active_hold(obj)


class TutorBulletinListSerializer(BulletinListSerializer):
    student_name = serializers.SerializerMethodField()

    class Meta(BulletinListSerializer.Meta):
        fields = [*BulletinListSerializer.Meta.fields, "student_name"]
        read_only_fields = fields

    def get_student_name(self, obj) -> str:
        return obj.student.get_full_name() or obj.student.email


class AdminBulletinListSerializer(_BulletinHoldContextMixin, serializers.ModelSerializer):
    """Bulletin list serializer for institutional admin view."""

    period_label = serializers.SerializerMethodField()
    year = serializers.IntegerField(source="academic_period.year", read_only=True)
    sequence = serializers.IntegerField(source="academic_period.sequence", read_only=True)
    average_grade = serializers.SerializerMethodField()
    total_subjects = serializers.SerializerMethodField()
    student_email = serializers.EmailField(source="student.email", read_only=True)
    student_name = serializers.SerializerMethodField()
    official_status = serializers.CharField(read_only=True)
    can_download_official_pdf = serializers.SerializerMethodField()
    financial_hold_active = serializers.SerializerMethodField()
    financial_hold_message = serializers.SerializerMethodField()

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
            "sequence",
            "average_grade",
            "total_subjects",
            "official_status",
            "can_download_official_pdf",
            "financial_hold_active",
            "financial_hold_message",
            "created_at",
        ]
        read_only_fields = fields

    def get_period_label(self, obj):
        return str(obj.academic_period)

    def get_average_grade(self, obj):
        return obj.average_grade()

    def get_total_subjects(self, obj):
        return obj.entries.count()

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}".strip()

    def get_can_download_official_pdf(self, obj):
        return bool(obj.official_pdf and obj.official_status == Bulletin.OfficialStatus.ISSUED)

    def get_financial_hold_active(self, obj):
        return self._has_active_hold(obj)

    def get_financial_hold_message(self, obj):
        return self._hold_message(obj)


class TeacherAttendanceTeacherSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "full_name"]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip() or obj.email


class TeacherAttendanceShiftSerializer(serializers.ModelSerializer):
    teacher = TeacherAttendanceTeacherSerializer(read_only=True)
    status = serializers.SerializerMethodField()
    tenant = serializers.UUIDField(source="tenant.public_id", read_only=True)

    class Meta:
        model = TeacherAttendanceShift
        fields = [
            "id",
            "tenant",
            "teacher",
            "working_date",
            "check_in_at",
            "check_out_at",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_status(self, obj):
        return "open" if obj.check_out_at is None else "closed"


class TeacherAttendanceCurrentSerializer(serializers.Serializer):
    has_open_shift = serializers.BooleanField()
    shift = TeacherAttendanceShiftSerializer(allow_null=True)
    has_marked_today = serializers.BooleanField()
    today_shift = TeacherAttendanceShiftSerializer(allow_null=True)


class TeacherAttendanceActionResponseSerializer(serializers.Serializer):
    result = serializers.CharField()
    shift = TeacherAttendanceShiftSerializer(allow_null=True)
    idempotent = serializers.BooleanField(required=False)


class TeacherAttendanceAdminFilterSerializer(serializers.Serializer):
    teacher_id = serializers.IntegerField(required=False)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)
    status = serializers.ChoiceField(choices=["open", "closed"], required=False)
    order = serializers.ChoiceField(choices=["asc", "desc"], required=False, default="desc")

    def validate(self, attrs):
        date_from = attrs.get("date_from")
        date_to = attrs.get("date_to")
        if date_from and date_to and date_from > date_to:
            raise serializers.ValidationError(
                {"date_to": "La fecha final debe ser mayor o igual a la fecha inicial."}
            )
        return attrs


class ScheduleSlotSerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    teacher_id = serializers.IntegerField(source="subject.teacher_id", read_only=True)
    teacher_name = serializers.SerializerMethodField()
    academic_period_label = serializers.SerializerMethodField()

    class Meta:
        model = ScheduleSlot
        fields = [
            "id",
            "tenant",
            "subject",
            "subject_name",
            "subject_code",
            "teacher_id",
            "teacher_name",
            "academic_period",
            "academic_period_label",
            "day_of_week",
            "start_time",
            "end_time",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            "academic_period": {"required": False},
        }
        read_only_fields = [
            "tenant",
            "subject_name",
            "subject_code",
            "teacher_id",
            "teacher_name",
            "academic_period_label",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
        ]

    def get_teacher_name(self, obj):
        teacher = getattr(obj.subject, "teacher", None)
        if teacher is None:
            return ""
        full_name = f"{teacher.first_name} {teacher.last_name}".strip()
        return full_name or teacher.email

    def get_academic_period_label(self, obj):
        return str(obj.academic_period)

    def validate(self, attrs):
        request = self.context.get("request")
        active_tenant = resolve_active_tenant(request, request.user) if request else None

        if active_tenant is None:
            raise serializers.ValidationError(
                {
                    "detail": "No hay una institución activa para gestionar horarios.",
                    "error_code": "PERMISSION_DENIED",
                }
            )

        subject = attrs.get("subject", getattr(self.instance, "subject", None))
        academic_period = attrs.get(
            "academic_period", getattr(self.instance, "academic_period", None)
        )
        day_of_week = attrs.get("day_of_week", getattr(self.instance, "day_of_week", None))
        start_time = attrs.get("start_time", getattr(self.instance, "start_time", None))
        end_time = attrs.get("end_time", getattr(self.instance, "end_time", None))

        if subject is None:
            raise serializers.ValidationError({"subject": "Este campo es obligatorio."})

        if academic_period is None:
            raise AcademicPeriodRequired()

        if active_tenant and subject.tenant_id != active_tenant.id:
            raise serializers.ValidationError(
                {"subject": "La materia debe pertenecer a la institución activa."}
            )

        if active_tenant and academic_period.tenant_id != active_tenant.id:
            raise serializers.ValidationError(
                {
                    "academic_period": (
                        "El período académico debe pertenecer a la institución activa."
                    )
                }
            )

        if day_of_week is None or day_of_week < 0 or day_of_week > 6:
            raise serializers.ValidationError(
                {"day_of_week": "El día debe estar entre 0 (lunes) y 6 (domingo)."}
            )

        try:
            validate_schedule_conflicts(
                tenant=active_tenant,
                subject=subject,
                academic_period=academic_period,
                day_of_week=day_of_week,
                start_time=start_time,
                end_time=end_time,
                exclude_schedule_slot_id=getattr(self.instance, "id", None),
            )
        except InvalidTimeRange:
            raise

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        active_tenant = resolve_active_tenant(request, request.user) if request else None
        validated_data["tenant"] = active_tenant
        validated_data["created_by"] = request.user if request else None
        validated_data["updated_by"] = request.user if request else None
        return super().create(validated_data)

    def update(self, instance, validated_data):
        request = self.context.get("request")
        if request and request.user:
            validated_data["updated_by"] = request.user
        return super().update(instance, validated_data)


class StudentWeeklyQuerySerializer(serializers.Serializer):
    student_id = serializers.IntegerField(required=False)
    academic_period_id = serializers.IntegerField(required=False)


class TeacherDailyQuerySerializer(serializers.Serializer):
    date = serializers.DateField(required=True)
    academic_period_id = serializers.IntegerField(required=False)
