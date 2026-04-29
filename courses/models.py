from __future__ import annotations
from decimal import Decimal
from django.db import models
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
import os
import uuid

from .validators import (
    build_subject_name_conflict_message,
    clean_subject_name,
    find_similar_subject_name,
    normalize_subject_name,
)

from .models_curriculum import (
    GradeLevel,
    CourseSection,
    Course,
    Curriculum,
    CurriculumSubject,
    CourseSubject,
)

User = get_user_model()

DEFAULT_MIN_GRADE = Decimal("1.00")
DEFAULT_MAX_GRADE = Decimal("5.00")
DEFAULT_PASSING_GRADE = Decimal("3.00")


def _tenant_scoped_path(base_folder: str, tenant_public_id: str, filename: str) -> str:
    extension = os.path.splitext(filename)[1].lower()
    date_path = timezone.now().strftime("%Y/%m/%d")
    unique_name = f"{uuid.uuid4().hex}{extension}"
    return f"tenants/{tenant_public_id}/{base_folder}/{date_path}/{unique_name}"


def _resolve_tenant_from_instance(instance):
    tenant = getattr(instance, "_tenant_for_storage", None)
    if tenant:
        return tenant

    if hasattr(instance, "tenant_id") and instance.tenant_id:
        return instance.tenant

    if (
        hasattr(instance, "subject")
        and instance.subject
        and getattr(instance.subject, "teacher_id", None)
    ):
        teacher_tenant = getattr(instance.subject.teacher, "tenant", None)
        if teacher_tenant:
            return teacher_tenant

    if (
        hasattr(instance, "course_subject")
        and instance.course_subject
        and getattr(instance.course_subject, "teacher_id", None)
    ):
        teacher_tenant = getattr(instance.course_subject.teacher, "tenant", None)
        if teacher_tenant:
            return teacher_tenant

    if hasattr(instance, "enrollment") and instance.enrollment and instance.enrollment.student_id:
        student_tenant = getattr(instance.enrollment.student, "tenant", None)
        if student_tenant:
            return student_tenant

    return None


def exercise_attachment_upload_path(instance, filename):
    tenant = _resolve_tenant_from_instance(instance)
    tenant_public_id = str(tenant.public_id) if tenant else "unassigned"
    return _tenant_scoped_path("exercises", tenant_public_id, filename)


def submission_upload_path(instance, filename):
    tenant = _resolve_tenant_from_instance(instance)
    tenant_public_id = str(tenant.public_id) if tenant else "unassigned"
    return _tenant_scoped_path("submissions", tenant_public_id, filename)


def bulletin_pdf_upload_path(instance, filename):
    tenant = _resolve_tenant_from_instance(instance)
    tenant_public_id = str(tenant.public_id) if tenant else "unassigned"
    return _tenant_scoped_path("bulletins/official", tenant_public_id, filename)


def get_academic_settings_for_tenant(tenant):
    if tenant is None:
        return None
    settings, _ = AcademicSettings.objects.get_or_create(tenant=tenant)
    return settings


def get_grade_bounds_for_tenant(tenant) -> tuple[Decimal, Decimal]:
    settings = get_academic_settings_for_tenant(tenant)
    if not settings:
        return DEFAULT_MIN_GRADE, DEFAULT_MAX_GRADE
    return settings.min_grade, settings.max_grade


def validate_grade_value_for_tenant(value, tenant):
    if value is None or value == "":
        return

    min_grade, max_grade = get_grade_bounds_for_tenant(tenant)
    try:
        grade = Decimal(str(value))
    except Exception as exc:
        raise ValidationError("La nota debe ser numérica.") from exc

    if grade < min_grade or grade > max_grade:
        raise ValidationError(f"La nota debe estar entre {min_grade:.2f} y {max_grade:.2f}.")


