"""Student dashboard and notification views."""

from rest_framework import viewsets, permissions, status, decorators, views
from rest_framework.response import Response

from courses.models import (
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Absence,
    Notification,
)
from courses.serializers import NotificationSerializer

from .helpers import (
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_datetime,
    _filter_queryset_by_school_year_period,
    _tenant_scope_or_none,
)


class NotificationViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing user notifications.
    Users can only see their own notifications.
    """

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        """Return notifications for the current user"""
        role = getattr(self.request.user, "role", None)
        require_active_tenant = (
            role in {"TEACHER", "ADMIN", "TUTOR"}
            and self.action
            in {"list", "mark_all_read", "mark_read", "unread_count", "delete_all"}
        )
        qs = Notification.objects.filter(user=self.request.user)
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
            require_active_school_year=True,
        )
        active_school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        qs = _filter_queryset_by_school_year_datetime(
            qs,
            active_school_year,
            datetime_lookup="created_at",
        )
        return qs.order_by("-created_at")

    def get_permissions(self):
        # Users can only list and update their own notifications
        return super().get_permissions()

    @decorators.action(detail=False, methods=["post"], url_path="mark-all-read")
    def mark_all_read(self, request):
        """Mark all notifications as read for current user"""
        updated = self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response(
            {
                "message": f"{updated} notificaciones marcadas como le\u00eddas",
                "updated_count": updated,
            }
        )

    @decorators.action(detail=True, methods=["post"], url_path="mark-read")
    def mark_read(self, request, pk=None):
        """Mark a single notification as read"""
        notification = self.get_object()
        notification.is_read = True
        notification.save(update_fields=["is_read"])
        return Response(
            {
                "message": "Notificación marcada como leída",
                "notification": NotificationSerializer(notification).data,
            }
        )

    @decorators.action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        """Get count of unread notifications"""
        count = self.get_queryset().filter(is_read=False).count()
        return Response({"unread_count": count})

    @decorators.action(detail=False, methods=["post"], url_path="delete-all")
    def delete_all(self, request):
        """Delete all notifications for current user"""
        queryset = self.get_queryset()
        count = queryset.count()
        queryset.delete()
        return Response(
            {"message": f"{count} notificaciones eliminadas", "deleted": count}
        )


class StudentDashboardView(views.APIView):
    """Dashboard personalizado para estudiantes"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        """
        Obtener dashboard del estudiante con:
        - Progreso por materia
        - Ejercicios pendientes
        - Estadísticas generales
        """
        user = request.user
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )

        # Permitir a todos los usuarios ver el dashboard de estudiante
        # para propósitos de prueba de la plataforma
        # if user.role != "STUDENT":
        #     return Response(
        #         {"detail": "Esta sección es exclusiva para estudiantes."},
        #         status=status.HTTP_403_FORBIDDEN,
        #     )

        active_tenant = _active_tenant_for_request(request)
        from django.db.models import Q

        if active_tenant:
            tenant_q = Q(tenant=active_tenant) | Q(tenant__isnull=True)
        else:
            tenant_q = Q(pk__in=[])

        # Obtener todas las inscripciones del estudiante
        enrollments = Enrollment.objects.filter(
            tenant_q,
            student=user,
        ).select_related("subject")
        enrollments = _filter_queryset_by_school_year_datetime(
            enrollments,
            active_school_year,
            datetime_lookup="created_at",
        )

        # Resumen general
        all_results = StudentExerciseResult.objects.filter(
            tenant_q,
            enrollment__student=user,
        )
        all_results = _filter_queryset_by_school_year_period(
            all_results,
            active_school_year,
            period_year_lookup="exercise__academic_period__year",
        ).filter(exercise__academic_period__isnull=False)
        total_results = all_results.count()
        graded_count = all_results.filter(score__isnull=False).count()
        submitted_count = all_results.filter(
            status=StudentExerciseResult.Status.SUBMITTED
        ).count()
        score_sum = sum(
            float(result.score) for result in all_results if result.score is not None
        )
        average_score = round(score_sum / graded_count, 2) if graded_count > 0 else 0

        # Progreso por materia
        subjects_progress = []
        for enrollment in enrollments:
            subject = enrollment.subject

            # Obtener todos los ejercicios de la materia
            all_exercises = Exercise.objects.filter(subject=subject)
            all_exercises = _filter_queryset_by_school_year_period(
                all_exercises,
                active_school_year,
                period_year_lookup="academic_period__year",
            ).filter(academic_period__isnull=False)
            total_exercises = all_exercises.count()

            # Obtener resultados del estudiante en esta materia
            results = StudentExerciseResult.objects.filter(enrollment=enrollment)
            results = _filter_queryset_by_school_year_period(
                results,
                active_school_year,
                period_year_lookup="exercise__academic_period__year",
            ).filter(exercise__academic_period__isnull=False)
            completed_exercises = results.count()

            graded_subject_count = results.filter(score__isnull=False).count()
            submitted_subject_count = results.filter(
                status=StudentExerciseResult.Status.SUBMITTED
            ).count()
            subject_score_sum = sum(
                float(result.score) for result in results if result.score is not None
            )
            subject_average_score = (
                round(subject_score_sum / graded_subject_count, 2)
                if graded_subject_count > 0
                else 0
            )

            # Calcular porcentaje de completado
            completion_rate = (
                round((completed_exercises / total_exercises * 100), 1)
                if total_exercises > 0
                else 0
            )

            # Ejercicios pendientes de esta materia
            completed_exercise_ids = results.values_list("exercise_id", flat=True)
            pending_exercises = all_exercises.exclude(id__in=completed_exercise_ids)

            subjects_progress.append(
                {
                    "subject_id": subject.id,
                    "subject_name": subject.name,
                    "subject_code": subject.code,
                    "total_exercises": total_exercises,
                    "completed_exercises": completed_exercises,
                    "pending_exercises": pending_exercises.count(),
                    "completion_rate": completion_rate,
                    "graded_count": graded_subject_count,
                    "submitted_count": submitted_subject_count,
                    "average_score": subject_average_score,
                    "total_absences": enrollment.absences.count(),
                    "unjustified_absences": enrollment.absences.filter(
                        justified=False
                    ).count(),
                }
            )

        # Ejercicios pendientes (todos)
        all_enrolled_subjects = enrollments.values_list("subject_id", flat=True)
        all_subject_exercises = Exercise.objects.filter(
            subject_id__in=all_enrolled_subjects
        ).select_related("subject")
        all_subject_exercises = _filter_queryset_by_school_year_period(
            all_subject_exercises,
            active_school_year,
            period_year_lookup="academic_period__year",
        ).filter(academic_period__isnull=False)
        completed_exercise_ids = all_results.values_list("exercise_id", flat=True)
        pending_exercises_queryset = all_subject_exercises.exclude(
            id__in=completed_exercise_ids
        ).order_by("-id")[:10]

        pending_exercises = []
        for exercise in pending_exercises_queryset:
            pending_exercises.append(
                {
                    "id": exercise.id,
                    "name": exercise.name,
                    "subject_name": exercise.subject.name,
                    "subject_code": exercise.subject.code,
                    "subject_id": exercise.subject.id,
                    "deadline": exercise.deadline.strftime("%d/%m/%Y %H:%M")
                    if exercise.deadline
                    else None,
                }
            )

        # Últimos resultados
        recent_results = all_results.select_related(
            "exercise__subject", "enrollment"
        ).order_by("-created_at")[:5]
        recent_results_data = []
        for result in recent_results:
            recent_results_data.append(
                {
                    "id": result.id,
                    "exercise_name": result.exercise.name,
                    "subject_name": result.enrollment.subject.name,
                    "status": result.status,
                    "score": result.score,
                    "comment": result.comment or "",
                    "created_at": result.created_at.strftime("%d/%m/%Y %H:%M"),
                }
            )

        # Respuesta
        # Total absence stats across all subjects
        total_absences = sum(
            Absence.objects.filter(enrollment=e).count() for e in enrollments
        )
        unjustified_absences = sum(
            Absence.objects.filter(enrollment=e, justified=False).count()
            for e in enrollments
        )

        return Response(
            {
                "summary": {
                    "total_results": total_results,
                    "graded_count": graded_count,
                    "submitted_count": submitted_count,
                    "average_score": average_score,
                    "total_subjects": enrollments.count(),
                    "total_pending": pending_exercises_queryset.count(),
                    "total_absences": total_absences,
                    "unjustified_absences": unjustified_absences,
                },
                "subjects_progress": subjects_progress,
                "pending_exercises": pending_exercises,
                "recent_results": recent_results_data,
            }
        )
