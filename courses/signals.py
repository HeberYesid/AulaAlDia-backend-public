import logging
from django.db.models.signals import post_save, pre_save, post_delete
from django.dispatch import receiver
from django.contrib.auth import get_user_model

from .models import (
    Enrollment,
    StudentExerciseResult,
    Exercise,
    Subject,
    Observation,
    Absence,
    SchoolYear,
)
from notifications.models import Notification

User = get_user_model()
logger = logging.getLogger(__name__)


@receiver(post_save, sender=User)
def enroll_new_student_in_demo(sender, instance, created, **kwargs):
    """Enroll all new users in a demo subject automatically"""
    if kwargs.get("raw", False):
        return

    if created:
        tenant = getattr(instance, "tenant", None)
        if tenant is None:
            return

        # Find or create Demo subject scoped to tenant
        demo_subject = Subject.objects.filter(code="DEMO-101", tenant=tenant).first()

        if not demo_subject:
            teacher = (
                User.objects.filter(tenant=tenant, role=User.Roles.TEACHER, is_active=True)
                .order_by("id")
                .first()
            )
            if teacher is None and instance.role == User.Roles.TEACHER:
                teacher = instance

            if teacher is None:
                return

            # Add missing fields required by the new curriculum models or fix the duplication error
            try:
                demo_subject = Subject.objects.create(
                    name="Materia de Demostración",
                    code="DEMO-101",
                    teacher=teacher,
                    tenant=tenant,
                )
            except Exception:
                # If there's an error during creation, get it instead (maybe concurrent creation)
                demo_subject = Subject.objects.get(code="DEMO-101", tenant=tenant)

            active_school_year = (
                SchoolYear.objects.filter(tenant=tenant, is_active=True)
                .order_by("-start_date")
                .first()
            )
            if active_school_year is None:
                return
            # Create some demo exercises
            Exercise.objects.create(
                subject=demo_subject,
                tenant=tenant,
                academic_period=None,
                name="Ejercicio 1: Bienvenida",
                order=1,
                description="¡Bienvenido a AulaAlDía! Este es un ejercicio de ejemplo para que conozcas la plataforma.",
            )
            Exercise.objects.create(
                subject=demo_subject,
                tenant=tenant,
                academic_period=None,
                name="Ejercicio 2: Tu primer entregable",
                order=2,
                description="Este es otro ejercicio de ejemplo. En una materia real, aquí verías los detalles de la tarea.",
            )

        if demo_subject:
            Enrollment.objects.get_or_create(student=instance, subject=demo_subject)


@receiver(post_save, sender=Enrollment)
def notify_enrollment_created(sender, instance: Enrollment, created: bool, **kwargs):
    """Notify student and teacher when a new enrollment is created"""
    if kwargs.get("raw", False):
        return

    if not created:
        return
    try:
        subject = instance.subject
        course_subject = instance.course_subject

        if subject is not None:
            subject_code = subject.code
            subject_name = subject.name
            teacher = subject.teacher
            link_url = f"/subjects/{subject.id}"
        elif course_subject is not None:
            subject_code = course_subject.code
            subject_name = course_subject.curriculum_subject.name
            teacher = course_subject.teacher
            link_url = f"/course-subjects/{course_subject.id}"
        else:
            return

        # Notify student
        Notification.objects.create(
            recipient=instance.student,
            type=Notification.Type.ENROLLMENT_CREATED,
            title=f"📚 Inscrito en {subject_code}",
            message=(
                f"Has sido inscrito en {subject_name}. "
                f"Profesor: {getattr(teacher, 'email', 'No asignado')}"
            ),
            link_url=link_url,
        )
        # Notify teacher when assigned
        if teacher is not None:
            Notification.objects.create(
                recipient=teacher,
                type=Notification.Type.ENROLLMENT_CREATED,
                title=f"👥 Nuevo estudiante en {subject_code}",
                message=f"{instance.student.email} fue inscrito en tu materia.",
                link_url=link_url,
            )
    except Exception as e:
        # Avoid breaking main flow on notification errors
        logger.error("Error creating enrollment notification: %s", e, exc_info=True)