class SchoolYear(models.Model):
    class EvaluationType(models.TextChoices):
        TRIMESTER = "TRIMESTER", "Trimestral"
        SEMESTER = "SEMESTER", "Semestral"
        CYCLES = "CYCLES", "Por ciclos"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="school_years",
    )
    start_date = models.DateField(help_text="Fecha de inicio del año escolar")
    end_date = models.DateField(help_text="Fecha de fin del año escolar")
    enrollment_open_date = models.DateField(help_text="Fecha de apertura de matrículas")
    enrollment_close_date = models.DateField(help_text="Fecha de cierre de matrículas")
    evaluation_type = models.CharField(
        max_length=20,
        choices=EvaluationType.choices,
        default=EvaluationType.TRIMESTER,
    )
    is_active = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_school_years",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        verbose_name = "Año Escolar"
        verbose_name_plural = "Años Escolares"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "start_date", "end_date"],
                name="courses_schoolyear_unique_tenant_date_range",
            ),
            models.UniqueConstraint(
                fields=["tenant"],
                condition=models.Q(is_active=True),
                name="courses_schoolyear_single_active_per_tenant",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "start_date", "end_date"]),
            models.Index(fields=["tenant", "is_active"]),
        ]

    def clean(self):
        if self.start_date > self.end_date:
            raise ValidationError(
                {"end_date": "La fecha fin debe ser posterior o igual a la fecha inicio."}
            )

        if self.enrollment_open_date > self.enrollment_close_date:
            raise ValidationError(
                {
                    "enrollment_close_date": (
                        "El cierre de matrícula debe ser posterior o igual a la apertura."
                    )
                }
            )

    @property
    def label(self) -> str:
        if self.start_date.year == self.end_date.year:
            return str(self.start_date.year)
        return f"{self.start_date.year}-{self.end_date.year}"

    def __str__(self) -> str:
        status = " (Activo)" if self.is_active else ""
        return f"{self.label}{status}"

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class AcademicPeriod(models.Model):
    """
    Represents an academic period within a year (e.g. Year=2026, Period=1).
    There are typically 4 periods per year.
    Only admins can create and close periods.
    """

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="academic_periods",
    )

    year = models.PositiveIntegerField(help_text="Año académico")
    period_number = models.PositiveSmallIntegerField(
        help_text="Número de periodo legado o secuencia visible del periodo"
    )
    sequence = models.PositiveSmallIntegerField(
        default=1,
        help_text="Orden secuencial dentro del año académico",
    )
    name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Nombre configurable del periodo. Ej: Trimestre 1, Ciclo A",
    )
    start_date = models.DateField(
        null=True,
        blank=True,
        help_text="Fecha de inicio del periodo",
    )
    end_date = models.DateField(
        null=True,
        blank=True,
        help_text="Fecha de fin del periodo",
    )
    grading_deadline = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Fecha límite para edición de notas antes de bloqueo automático",
    )
    lock_after_deadline = models.BooleanField(
        default=True,
        help_text="Bloquear edición de notas al superar la fecha límite",
    )
    is_closed = models.BooleanField(
        default=False,
        help_text="Indica si el periodo fue cerrado y las notas congeladas",
    )
    closed_at = models.DateTimeField(
        null=True, blank=True, help_text="Fecha y hora en que se cerró el periodo"
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_periods",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-year", "sequence", "period_number"]
        verbose_name = "Período Académico"
        verbose_name_plural = "Períodos Académicos"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "year", "sequence"],
                name="courses_period_unique_tenant_year_sequence",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "year", "sequence"]),
            models.Index(fields=["tenant", "is_closed", "grading_deadline"]),
        ]

    def clean(self):
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValidationError(
                {"end_date": "La fecha fin debe ser posterior a la fecha inicio."}
            )
        if self.sequence <= 0:
            raise ValidationError({"sequence": "La secuencia debe ser mayor a cero."})

        if not self.is_closed:
            open_periods_qs = AcademicPeriod.objects.filter(
                tenant=self.tenant,
                is_closed=False,
            )
            if self.pk:
                open_periods_qs = open_periods_qs.exclude(pk=self.pk)

            if open_periods_qs.exists():
                raise ValidationError(
                    {
                        "is_closed": (
                            "Solo puede haber un periodo abierto por institución. "
                            "Cierra el periodo abierto antes de crear o editar otro."
                        )
                    }
                )

    def __str__(self) -> str:
        status = " (Cerrado)" if self.is_closed else ""
        return f"{self.year} - {self.effective_name}{status}"

    @property
    def effective_name(self) -> str:
        value = (self.name or "").strip()
        if value:
            return value
        return f"Periodo {self.sequence or self.period_number}"

    def save(self, *args, **kwargs):
        if not self.sequence and self.period_number:
            self.sequence = self.period_number
        if not self.period_number and self.sequence:
            self.period_number = self.sequence
        self.full_clean()
        super().save(*args, **kwargs)

    def is_grade_locked(self) -> bool:
        if self.is_closed:
            return True
        if self.lock_after_deadline and self.grading_deadline:
            return timezone.now() >= self.grading_deadline
        return False

    def contains_date(self, value) -> bool:
        if value is None:
            return False
        if self.start_date and value < self.start_date:
            return False
        if self.end_date and value > self.end_date:
            return False
        return True


