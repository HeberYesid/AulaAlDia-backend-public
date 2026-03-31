"""Student dashboard and notification views."""

from django.db.models import Count, Prefetch, Q, Sum
from rest_framework import viewsets, permissions, decorators, views
from rest_framework.response import Response

from courses.models import (
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Absence,
)
from courses.serializers import NotificationSerializer
from notifications.models import Notification

from .helpers import (
    _active_tenant_for_request,
    _active_school_year_for_request,
    _filter_queryset_by_school_year_datetime,
    _filter_queryset_by_school_year_period,
    _is_global_support_user,
)


class NotificationViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing user notifications.
    Users can only see their own notifications.
    """

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        """Return notifications for the current user."""
        role = getattr(self.request.user, "role", None)
        active_tenant = _active_tenant_for_request(self.request)

        if active_tenant is None and not _is_global_support_user(self.request.user):
            return Notification.objects.none()

        if role in {"TEACHER", "ADMIN", "TUTOR"} and not _is_global_support_user(
            self.request.user
        ):
            _active_school_year_for_request(
                self.request,
                require_active_school_year=True,
            )

        return Notification.objects.filter(recipient=self.request.user).order_by(
            "-created_at"
        )

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        total_count = queryset.count()

        def _parse_non_negative_int(raw_value, default_value):
            try:
                parsed_value = int(raw_value)
            except (TypeError, ValueError):
                return default_value
            return max(parsed_value, 0)

        limit = _parse_non_negative_int(request.query_params.get("limit"), 100)
        limit = min(limit, 100)
        offset = _parse_non_negative_int(request.query_params.get("offset"), 0)

        paginated_queryset = queryset[offset : offset + limit]
        serializer = self.get_serializer(paginated_queryset, many=True)

        include_meta = str(
            request.query_params.get("include_pagination_meta", "")
        ).lower() in {"1", "true", "yes"}

        next_offset = offset + limit if (offset + limit) < total_count else None

        if include_meta:
            response = Response(
                {
                    "count": total_count,
                    "limit": limit,
                    "offset": offset,
                    "next_offset": next_offset,
                    "results": serializer.data,
                }
            )
        else:
            response = Response(serializer.data)

        response["X-Total-Count"] = str(total_count)
        response["X-Limit"] = str(limit)
        response["X-Offset"] = str(offset)
        response["X-Next-Offset"] = "" if next_offset is None else str(next_offset)
        return response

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

        if active_tenant:
            tenant_q = Q(tenant=active_tenant) | Q(tenant__isnull=True)
        else:
            tenant_q = Q(pk__in=[])

        filtered_results_queryset = _filter_queryset_by_school_year_period(
            StudentExerciseResult.objects.select_related("exercise"),
            active_school_year,
            period_year_lookup="exercise__academic_period__year",
        ).filter(exercise__academic_period__isnull=False)

        # Obtener todas las inscripciones del estudiante
        enrollments_queryset = Enrollment.objects.filter(
            tenant_q,
            student=user,
        ).select_related("subject").prefetch_related(
            Prefetch(
                "results",
                queryset=filtered_results_queryset,
                to_attr="filtered_results",
            ),
            Prefetch(
                "absences",
                queryset=Absence.objects.only("id", "enrollment_id", "justified"),
                to_attr="prefetched_absences",
            ),
        )
        enrollments_queryset = _filter_queryset_by_school_year_datetime(
            enrollments_queryset,
            active_school_year,
            datetime_lookup="created_at",
        )
        enrollments = list(enrollments_queryset)

        # Resumen general
        all_results_queryset = StudentExerciseResult.objects.filter(
            tenant_q,
            enrollment__student=user,
        )
        all_results_queryset = _filter_queryset_by_school_year_period(
            all_results_queryset,
            active_school_year,
            period_year_lookup="exercise__academic_period__year",
        ).filter(exercise__academic_period__isnull=False)

        all_results_summary = all_results_queryset.aggregate(
            total_results=Count("id"),
            graded_count=Count("id", filter=Q(score__isnull=False)),
            submitted_count=Count(
                "id",
                filter=Q(status=StudentExerciseResult.Status.SUBMITTED),
            ),
            score_sum=Sum("score", filter=Q(score__isnull=False)),
        )

        total_results = all_results_summary["total_results"] or 0
        graded_count = all_results_summary["graded_count"] or 0
        submitted_count = all_results_summary["submitted_count"] or 0
        score_sum = float(all_results_summary["score_sum"] or 0)
        average_score = round(score_sum / graded_count, 2) if graded_count > 0 else 0

        all_enrolled_subjects = {
            enrollment.subject_id
            for enrollment in enrollments
            if enrollment.subject_id is not None
        }

        all_subject_exercises = Exercise.objects.filter(
            subject_id__in=all_enrolled_subjects
        ).select_related("subject")
        all_subject_exercises = _filter_queryset_by_school_year_period(
            all_subject_exercises,
            active_school_year,
            period_year_lookup="academic_period__year",
        ).filter(academic_period__isnull=False)
        all_subject_exercises = list(all_subject_exercises)

        exercises_by_subject_id = {}
        for exercise in all_subject_exercises:
            exercises_by_subject_id.setdefault(exercise.subject_id, []).append(exercise)

        # Progreso por materia
        subjects_progress = []
        completed_exercise_ids = set()
        total_absences = 0
        unjustified_absences = 0

        for enrollment in enrollments:
            subject = enrollment.subject

            if subject is None:
                continue

            subject_exercises = exercises_by_subject_id.get(subject.id, [])
            total_exercises = len(subject_exercises)

            results = getattr(enrollment, "filtered_results", [])
            completed_exercises = len(results)

            graded_results = [
                result for result in results if result.score is not None
            ]
            graded_subject_count = len(graded_results)
            submitted_subject_count = sum(
                1
                for result in results
                if result.status == StudentExerciseResult.Status.SUBMITTED
            )
            subject_score_sum = sum(float(result.score) for result in graded_results)
            subject_average_score = (
                round(subject_score_sum / graded_subject_count, 2)
                if graded_subject_count > 0
                else 0
            )

            completed_subject_exercise_ids = {
                result.exercise_id for result in results
            }
            completed_exercise_ids.update(completed_subject_exercise_ids)

            pending_exercises_count = max(
                total_exercises - len(completed_subject_exercise_ids),
                0,
            )

            # Calcular porcentaje de completado
            completion_rate = (
                round((completed_exercises / total_exercises * 100), 1)
                if total_exercises > 0
                else 0
            )

            enrollment_absences = getattr(enrollment, "prefetched_absences", [])
            enrollment_total_absences = len(enrollment_absences)
            enrollment_unjustified_absences = sum(
                1 for absence in enrollment_absences if not absence.justified
            )

            total_absences += enrollment_total_absences
            unjustified_absences += enrollment_unjustified_absences

            subjects_progress.append(
                {
                    "subject_id": subject.id,
                    "subject_name": subject.name,
                    "subject_code": subject.code,
                    "total_exercises": total_exercises,
                    "completed_exercises": completed_exercises,
                    "pending_exercises": pending_exercises_count,
                    "completion_rate": completion_rate,
                    "graded_count": graded_subject_count,
                    "submitted_count": submitted_subject_count,
                    "average_score": subject_average_score,
                    "total_absences": enrollment_total_absences,
                    "unjustified_absences": enrollment_unjustified_absences,
                }
            )

        # Ejercicios pendientes (todos)
        pending_exercises_pool = [
            exercise
            for exercise in all_subject_exercises
            if exercise.id not in completed_exercise_ids
        ]
        pending_exercises_pool.sort(key=lambda exercise: exercise.id, reverse=True)
        pending_exercises_queryset = pending_exercises_pool[:10]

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
        recent_results = all_results_queryset.select_related(
            "exercise__subject", "enrollment__subject"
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

        return Response(
            {
                "summary": {
                    "total_results": total_results,
                    "graded_count": graded_count,
                    "submitted_count": submitted_count,
                    "average_score": average_score,
                    "total_subjects": len(enrollments),
                    "total_pending": len(pending_exercises_pool),
                    "total_absences": total_absences,
                    "unjustified_absences": unjustified_absences,
                },
                "subjects_progress": subjects_progress,
                "pending_exercises": pending_exercises,
                "recent_results": recent_results_data,
            }
        )