@receiver(post_save, sender=StudentExerciseResult)
def notify_result_updated(sender, instance: StudentExerciseResult, created: bool, **kwargs):
    """Notify student and teacher when a result is created or updated"""
    if kwargs.get("raw", False):
        return

    try:
        enrollment = instance.enrollment
        subject = enrollment.subject
        course_subject = enrollment.course_subject

        if subject is not None:
            subject_code = subject.code
            teacher = subject.teacher
            link_url = f"/subjects/{subject.id}"
        elif course_subject is not None:
            subject_code = course_subject.code
            teacher = course_subject.teacher
            link_url = f"/course-subjects/{course_subject.id}"
        else:
            return

        if instance.status == "SUBMITTED":
            # Notify Teacher about submission
            if teacher is not None:
                Notification.objects.create(
                    recipient=teacher,
                    type=Notification.Type.GENERAL,  # Fallback as SUBMISSION_CREATED is not in current Type enum for notifications app?
                    title=f"📄 Nueva entrega en {subject_code}",
                    message=(
                        f"El estudiante {enrollment.student.email} ha entregado "
                        f"el ejercicio '{instance.exercise.name}'."
                    ),
                    link_url=link_url,
                )

        if created:
            label = f"nota {instance.score}" if instance.score is not None else "estado registrado"
            # Notify student about new result
            Notification.objects.create(
                recipient=enrollment.student,
                type=Notification.Type.GENERAL,  # Fallback
                title=f"📊 Nuevo resultado en {subject_code}",
                message=f"Ejercicio '{instance.exercise.name}' calificado con {label}.",
                link_url=link_url,
            )
        else:
            label = (
                f"nota {instance.score}"
                if instance.score is not None
                else (instance.status or "actualización")
            )
            # Notify student about result update
            Notification.objects.create(
                recipient=enrollment.student,
                type=Notification.Type.RESULTS_UPDATED,
                title=f"📊 Resultado actualizado en {subject_code}",
                message=f"El ejercicio '{instance.exercise.name}' fue actualizado a {label}.",
                link_url=link_url,
            )
    except Exception as e:
        logger.error("Error creating result notification: %s", e, exc_info=True)


@receiver(post_save, sender=Exercise)
def notify_exercise_created(sender, instance: Exercise, created: bool, **kwargs):
    """Notify enrolled students when a new exercise is created"""
    if kwargs.get("raw", False):
        return

    if not created:
        return
    try:
        subject = instance.subject
        if subject is None:
            return
        enrollments = subject.enrollments.select_related("student").all()

        # Notify all enrolled students
        notifications = []
        for enrollment in enrollments:
            notifications.append(
                Notification(
                    recipient=enrollment.student,
                    type=Notification.Type.GENERAL,  # Fallback
                    title=f"Nuevo ejercicio en {subject.code}",
                    message=f"Se creó el ejercicio '{instance.name}' en {subject.name}.",
                    link_url=f"/subjects/{subject.id}",
                )
            )

        # Bulk create for better performance
        if notifications:
            Notification.objects.bulk_create(notifications)
    except Exception as e:
        logger.error("Error creating exercise notification: %s", e, exc_info=True)


@receiver(post_save, sender=Observation)
def notify_observation_created(sender, instance: Observation, created: bool, **kwargs):
    """Notify student and tutor when a new observation is created"""
    if kwargs.get("raw", False):
        return

    if not created:
        return
    try:
        category_label = instance.get_category_display()
        subject_info = f" en {instance.subject.code}" if instance.subject else ""

        # Notify student
        Notification.objects.create(
            recipient=instance.student,
            type=Notification.Type.OBSERVATION_CREATED,
            title=f"\U0001f4cb Nueva observaci\u00f3n: {category_label}",
            message=f'Tu profesor {instance.teacher.first_name} {instance.teacher.last_name} registr\u00f3 una observaci\u00f3n{subject_info}: "{instance.title}".',
            link_url="/observer",
        )

        # Notify tutor if the student has one assigned
        tutor = getattr(instance.student, "tutor", None)
        if tutor:
            student_name = (
                f"{instance.student.first_name} {instance.student.last_name}".strip()
                or instance.student.email
            )
            Notification.objects.create(
                recipient=tutor,
                type=Notification.Type.OBSERVATION_CREATED,
                title=f"\U0001f4cb Observaci\u00f3n sobre {student_name}",
                message=f'El profesor {instance.teacher.first_name} {instance.teacher.last_name} registr\u00f3 una observaci\u00f3n{subject_info} sobre {student_name}: "{instance.title}".',
                link_url="/observer",
            )
    except Exception as e:
        logger.error("Error creating observation notification: %s", e, exc_info=True)