class AcademicSettings(models.Model):
    class PeriodScheme(models.TextChoices):
        TRIMESTER = "TRIMESTER", "Trimestral"
        SEMESTER = "SEMESTER", "Semestral"
        CYCLES = "CYCLES", "Por ciclos"

    tenant = models.OneToOneField(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="academic_settings",
    )
    period_scheme = models.CharField(
        max_length=20,
        choices=PeriodScheme.choices,
        default=PeriodScheme.TRIMESTER,
    )
    min_grade = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=DEFAULT_MIN_GRADE,
        validators=[
            MinValueValidator(Decimal("0.00")),
            MaxValueValidator(Decimal("5.00")),
        ],
    )
    max_grade = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=DEFAULT_MAX_GRADE,
        validators=[
            MinValueValidator(Decimal("0.00")),
            MaxValueValidator(Decimal("5.00")),
        ],
    )
    passing_grade = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=DEFAULT_PASSING_GRADE,
        validators=[
            MinValueValidator(Decimal("0.00")),
            MaxValueValidator(Decimal("5.00")),
        ],
    )
    lock_grades_after_deadline = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["tenant__name"]
        verbose_name = "Configuración Académica"
        verbose_name_plural = "Configuraciones Académicas"

    def clean(self):
        if self.min_grade >= self.max_grade:
            raise ValidationError({"max_grade": "La nota máxima debe ser mayor que la mínima."})
        if not (self.min_grade <= self.passing_grade <= self.max_grade):
            raise ValidationError(
                {
                    "passing_grade": (
                        "La nota de aprobación debe estar entre la nota mínima y la máxima."
                    )
                }
            )

    def __str__(self) -> str:
        return f"Configuración académica de {self.tenant.name}"

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Subject(models.Model):
    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="subjects",
    )
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50)
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="subjects",
    )
    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name="subjects")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Materia"
        verbose_name_plural = "Materias"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code"],
                name="courses_subject_unique_tenant_code",
            )
        ]
        indexes = [
            models.Index(fields=["tenant", "teacher", "course"]),
        ]

    @staticmethod
    def build_internal_code(subject_id: int) -> str:
        return f"MAT-{subject_id:05d}"

    @staticmethod
    def _resolve_fallback_course(tenant):
        """Resolve (or create) a generic course to avoid unlinked subjects."""
        if tenant is None:
            from accounts.models import Tenant

            tenant, _ = Tenant.objects.get_or_create(
                slug="legacy-subjects",
                defaults={"name": "Institución Legacy"},
            )

        grade_level, _ = GradeLevel.objects.get_or_create(
            tenant=tenant,
            name="Grado Migrado",
            defaults={"order": 0, "is_active": True},
        )

        active_school_year = (
            SchoolYear.objects.filter(tenant=tenant, is_active=True).order_by("-start_date").first()
        )
        school_year_id = active_school_year.id if active_school_year else None

        existing_course = (
            Course.objects.filter(
                tenant=tenant,
                grade_level=grade_level,
                section__isnull=True,
                school_year_id=school_year_id,
            )
            .order_by("id")
            .first()
        )
        if existing_course:
            return existing_course

        display_suffix = active_school_year.label if active_school_year else "Legacy"
        return Course.objects.create(
            tenant=tenant,
            grade_level=grade_level,
            section=None,
            display_name=f"Curso General {display_suffix}",
            school_year=active_school_year,
            is_active=True,
        )

    def clean(self):
        super().clean()
        self.name = clean_subject_name(self.name)
        if not self.name:
            raise ValidationError({"name": "Este campo no puede estar en blanco."})

        if self.course_id is None:
            raise ValidationError(
                {"course": "La materia debe estar vinculada a un curso existente."}
            )

        if self.pk:
            original_name = (
                type(self).objects.filter(pk=self.pk).values_list("name", flat=True).first()
            )
            if normalize_subject_name(original_name) == normalize_subject_name(self.name):
                return

        conflicting_name = find_similar_subject_name(
            self.name,
            self.tenant,
            exclude_pk=self.pk,
            course=self.course,
        )
        if conflicting_name:
            raise ValidationError({"name": build_subject_name_conflict_message(conflicting_name)})

    def save(self, *args, **kwargs):
        if self.course_id is None:
            tenant_for_fallback = self.tenant if self.tenant_id else None
            if tenant_for_fallback is None and getattr(self, "teacher_id", None):
                tenant_for_fallback = getattr(self.teacher, "tenant", None)
            self.course = self._resolve_fallback_course(tenant_for_fallback)
        if self.tenant_id is None and self.course_id and self.course.tenant_id:
            self.tenant = self.course.tenant

        needs_internal_code = not self.code
        if needs_internal_code:
            self.code = f"TMP-{uuid.uuid4().hex}"

        self.full_clean()

        super().save(*args, **kwargs)

        if needs_internal_code:
            generated_code = self.build_internal_code(self.pk)
            type(self).objects.filter(pk=self.pk).update(code=generated_code)
            self.code = generated_code

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Enrollment(models.Model):
    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="enrollments",
        null=True,
        blank=True,
    )
    course_subject = models.ForeignKey(
        CourseSubject,
        on_delete=models.CASCADE,
        related_name="enrollments",
        null=True,
        blank=True,
    )
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="enrollments")
    manual_final_grade = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[
            MinValueValidator(Decimal("0.00")),
            MaxValueValidator(Decimal("5.00")),
        ],
        help_text="Nota final manual definida por el profesor (0.00 - 5.00)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Inscripción"
        verbose_name_plural = "Inscripciones"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "subject", "student"],
                name="courses_enrollment_unique_tenant_subject_student",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "subject", "student"]),
            models.Index(fields=["subject", "student"]),
        ]
        ordering = ["student__first_name", "student__last_name", "student__email"]

    def __str__(self) -> str:
        if self.course_subject_id and self.course_subject:
            return f"{self.student.email} in {self.course_subject.code}"
        if self.subject_id and self.subject:
            return f"{self.student.email} in {self.subject.code}"
        return f"{self.student.email} - Unknown Subject"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.course_subject_id and self.course_subject.tenant_id:
                self.tenant = self.course_subject.tenant
            elif self.subject_id and self.subject.tenant_id:
                self.tenant = self.subject.tenant
        super().save(*args, **kwargs)

    # Statistics and grade calculation
    def results_qs(self):
        return self.results.select_related("exercise")

    def stats(self, academic_period=None) -> dict:
        """Compute score statistics, optionally scoped to an academic period."""
        qs = self.results_qs()
        if academic_period is not None:
            qs = qs.filter(exercise__academic_period=academic_period)
        graded_qs = qs.filter(score__isnull=False)
        total = graded_qs.count()
        submitted = qs.filter(status=StudentExerciseResult.Status.SUBMITTED).count()
        average_score = 0.0
        if total > 0:
            average_score = round(
                sum(float(result.score) for result in graded_qs if result.score is not None)
                / total,
                2,
            )

        grade = float(self.manual_final_grade) if self.manual_final_grade is not None else 0.0

        # Absence stats
        absence_qs = self.absences.all()
        if academic_period is not None:
            if academic_period.start_date:
                absence_qs = absence_qs.filter(date__gte=academic_period.start_date)
            if academic_period.end_date:
                absence_qs = absence_qs.filter(date__lte=academic_period.end_date)
            elif academic_period.closed_at:
                absence_qs = absence_qs.filter(date__lte=academic_period.closed_at.date())
        total_absences = absence_qs.count()
        justified_absences = absence_qs.filter(justified=True).count()
        unjustified_absences = total_absences - justified_absences

        return {
            "total_exercises": total,
            "graded_count": total,
            "submitted_count": submitted,
            "average_score": average_score,
            "grade": grade,
            "has_manual_grade": self.manual_final_grade is not None,
            "total_absences": total_absences,
            "justified_absences": justified_absences,
            "unjustified_absences": unjustified_absences,
        }


