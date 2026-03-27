from django.db import models
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

User = get_user_model()


class GradeLevel(models.Model):
    """Representa el grado base (ej. 6, 7, 8)."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="grade_levels",
    )
    name = models.CharField(max_length=50)
    order = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "name"]
        verbose_name = "Grado Base"
        verbose_name_plural = "Grados Base"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"],
                name="courses_gradelevel_unique_tenant_name",
            )
        ]

    def __str__(self):
        return f"{self.name}"


class CourseSection(models.Model):
    """Representa sección opcional (ej. A, B, C)."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="course_sections",
    )
    name = models.CharField(max_length=50)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Sección de Curso"
        verbose_name_plural = "Secciones de Curso"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "name"],
                name="courses_coursesection_unique_tenant_name",
            )
        ]

    def __str__(self):
        return f"{self.name}"


class Course(models.Model):
    """Representa el curso operativo (ej. 6, 6A, 6B)."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="courses",
    )
    grade_level = models.ForeignKey(
        GradeLevel, on_delete=models.CASCADE, related_name="courses"
    )
    section = models.ForeignKey(
        CourseSection,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="courses",
    )
    display_name = models.CharField(max_length=100)
    academic_period = models.ForeignKey(
        "courses.AcademicPeriod",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operational_courses",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["grade_level__order", "section__name"]
        verbose_name = "Curso"
        verbose_name_plural = "Cursos"
        # Not creating full constraint yet for academic_period null safety, but good enough for now.
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "grade_level", "section"],
                condition=models.Q(academic_period__isnull=True),
                name="courses_course_unique_without_period",
            ),
            models.UniqueConstraint(
                fields=["tenant", "grade_level", "section", "academic_period"],
                name="courses_course_unique_with_period",
            ),
        ]

    def __str__(self):
        return self.display_name


class Curriculum(models.Model):
    """Define una malla curricular reusable."""

    class ScopeType(models.TextChoices):
        TENANT_DEFAULT = "TENANT_DEFAULT", "Malla por defecto de la institución"
        GRADE = "GRADE", "Malla por Grado"
        COURSE = "COURSE", "Malla por Curso"

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="curriculums",
    )
    name = models.CharField(max_length=150)
    scope_type = models.CharField(
        max_length=20, choices=ScopeType.choices, default=ScopeType.GRADE
    )
    grade_level = models.ForeignKey(
        GradeLevel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="curriculums",
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="curriculums",
    )
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Malla Curricular"
        verbose_name_plural = "Mallas Curriculares"

    def clean(self):
        super().clean()
        if self.scope_type == self.ScopeType.GRADE and not self.grade_level:
            raise ValidationError("Debe especificar un grado para una malla por grado.")
        if self.scope_type == self.ScopeType.COURSE and not self.course:
            raise ValidationError("Debe especificar un curso para una malla por curso.")

    def __str__(self):
        return f"{self.name} ({self.get_scope_type_display()})"


class CurriculumSubject(models.Model):
    """Materia dentro de una malla."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="curriculum_subjects",
    )
    curriculum = models.ForeignKey(
        Curriculum, on_delete=models.CASCADE, related_name="subjects"
    )
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=50, blank=True, default="")
    order = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["curriculum", "order", "name"]
        verbose_name = "Materia de Malla"
        verbose_name_plural = "Materias de Malla"
        # Normalized unique constraint omitted in DB schema initially for simplicity, but handled in app logic.

    def __str__(self):
        return f"{self.name} - {self.curriculum.name}"


class CourseSubject(models.Model):
    """Instancia de materia aplicada a un curso específico."""

    tenant = models.ForeignKey(
        "accounts.Tenant",
        on_delete=models.CASCADE,
        related_name="course_subjects",
    )
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="course_subjects"
    )
    curriculum_subject = models.ForeignKey(
        CurriculumSubject, on_delete=models.CASCADE, related_name="course_subjects"
    )
    teacher = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="course_subjects",
    )
    code = models.CharField(max_length=50)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course", "curriculum_subject__order"]
        verbose_name = "Materia Operativa de Curso"
        verbose_name_plural = "Materias Operativas de Curso"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "course", "curriculum_subject"],
                name="courses_coursesubject_unique_tenant_course_curriculmsubject",
            )
        ]

    def __str__(self):
        return (
            f"{self.code} - {self.curriculum_subject.name} ({self.course.display_name})"
        )
