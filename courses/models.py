from __future__ import annotations
from django.db import models
from django.contrib.auth import get_user_model
from django.core.validators import FileExtensionValidator
from django.core.validators import MinValueValidator, MaxValueValidator

User = get_user_model()


class AcademicPeriod(models.Model):
    """
    Represents an academic period within a year (e.g. Year=2026, Period=1).
    There are typically 4 periods per year.
    Only admins can create and close periods.
    """

    PERIOD_CHOICES = [
        (1, "Periodo 1"),
        (2, "Periodo 2"),
        (3, "Periodo 3"),
        (4, "Periodo 4"),
    ]

    year = models.PositiveIntegerField(help_text="Año académico")
    period_number = models.PositiveSmallIntegerField(
        choices=PERIOD_CHOICES, help_text="Número de periodo (1-4)"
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
        unique_together = ("year", "period_number")
        ordering = ["-year", "-period_number"]

    def __str__(self) -> str:
        status = " (Cerrado)" if self.is_closed else ""
        return f"{self.year} - Periodo {self.period_number}{status}"


class Subject(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, unique=True)
    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name="subjects")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Enrollment(models.Model):
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="enrollments"
    )
    student = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="enrollments"
    )
    manual_final_grade = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(1.0), MaxValueValidator(5.0)],
        help_text="Nota final manual definida por el profesor (1.00 - 5.00)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("subject", "student")
        indexes = [
            models.Index(fields=["subject", "student"]),
        ]
        ordering = ["student__first_name", "student__last_name", "student__email"]

    def __str__(self) -> str:
        return f"{self.student.email} in {self.subject.code}"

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
            absence_qs = absence_qs.filter(
                date__gte=academic_period.created_at.date(),
            )
            if academic_period.closed_at:
                absence_qs = absence_qs.filter(
                    date__lte=academic_period.closed_at.date(),
                )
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


class Exercise(models.Model):
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="exercises"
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
    deadline = models.DateTimeField(
        null=True, blank=True, help_text="Fecha límite de entrega"
    )
    description = models.TextField(
        blank=True, null=True, help_text="Descripción del ejercicio"
    )
    attachment = models.FileField(
        upload_to="exercises/%Y/%m/%d/",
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

    def __str__(self) -> str:
        return f"{self.subject.code} - {self.name}"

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

    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="results"
    )
    exercise = models.ForeignKey(
        Exercise, on_delete=models.CASCADE, related_name="results"
    )
    status = models.CharField(max_length=10, choices=Status.choices, null=True, blank=True)
    score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(1.0), MaxValueValidator(5.0)],
        help_text="Calificación del ejercicio (1.00 - 5.00)",
    )
    submission_file = models.FileField(
        upload_to="submissions/%Y/%m/%d/",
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
        unique_together = ("enrollment", "exercise")
        indexes = [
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


class CalendarEvent(models.Model):
    class EventType(models.TextChoices):
        EXAM = "EXAM", "Examen"
        CLASS = "CLASS", "Clase"
        OTHER = "OTHER", "Otro"

    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="events"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    event_type = models.CharField(
        max_length=10, choices=EventType.choices, default=EventType.OTHER
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_time"]

    def __str__(self) -> str:
        return f"{self.subject.code} - {self.title}"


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
        help_text="Materia asociada (opcional)",
    )
    category = models.CharField(
        max_length=15,
        choices=Category.choices,
        default=Category.OTHER,
    )
    title = models.CharField(max_length=200)
    description = models.TextField(help_text="Descripción detallada de la observación")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["student", "-created_at"]),
            models.Index(fields=["teacher", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.student.email} - {self.get_category_display()} - {self.title}"


class Absence(models.Model):
    """
    Tracks a single absence for a student in a specific subject.
    Teachers record absences; students and tutors can view them.
    """

    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.CASCADE,
        related_name="absences",
        help_text="Inscripción del estudiante en la materia",
    )
    date = models.DateField(help_text="Fecha de la falta")
    justified = models.BooleanField(
        default=False, help_text="Indica si la falta fue justificada"
    )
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
        unique_together = ("enrollment", "date")
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["enrollment", "-date"]),
        ]

    def __str__(self) -> str:
        status = "Justificada" if self.justified else "Injustificada"
        return (
            f"{self.enrollment.student.email} - "
            f"{self.enrollment.subject.code} - {self.date} ({status})"
        )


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

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="course_notifications"
    )
    notification_type = models.CharField(
        max_length=25, choices=NotificationType.choices
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    link = models.CharField(max_length=500, blank=True, null=True)  # URL to navigate to
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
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

    student = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="bulletins"
    )
    academic_period = models.ForeignKey(
        AcademicPeriod, on_delete=models.CASCADE, related_name="bulletins"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "academic_period")
        ordering = ["-academic_period__year", "-academic_period__period_number"]
        indexes = [
            models.Index(fields=["student", "-created_at"]),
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

    bulletin = models.ForeignKey(
        Bulletin, on_delete=models.CASCADE, related_name="entries"
    )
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
        unique_together = ("bulletin", "enrollment")
        ordering = ["enrollment__subject__name"]

    def __str__(self) -> str:
        return (
            f"{self.bulletin.student.email} - "
            f"{self.enrollment.subject.code}: {self.grade}"
        )