class ScheduleSlot(models.Model):
    class DayOfWeek(models.IntegerChoices):
        MONDAY = 0, "Lunes"
        TUESDAY = 1, "Martes"
        WEDNESDAY = 2, "Miércoles"
        THURSDAY = 3, "Jueves"
        FRIDAY = 4, "Viernes"
        SATURDAY = 5, "Sábado"
        SUNDAY = 6, "Domingo"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="schedule_slots",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="schedule_slots",
    )
    academic_period = models.ForeignKey(
        AcademicPeriod,
        on_delete=models.CASCADE,
        related_name="schedule_slots",
    )
    day_of_week = models.PositiveSmallIntegerField(choices=DayOfWeek.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_schedule_slots",
    )
    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_schedule_slots",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Franja Horaria"
        verbose_name_plural = "Franjas Horarias"
        ordering = ["day_of_week", "start_time", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(start_time__lt=models.F("end_time")),
                name="courses_schedule_slot_valid_time_range",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant", "academic_period", "day_of_week", "start_time", "end_time"]
            ),
            models.Index(fields=["tenant", "academic_period", "subject", "day_of_week"]),
        ]

    def __str__(self) -> str:
        return (
            f"{self.subject.code} · {self.get_day_of_week_display()} "
            f"{self.start_time.strftime('%H:%M')}-{self.end_time.strftime('%H:%M')}"
        )


class Exercise(models.Model):
    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="exercises",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="exercises",
        null=True,
        blank=True,
    )
    course_subject = models.ForeignKey(
        CourseSubject,
        on_delete=models.CASCADE,
        related_name="exercises",
        null=True,
        blank=True,
    )
    academic_period = models.ForeignKey(
        AcademicPeriod,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exercises",
        help_text="Periodo académico al que pertenece este ejercicio",
    )
    name = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    deadline = models.DateTimeField(null=True, blank=True, help_text="Fecha límite de entrega")
    description = models.TextField(blank=True, null=True, help_text="Descripción del ejercicio")
    attachment = models.FileField(
        upload_to=exercise_attachment_upload_path,
        null=True,
        blank=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=["pdf", "docx", "xlsx", "zip", "jpg", "jpeg", "png"]
            )
        ],
        help_text="Archivo adjunto para el ejercicio",
    )

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "Ejercicio"
        verbose_name_plural = "Ejercicios"
        indexes = [
            models.Index(fields=["tenant", "subject"]),
        ]

    def __str__(self) -> str:
        return f"{self.subject.code} - {self.name}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.course_subject_id and self.course_subject.tenant_id:
                self.tenant = self.course_subject.tenant
            elif self.subject_id and self.subject.tenant_id:
                self.tenant = self.subject.tenant
        super().save(*args, **kwargs)

    def is_overdue(self):
        """Check if exercise deadline has passed"""
        if not self.deadline:
            return False
        from django.utils import timezone

        return timezone.now() > self.deadline

    def days_until_deadline(self):
        """Return number of days until deadline (negative if overdue)"""
        if not self.deadline:
            return None
        from django.utils import timezone

        delta = self.deadline - timezone.now()
        return delta.days

    def deadline_status(self):
        """Return deadline status: 'OVERDUE', 'URGENT' (<=3 days), 'UPCOMING', or 'NONE'"""
        if not self.deadline:
            return "NONE"
        days = self.days_until_deadline()
        if days < 0:
            return "OVERDUE"
        elif days <= 3:
            return "URGENT"
        else:
            return "UPCOMING"


class StudentExerciseResult(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Entregado"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="student_exercise_results",
    )
    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE, related_name="results")
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="results")
    status = models.CharField(max_length=10, choices=Status.choices, null=True, blank=True)
    score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[
            MinValueValidator(Decimal("0.00")),
            MaxValueValidator(Decimal("5.00")),
        ],
        help_text="Calificación del ejercicio (0.00 - 5.00)",
    )
    submission_file = models.FileField(
        upload_to=submission_upload_path,
        null=True,
        blank=True,
        validators=[FileExtensionValidator(allowed_extensions=["pdf", "docx", "xlsx"])],
        help_text="Archivo de solución (PDF, DOCX, XLSX)",
    )
    submission_text = models.TextField(
        blank=True, null=True, help_text="Solución en texto (máx 5000 caracteres)"
    )
    comment = models.TextField(
        blank=True, null=True, help_text="Comentarios o retroalimentación del profesor"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Resultado de Ejercicio"
        verbose_name_plural = "Resultados de Ejercicios"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "enrollment", "exercise"],
                name="courses_result_unique_tenant_enrollment_exercise",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "enrollment", "exercise"]),
            models.Index(fields=["enrollment", "exercise"]),
        ]

    def __str__(self) -> str:
        if self.status == self.Status.SUBMITTED:
            result_value = self.status
        elif self.score is not None:
            result_value = f"{self.score}"
        else:
            result_value = "SIN_CALIFICAR"
        return f"{self.enrollment.student.email} - {self.exercise.name}: {result_value}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.enrollment_id and self.enrollment.tenant_id:
                self.tenant = self.enrollment.tenant
            elif self.exercise_id and self.exercise.tenant_id:
                self.tenant = self.exercise.tenant
        super().save(*args, **kwargs)