@receiver(post_save, sender=Absence)
def notify_absence_recorded(sender, instance: Absence, created: bool, **kwargs):
    """Notify student and tutor when an absence is recorded."""
    if kwargs.get("raw", False):
        return

    if not created:
        return
    try:
        enrollment = instance.enrollment
        subject = enrollment.subject
        student = enrollment.student
        justified_label = "Justificada" if instance.justified else "Injustificada"

        # Notify student
        Notification.objects.create(
            recipient=student,
            type=Notification.Type.ABSENCE_RECORDED,
            title=f"\U0001f4cb Falta registrada en {subject.code}",
            message=(
                f"Se registr\u00f3 una falta ({justified_label}) el {instance.date.strftime('%d/%m/%Y')} "
                f"en {subject.name}."
            ),
            link_url="/absences",
        )

        # Notify tutor if the student has one assigned
        tutor = getattr(student, "tutor", None)
        if tutor:
            student_name = f"{student.first_name} {student.last_name}".strip() or student.email
            Notification.objects.create(
                recipient=tutor,
                type=Notification.Type.ABSENCE_RECORDED,
                title=f"\U0001f4cb Falta de {student_name} en {subject.code}",
                message=(
                    f"Se registr\u00f3 una falta ({justified_label}) el {instance.date.strftime('%d/%m/%Y')} "
                    f"para {student_name} en {subject.name}."
                ),
                link_url="/absences",
            )
    except Exception as e:
        logger.error("Error creating absence notification: %s", e, exc_info=True)


@receiver(pre_save, sender=Exercise)
def cleanup_replaced_exercise_attachment(sender, instance: Exercise, **kwargs):
    """Delete previous attachment file when a new one replaces it."""
    if kwargs.get("raw", False):
        return

    if not instance.pk:
        return

    previous = Exercise.objects.filter(pk=instance.pk).only("attachment").first()
    if not previous or not previous.attachment:
        return

    previous_name = previous.attachment.name
    current_name = instance.attachment.name if instance.attachment else None

    if previous_name and previous_name != current_name:
        previous.attachment.delete(save=False)


@receiver(pre_save, sender=StudentExerciseResult)
def cleanup_replaced_submission_file(sender, instance: StudentExerciseResult, **kwargs):
    """Delete previous submission file when a new one replaces it."""
    if kwargs.get("raw", False):
        return

    if not instance.pk:
        return

    previous = StudentExerciseResult.objects.filter(pk=instance.pk).only("submission_file").first()
    if not previous or not previous.submission_file:
        return

    previous_name = previous.submission_file.name
    current_name = instance.submission_file.name if instance.submission_file else None

    if previous_name and previous_name != current_name:
        previous.submission_file.delete(save=False)


@receiver(post_delete, sender=Exercise)
def cleanup_deleted_exercise_attachment(sender, instance: Exercise, **kwargs):
    """Delete attachment file when exercise is deleted."""
    if kwargs.get("raw", False):
        return

    if instance.attachment:
        instance.attachment.delete(save=False)


@receiver(post_delete, sender=StudentExerciseResult)
def cleanup_deleted_submission_file(sender, instance: StudentExerciseResult, **kwargs):
    """Delete submission file when result is deleted."""
    if kwargs.get("raw", False):
        return

    if instance.submission_file:
        instance.submission_file.delete(save=False)