class CalendarEvent(models.Model):
    class TargetScope(models.TextChoices):
        ALL = "ALL", "Toda la institución"
        ROLES = "ROLES", "Por roles"
        COURSES = "COURSES", "Por cursos"

    class EventType(models.TextChoices):
        EXAM = "EXAM", "Examen"
        CLASS = "CLASS", "Clase"
        OTHER = "OTHER", "Otro"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="calendar_events",
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="events", null=True, blank=True
    )
    course_subject = models.ForeignKey(
        CourseSubject,
        on_delete=models.CASCADE,
        related_name="events",
        null=True,
        blank=True,
    )
    target_scope = models.CharField(
        max_length=20,
        choices=TargetScope.choices,
        default=TargetScope.ALL,
    )
    target_roles = models.JSONField(default=list, blank=True)
    target_courses = models.ManyToManyField(
        Course,
        related_name="calendar_events",
        blank=True,
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    event_type = models.CharField(max_length=10, choices=EventType.choices, default=EventType.OTHER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_time"]
        verbose_name = "Evento de Calendario"
        verbose_name_plural = "Eventos de Calendario"
        indexes = [
            models.Index(fields=["tenant", "subject", "start_time"]),
        ]

    def __str__(self) -> str:
        if self.subject_id and self.subject:
            source_code = self.subject.code
        elif self.course_subject_id and self.course_subject:
            source_code = self.course_subject.code
        else:
            source_code = "SIN_MATERIA"
        return f"{source_code} - {self.title}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.course_subject_id and self.course_subject.tenant_id:
                self.tenant = self.course_subject.tenant
            elif self.subject_id and self.subject.tenant_id:
                self.tenant = self.subject.tenant
        super().save(*args, **kwargs)


class Announcement(models.Model):
    class TargetScope(models.TextChoices):
        ALL = "ALL", "Toda la institución"
        ROLES = "ROLES", "Por roles"
        COURSES = "COURSES", "Por cursos"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="announcements",
    )
    title = models.CharField(max_length=200)
    content = models.TextField()
    target_scope = models.CharField(
        max_length=20,
        choices=TargetScope.choices,
        default=TargetScope.ALL,
    )
    target_roles = models.JSONField(default=list, blank=True)
    target_courses = models.ManyToManyField(
        Course,
        related_name="announcements",
        blank=True,
    )
    published_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_announcements",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Anuncio General"
        verbose_name_plural = "Anuncios Generales"

    def __str__(self):
        return self.title


class Observation(models.Model):
    """
    Model for teacher observations/comments about student behavior.
    Can optionally be linked to a subject or be a general observation.
    """

    class Category(models.TextChoices):
        MISBEHAVIOR = "MISBEHAVIOR", "Mal comportamiento"
        TARDINESS = "TARDINESS", "Tardanza"
        ABSENCE = "ABSENCE", "Ausencia"
        POSITIVE = "POSITIVE", "Positivo"
        OTHER = "OTHER", "Otro"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="observations",
    )
    teacher = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="observations_made",
        limit_choices_to={"role": "TEACHER"},
        help_text="Profesor que registra la observación",
    )
    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="observations_received",
        limit_choices_to={"role": "STUDENT"},
        help_text="Estudiante al que se refiere la observación",
    )
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="observations",
        help_text="Materia asociada (legacy)",
    )
    course_subject = models.ForeignKey(
        CourseSubject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="observations",
        help_text="Materia de curso asociada (opcional)",
    )
    category = models.CharField(
        max_length=15,
        choices=Category.choices,
        default=Category.OTHER,
    )
    occurred_on = models.DateField(
        default=timezone.localdate,
        help_text="Fecha en la que ocurrieron los hechos",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(help_text="Descripción detallada de la observación")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Observación"
        verbose_name_plural = "Observaciones"
        indexes = [
            models.Index(fields=["tenant", "-created_at"]),
            models.Index(fields=["student", "-created_at"]),
            models.Index(fields=["teacher", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.student.email} - {self.get_category_display()} - {self.title}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.course_subject_id and self.course_subject.tenant_id:
                self.tenant = self.course_subject.tenant
            elif self.subject_id and self.subject.tenant_id:
                self.tenant = self.subject.tenant
            elif self.teacher_id and getattr(self.teacher, "active_tenant_id", None):
                self.tenant = self.teacher.active_tenant
            elif self.teacher_id and getattr(self.teacher, "tenant_id", None):
                self.tenant = self.teacher.tenant
            elif self.student_id and getattr(self.student, "active_tenant_id", None):
                self.tenant = self.student.active_tenant
            elif self.student_id and getattr(self.student, "tenant_id", None):
                self.tenant = self.student.tenant
        super().save(*args, **kwargs)


class Absence(models.Model):
    """
    Tracks a single absence for a student in a specific subject.
    Teachers record absences; students and tutors can view them.
    """

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="absences",
    )
    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.CASCADE,
        related_name="absences",
        help_text="Inscripción del estudiante en la materia",
    )
    date = models.DateField(help_text="Fecha de la falta")
    justified = models.BooleanField(default=False, help_text="Indica si la falta fue justificada")
    reason = models.TextField(
        blank=True,
        null=True,
        help_text="Motivo o justificación de la falta",
    )
    recorded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="recorded_absences",
        help_text="Profesor que registró la falta",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Falta"
        verbose_name_plural = "Faltas"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "enrollment", "date"],
                name="courses_absence_unique_tenant_enrollment_date",
            ),
        ]
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["tenant", "enrollment", "-date"]),
            models.Index(fields=["enrollment", "-date"]),
        ]

    def __str__(self) -> str:
        status = "Justificada" if self.justified else "Injustificada"
        if self.enrollment.course_subject_id and self.enrollment.course_subject:
            source_code = self.enrollment.course_subject.code
        elif self.enrollment.subject_id and self.enrollment.subject:
            source_code = self.enrollment.subject.code
        else:
            source_code = "SIN_MATERIA"
        return f"{self.enrollment.student.email} - {source_code} - {self.date} ({status})"

    def save(self, *args, **kwargs):
        if self.tenant_id is None and self.enrollment_id and self.enrollment.tenant_id:
            self.tenant = self.enrollment.tenant
        super().save(*args, **kwargs)


class TeacherAttendanceShift(models.Model):
    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="teacher_attendance_shifts",
    )
    teacher = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="attendance_shifts",
        limit_choices_to={"role": "TEACHER"},
    )
    check_in_at = models.DateTimeField()
    check_out_at = models.DateTimeField(null=True, blank=True)
    working_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Turno de Asistencia Docente"
        verbose_name_plural = "Turnos de Asistencia Docente"
        ordering = ["-check_in_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "teacher"],
                condition=models.Q(check_out_at__isnull=True),
                name="courses_teacher_attendance_unique_open_shift",
            ),
            models.UniqueConstraint(
                fields=["tenant", "teacher", "working_date"],
                name="courses_teacher_attendance_unique_daily_shift",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(check_out_at__isnull=True)
                    | models.Q(check_out_at__gte=models.F("check_in_at"))
                ),
                name="courses_teacher_attendance_valid_checkout",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "teacher", "-check_in_at"]),
            models.Index(fields=["tenant", "working_date"]),
            models.Index(fields=["tenant", "check_out_at"]),
        ]

    def __str__(self) -> str:
        status = "abierto" if self.check_out_at is None else "cerrado"
        return f"{self.teacher.email} · {self.working_date} · {status}"


class TeacherEvaluationQuestion(models.Model):
    """Tenant-scoped configurable extra question for teacher evaluations."""

    DEFAULT_CODES = {
        "CLARITY": "clarity",
        "METHODOLOGY": "methodology",
        "ENGAGEMENT": "engagement",
        "RESPECT": "respect",
    }

    class QuestionType(models.TextChoices):
        SCALE_1_5 = "SCALE_1_5", "Escala 1 a 5"
        TEXT = "TEXT", "Respuesta abierta"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="teacher_evaluation_questions",
    )
    code = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text=(
            "Código interno opcional para preguntas preconfiguradas. "
            "Las personalizadas pueden dejarlo vacío."
        ),
    )
    prompt = models.CharField(max_length=240)
    help_text = models.CharField(max_length=500, blank=True, default="")
    question_type = models.CharField(
        max_length=20,
        choices=QuestionType.choices,
        default=QuestionType.SCALE_1_5,
    )
    is_required = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveSmallIntegerField(default=1)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_teacher_evaluation_questions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pregunta de Evaluación Docente"
        verbose_name_plural = "Preguntas de Evaluación Docente"
        ordering = ["display_order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code"],
                condition=~models.Q(code=""),
                name="courses_teacher_eval_question_unique_tenant_code",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "is_active", "display_order"]),
            models.Index(fields=["tenant", "question_type"]),
            models.Index(fields=["tenant", "code"], name="courses_tea_tenant__96bc0f_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.prompt} ({self.get_question_type_display()})"


DEFAULT_TEACHER_EVALUATION_QUESTIONS = (
    {
        "code": TeacherEvaluationQuestion.DEFAULT_CODES["CLARITY"],
        "prompt": "Claridad al explicar",
        "help_text": "Evalúa qué tan claro fue el docente al explicar los temas.",
        "question_type": TeacherEvaluationQuestion.QuestionType.SCALE_1_5,
        "is_required": True,
        "is_active": True,
        "display_order": 1,
    },
    {
        "code": TeacherEvaluationQuestion.DEFAULT_CODES["METHODOLOGY"],
        "prompt": "Metodología",
        "help_text": "Evalúa si la metodología usada facilitó el aprendizaje.",
        "question_type": TeacherEvaluationQuestion.QuestionType.SCALE_1_5,
        "is_required": True,
        "is_active": True,
        "display_order": 2,
    },
    {
        "code": TeacherEvaluationQuestion.DEFAULT_CODES["ENGAGEMENT"],
        "prompt": "Motivación y acompañamiento",
        "help_text": "Evalúa el nivel de acompañamiento y motivación brindado.",
        "question_type": TeacherEvaluationQuestion.QuestionType.SCALE_1_5,
        "is_required": True,
        "is_active": True,
        "display_order": 3,
    },
    {
        "code": TeacherEvaluationQuestion.DEFAULT_CODES["RESPECT"],
        "prompt": "Respeto y trato",
        "help_text": "Evalúa el respeto y trato recibido por parte del docente.",
        "question_type": TeacherEvaluationQuestion.QuestionType.SCALE_1_5,
        "is_required": True,
        "is_active": True,
        "display_order": 4,
    },
)


def ensure_default_teacher_evaluation_questions(tenant, *, created_by=None):
    """Ensure each tenant has the four preconfigured teacher-evaluation questions."""

    if tenant is None:
        return []

    desired_codes = [definition["code"] for definition in DEFAULT_TEACHER_EVALUATION_QUESTIONS]
    existing_by_code = {
        question.code: question
        for question in TeacherEvaluationQuestion.objects.filter(
            tenant=tenant,
            code__in=desired_codes,
        )
    }

    for definition in DEFAULT_TEACHER_EVALUATION_QUESTIONS:
        code = definition["code"]
        if code in existing_by_code:
            continue

        TeacherEvaluationQuestion.objects.create(
            tenant=tenant,
            created_by=created_by,
            **definition,
        )

    return list(
        TeacherEvaluationQuestion.objects.filter(tenant=tenant).order_by("display_order", "id")
    )


class TeacherEvaluation(models.Model):
    """Anonymous student feedback about the teacher of an active subject."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="teacher_evaluations",
    )
    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.CASCADE,
        related_name="teacher_evaluations",
    )
    teacher = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="teacher_evaluations_received",
        limit_choices_to={"role": "TEACHER"},
    )
    academic_period = models.ForeignKey(
        AcademicPeriod,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teacher_evaluations",
        help_text="Periodo académico vigente al momento de la evaluación.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Evaluación Docente"
        verbose_name_plural = "Evaluaciones Docentes"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "enrollment", "academic_period"],
                name="courses_teacher_eval_unique_tenant_enrollment_period",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "teacher", "academic_period"]),
            models.Index(fields=["teacher", "academic_period"]),
            models.Index(fields=["tenant", "enrollment"]),
        ]

    @property
    def overall_score(self) -> float:
        scores = [
            response.numeric_score
            for response in self.extra_responses.all()
            if response.numeric_score is not None
        ]
        if not scores:
            return 0.0
        return round(sum(scores) / len(scores), 2)

    def __str__(self) -> str:
        if self.enrollment.subject_id and self.enrollment.subject:
            subject_label = self.enrollment.subject.code
        elif self.enrollment.course_subject_id and self.enrollment.course_subject:
            subject_label = self.enrollment.course_subject.code
        else:
            subject_label = "SIN_MATERIA"
        return f"Evaluación a {self.teacher.email} en {subject_label} ({self.overall_score:.2f})"

    def save(self, *args, **kwargs):
        if self.tenant_id is None and self.enrollment_id and self.enrollment.tenant_id:
            self.tenant = self.enrollment.tenant

        if self.teacher_id is None and self.enrollment_id:
            if (
                self.enrollment.course_subject_id
                and self.enrollment.course_subject
                and self.enrollment.course_subject.teacher_id
            ):
                self.teacher = self.enrollment.course_subject.teacher
            elif (
                self.enrollment.subject_id
                and self.enrollment.subject
                and self.enrollment.subject.teacher_id
            ):
                self.teacher = self.enrollment.subject.teacher

        super().save(*args, **kwargs)


class TeacherEvaluationExtraResponse(models.Model):
    """Response to a configurable teacher evaluation question."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="teacher_evaluation_extra_responses",
    )
    evaluation = models.ForeignKey(
        TeacherEvaluation,
        on_delete=models.CASCADE,
        related_name="extra_responses",
    )
    question = models.ForeignKey(
        TeacherEvaluationQuestion,
        on_delete=models.PROTECT,
        related_name="responses",
    )
    numeric_score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    text_answer = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Respuesta Extra de Evaluación Docente"
        verbose_name_plural = "Respuestas Extra de Evaluación Docente"
        ordering = ["question__display_order", "question_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "evaluation", "question"],
                name="courses_teacher_eval_extra_unique_tenant_eval_question",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "evaluation"]),
            models.Index(fields=["tenant", "question"]),
        ]

    def __str__(self) -> str:
        return f"{self.evaluation_id} · {self.question_id}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None and self.evaluation_id and self.evaluation.tenant_id:
            self.tenant = self.evaluation.tenant
        super().save(*args, **kwargs)


class Notification(models.Model):
    """
    Model for in-app notifications.
    Notifies users about important events like enrollments, results updates, etc.
    """

    class NotificationType(models.TextChoices):
        ENROLLMENT = "ENROLLMENT", "Inscripción"
        RESULT_CREATED = "RESULT_CREATED", "Resultado Creado"
        RESULT_UPDATED = "RESULT_UPDATED", "Resultado Actualizado"
        EXERCISE_CREATED = "EXERCISE_CREATED", "Ejercicio Creado"
        SUBMISSION_CREATED = "SUBMISSION_CREATED", "Entrega Realizada"
        OBSERVATION_CREATED = "OBSERVATION_CREATED", "Observación Creada"
        ABSENCE_RECORDED = "ABSENCE_RECORDED", "Falta Registrada"
        GENERAL = "GENERAL", "General"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="course_notifications",
    )
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="course_notifications")
    notification_type = models.CharField(max_length=25, choices=NotificationType.choices)
    title = models.CharField(max_length=200)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    link = models.CharField(max_length=500, blank=True, null=True)  # URL to navigate to
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Notificación (Curso)"
        verbose_name_plural = "Notificaciones (Curso)"
        indexes = [
            models.Index(fields=["tenant", "user", "-created_at"]),
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["user", "is_read"]),
        ]

    def __str__(self) -> str:
        return f"{self.user.email} - {self.title} ({'Leída' if self.is_read else 'No leída'})"


class Bulletin(models.Model):
    """
    A frozen grade snapshot for a student in a specific academic period.
    Created automatically when an admin closes a period.
    """

    class OfficialStatus(models.TextChoices):
        DRAFT = "DRAFT", "Borrador"
        APPROVED = "APPROVED", "Aprobado"
        ISSUED = "ISSUED", "Emitido"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="bulletins",
    )
    student = models.ForeignKey(User, on_delete=models.CASCADE, related_name="bulletins")
    academic_period = models.ForeignKey(
        AcademicPeriod, on_delete=models.CASCADE, related_name="bulletins"
    )
    teacher_comment = models.TextField(blank=True, default="")
    official_status = models.CharField(
        max_length=12,
        choices=OfficialStatus.choices,
        default=OfficialStatus.DRAFT,
        db_index=True,
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_bulletins",
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_bulletins",
    )
    official_comment = models.TextField(blank=True, default="")
    official_pdf = models.FileField(
        upload_to=bulletin_pdf_upload_path,
        null=True,
        blank=True,
        validators=[FileExtensionValidator(allowed_extensions=["pdf"])],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Boletín"
        verbose_name_plural = "Boletines"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "student", "academic_period"],
                name="courses_bulletin_unique_tenant_student_period",
            ),
        ]
        ordering = ["-academic_period__year", "-academic_period__period_number"]
        indexes = [
            models.Index(fields=["tenant", "student", "-created_at"]),
            models.Index(fields=["student", "-created_at"]),
            models.Index(fields=["tenant", "official_status", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.student.email} - {self.academic_period}"

    def average_grade(self) -> float:
        """Compute average grade across all bulletin entries."""
        entries = self.entries.all()
        if not entries.exists():
            return 0.0
        total = sum(float(e.grade) for e in entries)
        return round(total / entries.count(), 2)


class BulletinEntry(models.Model):
    """
    A single subject grade within a bulletin.
    Stores the frozen snapshot of the student's grade in a subject for the period.
    """

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="bulletin_entries",
    )
    bulletin = models.ForeignKey(Bulletin, on_delete=models.CASCADE, related_name="entries")
    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="bulletin_entries"
    )
    grade = models.DecimalField(
        max_digits=3, decimal_places=2, help_text="Nota congelada (0.00 - 5.00)"
    )
    average_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=0,
        help_text="Promedio de ejercicios calificados en el periodo (1.00 - 5.00)",
    )
    graded_count = models.PositiveIntegerField(default=0)
    submitted_count = models.PositiveIntegerField(default=0)
    total_exercises = models.PositiveIntegerField(default=0)
    observations_summary = models.TextField(
        blank=True,
        default="",
        help_text="Resumen compilado de observaciones del periodo",
    )
    absence_count = models.PositiveIntegerField(
        default=0, help_text="Total de faltas en el periodo"
    )
    unjustified_absence_count = models.PositiveIntegerField(
        default=0, help_text="Faltas injustificadas en el periodo"
    )

    class Meta:
        verbose_name = "Entrada de Boletín"
        verbose_name_plural = "Entradas de Boletín"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "bulletin", "enrollment"],
                name="courses_bulletin_entry_unique_tenant_bulletin_enrollment",
            ),
        ]
        ordering = ["enrollment__subject__name"]
        indexes = [
            models.Index(fields=["tenant", "bulletin", "enrollment"]),
        ]

    def __str__(self) -> str:
        subject_identifier = (
            self.enrollment.course_subject.name
            if self.enrollment.course_subject_id
            else self.enrollment.subject.code
        )
        return f"{self.bulletin.student.email} - {subject_identifier}: {self.grade}"

    def save(self, *args, **kwargs):
        if self.tenant_id is None:
            if self.bulletin_id and self.bulletin.tenant_id:
                self.tenant = self.bulletin.tenant
            elif self.enrollment_id and self.enrollment.tenant_id:
                self.tenant = self.enrollment.tenant
        super().save(*args, **kwargs)


class StudentFinancialHold(models.Model):
    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="student_financial_holds",
    )
    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="financial_holds",
        limit_choices_to={"role": "STUDENT"},
    )
    is_active = models.BooleanField(default=True)
    reason = models.CharField(max_length=255)
    amount_due = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField(max_length=3, default="COP")
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_financial_holds",
    )
    resolved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_financial_holds",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Bloqueo financiero del estudiante"
        verbose_name_plural = "Bloqueos financieros de estudiantes"
        ordering = ["-starts_at", "-id"]
        indexes = [
            models.Index(fields=["tenant", "student", "is_active"]),
            models.Index(fields=["tenant", "student", "starts_at", "ends_at"]),
        ]

    def __str__(self) -> str:
        state = "activo" if self.is_active else "inactivo"
        return f"{self.student.email} · {self.amount_due} {self.currency} · {state}"
