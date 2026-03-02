from __future__ import annotations
import csv

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model

from rest_framework import viewsets, permissions, status, decorators, parsers, views
from rest_framework.response import Response

from accounts.ratelimit import ratelimit_upload
from django.utils.decorators import method_decorator
from drf_spectacular.utils import extend_schema, OpenApiTypes, inline_serializer
from rest_framework import serializers

from .models import (
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Notification,
    CalendarEvent,
    Observation,
    Absence,
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
)
from .serializers import (
    SubjectSerializer,
    EnrollmentSerializer,
    ExerciseSerializer,
    StudentExerciseResultSerializer,
    CSVUploadSerializer,
    NotificationSerializer,
    CalendarEventSerializer,
    ObservationSerializer,
    AbsenceSerializer,
    AcademicPeriodSerializer,
    BulletinSerializer,
    BulletinListSerializer,
)
from .permissions import (
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
    IsAdmin,
)
from .ai_service import generate_grading_feedback, grade_submission
from .services import process_enrollments_csv, process_results_csv
from .validators import validate_file_content

User = get_user_model()


def _is_tutor(user):
    return getattr(user, "role", None) == "TUTOR"


def _get_tutor_student_ids(user):
    return User.objects.filter(role="STUDENT", tutor=user).values_list("id", flat=True)


class SubjectViewSet(viewsets.ModelViewSet):
    serializer_class = SubjectSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        # Annotate to avoid N+1 queries when getting enrollments_count
        qs = Subject.objects.select_related("teacher").prefetch_related("enrollments")

        if getattr(user, "role", None) == "ADMIN":
            return qs
        if getattr(user, "role", None) == "TEACHER":
            return qs.filter(teacher=user)
        if _is_tutor(user):
            return qs.filter(enrollments__student__tutor=user).distinct()
        # Students: subjects where enrolled
        return qs.filter(enrollments__student=user).distinct()

    def get_permissions(self):
        if self.action in [
            "create",
            "update",
            "partial_update",
            "destroy",
            "upload_enrollments_csv",
            "upload_results_csv",
        ]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    @extend_schema(
        methods=["GET"],
        summary="List enrollments for a subject",
        description="Returns a list of students enrolled in the subject.",
        responses={200: EnrollmentSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        summary="Enroll a student",
        description="Enroll a student in the subject.",
        request=EnrollmentSerializer,
        responses={201: EnrollmentSerializer},
    )
    @decorators.action(detail=True, methods=["get", "post"], url_path="enrollments")
    def enrollments(self, request, pk=None):
        subject = self.get_object()
        if request.method == "GET":
            enrollments = subject.enrollments.select_related("student")
            if _is_tutor(request.user):
                enrollments = enrollments.filter(student__tutor=request.user)
            data = [
                {
                    "id": e.id,
                    "student": {
                        "id": e.student.id,
                        "email": e.student.email,
                        "first_name": e.student.first_name,
                        "last_name": e.student.last_name,
                    },
                    "created_at": e.created_at,
                }
                for e in enrollments
            ]
            return Response(data)
        else:
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )
            serializer = EnrollmentSerializer(
                data=request.data, context={"request": request, "subject": subject}
            )
            serializer.is_valid(raise_exception=True)
            enrollment = serializer.save()
            return Response(
                EnrollmentSerializer(enrollment).data, status=status.HTTP_201_CREATED
            )

    @extend_schema(
        summary="Upload enrollments via CSV",
        description="Upload a CSV file to bulk enroll students. Required columns: email. Optional: first_name, last_name.",
        request=CSVUploadSerializer,
        responses={
            200: inline_serializer(
                name="EnrollmentCSVResponse",
                fields={
                    "created": serializers.IntegerField(),
                    "existed": serializers.IntegerField(),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            )
        },
    )
    @decorators.action(
        detail=True,
        methods=["post"],
        url_path="enrollments/upload-csv",
        parser_classes=[parsers.MultiPartParser],
    )
    @method_decorator(ratelimit_upload)
    def upload_enrollments_csv(self, request, pk=None):
        subject = self.get_object()
        file_serializer = CSVUploadSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)

        try:
            result = process_enrollments_csv(
                subject, file_serializer.validated_data["file"]
            )
            return Response(result)
        except Exception as e:
            # If it's a specific validation error from the service
            if hasattr(e, "detail"):
                return Response(e.detail, status=400)
            # Generic error fallback (though validation errors are preferred)
            return Response({"detail": str(e)}, status=400)

    @extend_schema(
        summary="Get subject dashboard",
        description="Returns aggregated stats and grades for the subject.",
        responses={
            200: inline_serializer(
                name="SubjectDashboardResponse",
                fields={
                    "subject_id": serializers.IntegerField(),
                    "subject_code": serializers.CharField(),
                    "subject_name": serializers.CharField(),
                    "total_exercises": serializers.IntegerField(),
                    "enrollments": serializers.ListField(child=serializers.DictField()),
                    "aggregates": serializers.DictField(),
                },
            )
        },
    )
    @decorators.action(detail=True, methods=["get"], url_path="dashboard")
    def dashboard(self, request, pk=None):
        subject = self.get_object()
        exercises_count = subject.exercises.count()
        enrollments = subject.enrollments.select_related("student").all()
        if _is_tutor(request.user):
            enrollments = enrollments.filter(student__tutor=request.user)

        items = []
        grades = []
        greens = yellows = reds = totals = 0
        for e in enrollments:
            s = e.stats()
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "total": s["total"],
                    "green": s["green"],
                    "yellow": s["yellow"],
                    "red": s["red"],
                    "grade": s["grade"],
                    "semaphore": s["semaphore"],
                }
            )
            grades.append(s["grade"])
            greens += s["green"]
            yellows += s["yellow"]
            reds += s["red"]
            totals += s["total"]

        aggregates = {
            "avg_grade": round(sum(grades) / len(grades), 2) if grades else 0.0,
            "pct_green": round(100.0 * greens / totals, 2) if totals else 0.0,
            "pct_yellow": round(100.0 * yellows / totals, 2) if totals else 0.0,
            "pct_red": round(100.0 * reds / totals, 2) if totals else 0.0,
        }
        return Response(
            {
                "subject_id": subject.id,
                "subject_code": subject.code,
                "subject_name": subject.name,
                "total_exercises": exercises_count,
                "enrollments": items,
                "aggregates": aggregates,
            }
        )

    @extend_schema(
        summary="Export results CSV",
        description="Download a CSV with all student grades and stats.",
        responses={(200, "text/csv"): OpenApiTypes.BINARY},
    )
    @decorators.action(detail=True, methods=["get"], url_path="export-csv")
    def export_csv(self, request, pk=None):
        subject = self.get_object()
        # Prepare CSV with header: student_email, total, green, yellow, red, grade
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="{subject.code}_consolidado.csv"'
        )

        writer = csv.writer(response)
        writer.writerow(["student_email", "total", "green", "yellow", "red", "grade"])
        enrollments = subject.enrollments.select_related("student").all()
        if _is_tutor(request.user):
            enrollments = enrollments.filter(student__tutor=request.user)
        for e in enrollments:
            s = e.stats()
            writer.writerow(
                [
                    e.student.email,
                    s["total"],
                    s["green"],
                    s["yellow"],
                    s["red"],
                    s["grade"],
                ]
            )
        return response

    @extend_schema(
        summary="Upload results via CSV",
        description="Upload a CSV file to bulk upload results. Required columns: student_email, exercise_name, status.",
        request=CSVUploadSerializer,
        responses={
            200: inline_serializer(
                name="ResultsCSVResponse",
                fields={
                    "created": serializers.IntegerField(),
                    "updated": serializers.IntegerField(),
                    "skipped": serializers.IntegerField(),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            )
        },
    )
    @decorators.action(
        detail=True,
        methods=["post"],
        url_path="results/upload-csv",
        parser_classes=[parsers.MultiPartParser],
    )
    @method_decorator(ratelimit_upload)
    def upload_results_csv(self, request, pk=None):
        subject = self.get_object()
        file_serializer = CSVUploadSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        try:
            result = process_results_csv(
                subject, file_serializer.validated_data["file"]
            )
            return Response(result)
        except Exception as e:
            if hasattr(e, "detail"):
                return Response(e.detail, status=400)
            return Response({"detail": str(e)}, status=400)


class ExerciseViewSet(viewsets.ModelViewSet):
    serializer_class = ExerciseSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = Exercise.objects.select_related("subject", "subject__teacher")

        if getattr(user, "role", None) == "ADMIN":
            filtered_qs = qs
        elif getattr(user, "role", None) == "TEACHER":
            filtered_qs = qs.filter(subject__teacher=user)
        elif _is_tutor(user):
            filtered_qs = qs.filter(
                subject__enrollments__student__tutor=user
            ).distinct()
        else:
            filtered_qs = qs.filter(subject__enrollments__student=user).distinct()

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            filtered_qs = filtered_qs.filter(subject_id=subject_id)

        return filtered_qs

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    @extend_schema(
        summary="Submit exercise solution",
        description="Submit a solution file or text.",
        request=inline_serializer(
            name="SubmissionRequest",
            fields={
                "submission_file": serializers.FileField(required=False),
                "submission_text": serializers.CharField(required=False),
            },
        ),
        responses={200: StudentExerciseResultSerializer},
    )
    @decorators.action(
        detail=True,
        methods=["post"],
        url_path="submit",
        parser_classes=[parsers.MultiPartParser, parsers.JSONParser],
    )
    @method_decorator(ratelimit_upload)
    def submit_solution(self, request, pk=None):
        exercise = self.get_object()
        user = request.user

        if getattr(user, "role", None) != "STUDENT":
            return Response(
                {"detail": "Solo estudiantes pueden enviar soluciones."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Verify user is a student enrolled in the subject
        try:
            enrollment = Enrollment.objects.get(subject=exercise.subject, student=user)
        except Enrollment.DoesNotExist:
            return Response(
                {"detail": "No estás inscrito en esta materia."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get or create result
        result, created = StudentExerciseResult.objects.get_or_create(
            enrollment=enrollment, exercise=exercise, defaults={"status": "SUBMITTED"}
        )

        submission_file = request.FILES.get("submission_file")
        submission_text = request.data.get("submission_text")

        if not submission_file and not submission_text:
            return Response(
                {"detail": "Debes proporcionar un archivo o texto de solución."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if submission_file:
            # Validate magic bytes
            try:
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
                validate_file_content(submission_file, allowed_types=allowed)
            except Exception as e:
                # Check if e is ValidationError (has .detail) or not
                if hasattr(e, "detail"):
                    return Response(
                        {"detail": e.detail}, status=status.HTTP_400_BAD_REQUEST
                    )
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

            # Validate file size (1MB = 1024 * 1024 bytes)
            if submission_file.size > 1024 * 1024:
                return Response(
                    {"detail": "El archivo excede el tamaño máximo de 1MB."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            result.submission_file = submission_file

        if submission_text:
            if len(submission_text) > 5000:
                return Response(
                    {"detail": "El texto excede el límite de 5000 caracteres."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            result.submission_text = submission_text

        result.status = "SUBMITTED"
        result.save()

        # AI Auto-Grading
        try:
            file_handle = None
            file_name = None

            if result.submission_file:
                file_handle = result.submission_file.open("rb")
                file_name = result.submission_file.name

            grading_result = grade_submission(
                exercise_description=exercise.description,
                submission_file=file_handle,
                submission_file_name=file_name,
                submission_text=result.submission_text,
            )

            if file_handle:
                file_handle.close()

            result.status = grading_result["status"]
            result.comment = grading_result["feedback"]
            result.save()

            # Notify Teacher about AI grading
            Notification.objects.create(
                user=exercise.subject.teacher,
                notification_type=Notification.NotificationType.GENERAL,
                title=f"🤖 IA Calificó: {exercise.name}",
                message=f"La IA asignó {result.get_status_display()} a {enrollment.student.email}. Revisa si es correcto.",
                link=f"/subjects/{exercise.subject.id}",
            )

        except Exception as e:
            print(f"Auto-grading failed: {e}")
            # Keep as SUBMITTED if AI fails

        return Response(StudentExerciseResultSerializer(result).data)


class EnrollmentResultsView(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        summary="List enrollment results",
        description="Get all exercise results for a specific enrollment.",
        responses={
            200: inline_serializer(
                name="EnrollmentResultsResponse",
                fields={
                    "enrollment_id": serializers.IntegerField(),
                    "student_email": serializers.EmailField(),
                    "results": serializers.ListField(child=serializers.DictField()),
                    "stats": serializers.DictField(),
                },
            )
        },
    )
    @decorators.action(detail=True, methods=["get"], url_path="results")
    def list_results(self, request, pk=None):
        enrollment = get_object_or_404(Enrollment, pk=pk)
        user = request.user
        # permissions: student owner, subject teacher, or admin
        allowed = (
            getattr(user, "role", None) == "ADMIN"
            or (
                getattr(user, "role", None) == "TEACHER"
                and enrollment.subject.teacher_id == user.id
            )
            or (_is_tutor(user) and enrollment.student.tutor_id == user.id)
            or enrollment.student_id == user.id
        )
        if not allowed:
            return Response({"detail": "No autorizado."}, status=403)

        results = StudentExerciseResult.objects.filter(
            enrollment=enrollment
        ).select_related("exercise")
        data = [
            {
                "exercise_id": r.exercise_id,
                "exercise_name": r.exercise.name,
                "status": r.status,
                "updated_at": r.updated_at,
            }
            for r in results
        ]
        return Response(
            {
                "enrollment_id": enrollment.id,
                "student_email": enrollment.student.email,
                "results": data,
                "stats": enrollment.stats(),
            }
        )


class StudentExerciseResultViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing individual student exercise results.
    Allows teachers and admins to create and update result status.
    """

    serializer_class = StudentExerciseResultSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = StudentExerciseResult.objects.select_related(
            "enrollment__student",
            "enrollment__subject",
            "enrollment__subject__teacher",
            "exercise",
        )

        # Filter by subject if provided
        subject_id = self.request.query_params.get("subject")
        if subject_id:
            qs = qs.filter(enrollment__subject_id=subject_id)

        # Permission filtering
        if getattr(user, "role", None) == "ADMIN":
            return qs
        if getattr(user, "role", None) == "TEACHER":
            return qs.filter(enrollment__subject__teacher=user)
        if _is_tutor(user):
            return qs.filter(enrollment__student__tutor=user)
        # Students can only see their own results
        return qs.filter(enrollment__student=user)

    def create(self, request, *args, **kwargs):
        """Create a new result for a student-exercise pair"""
        user = request.user
        user_role = getattr(user, "role", None)

        # Only teachers and admins can create results
        if user_role not in ["ADMIN", "TEACHER"]:
            return Response(
                {
                    "detail": "Solo profesores y administradores pueden crear resultados."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get enrollment and exercise from request
        enrollment_id = request.data.get("enrollment")
        exercise_id = request.data.get("exercise")
        result_status = request.data.get("status")
        comment = request.data.get("comment", "")

        if not enrollment_id or not exercise_id or not result_status:
            return Response(
                {"detail": "enrollment, exercise y status son requeridos."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            enrollment = Enrollment.objects.select_related("subject").get(
                id=enrollment_id
            )
            exercise = Exercise.objects.get(id=exercise_id)
        except Enrollment.DoesNotExist:
            return Response(
                {"detail": "Inscripción no encontrada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exercise.DoesNotExist:
            return Response(
                {"detail": "Ejercicio no encontrado."}, status=status.HTTP_404_NOT_FOUND
            )

        # Verify the exercise belongs to the same subject as enrollment
        if exercise.subject_id != enrollment.subject_id:
            return Response(
                {"detail": "El ejercicio no pertenece a la materia del estudiante."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Teachers can only create results for their own subjects
        if user_role == "TEACHER":
            if enrollment.subject.teacher_id != user.id:
                return Response(
                    {
                        "detail": "No tienes permiso para crear resultados en esta materia."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Check if result already exists
        existing = StudentExerciseResult.objects.filter(
            enrollment=enrollment, exercise=exercise
        ).first()
        if existing:
            return Response(
                {
                    "detail": "Ya existe un resultado para este estudiante y ejercicio. Usa PATCH para actualizarlo.",
                    "existing_result_id": existing.id,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Create the result
        result = StudentExerciseResult.objects.create(
            enrollment=enrollment,
            exercise=exercise,
            status=result_status,
            comment=comment,
        )

        serializer = self.get_serializer(result)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """Update a result status"""
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        # Verify user can modify this result
        user = request.user
        user_role = getattr(user, "role", None)

        # Only teachers and admins can edit
        if user_role not in ["ADMIN", "TEACHER"]:
            return Response(
                {
                    "detail": "Solo profesores y administradores pueden editar resultados."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # Teachers can only edit results from their own subjects
        if user_role == "TEACHER":
            if instance.enrollment.subject.teacher_id != user.id:
                return Response(
                    {
                        "detail": "No tienes permiso para modificar resultados de esta materia."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        return Response(serializer.data)

    def partial_update(self, request, *args, **kwargs):
        """Handle PATCH requests"""
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    @decorators.action(detail=False, methods=["post"], url_path="generate-ai-feedback")
    def generate_ai_feedback(self, request):
        """
        Generate AI feedback for a result.
        Expects: {
            "exercise_id": int,
            "status": "GREEN"|"YELLOW"|"RED",
            "current_comment": "..." (optional),
            "student_email": "..." (optional, for context)
        }
        """
        user = request.user
        if getattr(user, "role", None) not in ["ADMIN", "TEACHER"]:
            return Response(
                {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
            )

        exercise_id = request.data.get("exercise_id")
        result_status = request.data.get("status")
        current_comment = request.data.get("current_comment")
        student_email = request.data.get("student_email", "student@example.com")

        if not exercise_id or not result_status:
            return Response(
                {"detail": "Faltan datos requeridos (exercise_id, status)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        exercise = get_object_or_404(Exercise, pk=exercise_id)

        # Check permission (teacher owns subject)
        if getattr(user, "role", None) == "TEACHER":
            if exercise.subject.teacher_id != user.id:
                return Response(
                    {"detail": "No tienes permiso para esta materia."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Try to find the student result to get the submission file
        submission_file = None
        submission_file_name = None
        try:
            # Find the student user first
            student_user = User.objects.get(email=student_email)
            # Find the enrollment
            enrollment = Enrollment.objects.get(
                subject=exercise.subject, student=student_user
            )
            # Find the result
            result = StudentExerciseResult.objects.get(
                enrollment=enrollment, exercise=exercise
            )
            if result.submission_file:
                submission_file = result.submission_file.open("rb")
                submission_file_name = result.submission_file.name
        except (
            User.DoesNotExist,
            Enrollment.DoesNotExist,
            StudentExerciseResult.DoesNotExist,
        ):
            pass  # No submission file found, proceed without it

        try:
            feedback = generate_grading_feedback(
                exercise_description=exercise.description or exercise.name,
                student_email=student_email,
                status=result_status,
                current_comment=current_comment,
                submission_file=submission_file,
                submission_file_name=submission_file_name,
            )
            return Response({"feedback": feedback})
        except Exception as e:
            import traceback

            traceback.print_exc()
            return Response(
                {"detail": f"Error interno: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        finally:
            if submission_file:
                submission_file.close()


class MyEnrollmentsView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if getattr(user, "role", None) not in ["STUDENT", "TUTOR"]:
            return Response({"detail": "No autorizado."}, status=403)
        if getattr(user, "role", None) == "TUTOR":
            enrollments = Enrollment.objects.filter(student__tutor=user).select_related(
                "subject", "student"
            )
        else:
            enrollments = Enrollment.objects.filter(student=user).select_related(
                "subject", "student"
            )
        items = []
        for e in enrollments:
            items.append(
                {
                    "enrollment_id": e.id,
                    "student_email": e.student.email,
                    "student_name": f"{e.student.first_name} {e.student.last_name}".strip(),
                    "subject_id": e.subject.id,
                    "subject_code": e.subject.code,
                    "subject_name": e.subject.name,
                    "stats": e.stats(),
                }
            )
        return Response({"enrollments": items})


class NotificationViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing user notifications.
    Users can only see their own notifications.
    """

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        """Return notifications for the current user"""
        return Notification.objects.filter(user=self.request.user).order_by(
            "-created_at"
        )

    def get_permissions(self):
        # Users can only list and update their own notifications
        return super().get_permissions()

    @decorators.action(detail=False, methods=["post"], url_path="mark-all-read")
    def mark_all_read(self, request):
        """Mark all notifications as read for current user"""
        updated = Notification.objects.filter(user=request.user, is_read=False).update(
            is_read=True
        )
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
        count = Notification.objects.filter(user=request.user, is_read=False).count()
        return Response({"unread_count": count})

    @decorators.action(detail=False, methods=["post"], url_path="delete-all")
    def delete_all(self, request):
        """Delete all notifications for current user"""
        count = Notification.objects.filter(user=request.user).count()
        Notification.objects.filter(user=request.user).delete()
        return Response(
            {"message": f"{count} notificaciones eliminadas", "deleted": count}
        )


class StudentDashboardView(views.APIView):
    """Dashboard personalizado para estudiantes"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        """
        Obtener dashboard del estudiante con:
        - Resumen de resultados (verde, amarillo, rojo)
        - Progreso por materia
        - Ejercicios pendientes
        - Estadísticas generales
        """
        user = request.user

        if user.role != "STUDENT":
            return Response(
                {"error": "Este endpoint es solo para estudiantes"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Obtener todas las inscripciones del estudiante
        enrollments = Enrollment.objects.filter(student=user).select_related("subject")

        # Resumen general
        all_results = StudentExerciseResult.objects.filter(enrollment__student=user)
        total_results = all_results.count()
        green_count = all_results.filter(status="GREEN").count()
        yellow_count = all_results.filter(status="YELLOW").count()
        red_count = all_results.filter(status="RED").count()

        # Calcular porcentaje de éxito
        success_rate = (
            round((green_count / total_results * 100), 1) if total_results > 0 else 0
        )

        # Progreso por materia
        subjects_progress = []
        for enrollment in enrollments:
            subject = enrollment.subject

            # Obtener todos los ejercicios de la materia
            all_exercises = Exercise.objects.filter(subject=subject)
            total_exercises = all_exercises.count()

            # Obtener resultados del estudiante en esta materia
            results = StudentExerciseResult.objects.filter(enrollment=enrollment)
            completed_exercises = results.count()

            # Contar por estado
            green = results.filter(status="GREEN").count()
            yellow = results.filter(status="YELLOW").count()
            red = results.filter(status="RED").count()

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
                    "green_count": green,
                    "yellow_count": yellow,
                    "red_count": red,
                    "success_rate": round((green / completed_exercises * 100), 1)
                    if completed_exercises > 0
                    else 0,
                    "total_absences": enrollment.absences.count(),
                    "unjustified_absences": enrollment.absences.filter(justified=False).count(),
                }
            )

        # Ejercicios pendientes (todos)
        all_enrolled_subjects = enrollments.values_list("subject_id", flat=True)
        all_subject_exercises = Exercise.objects.filter(
            subject_id__in=all_enrolled_subjects
        ).select_related("subject")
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
                    "green_count": green_count,
                    "yellow_count": yellow_count,
                    "red_count": red_count,
                    "success_rate": success_rate,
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


class CalendarViewSet(viewsets.ModelViewSet):
    serializer_class = CalendarEventSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if getattr(user, "role", None) == "ADMIN":
            return CalendarEvent.objects.all()
        if getattr(user, "role", None) == "TEACHER":
            return CalendarEvent.objects.filter(subject__teacher=user)
        if _is_tutor(user):
            return CalendarEvent.objects.filter(
                subject__enrollments__student__tutor=user
            ).distinct()
        # Students: events for enrolled subjects
        return CalendarEvent.objects.filter(
            subject__enrollments__student=user
        ).distinct()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
                IsOwnerTeacherOrAdmin(),
            ]
        return super().get_permissions()

    def perform_create(self, serializer):
        # Ensure teacher owns the subject
        subject = serializer.validated_data["subject"]
        if self.request.user.role not in ["ADMIN", "TEACHER"]:
            raise permissions.PermissionDenied("No tienes permisos para crear eventos.")
        if self.request.user.role == "TEACHER" and subject.teacher != self.request.user:
            raise permissions.PermissionDenied(
                "No puedes crear eventos para materias que no enseñas."
            )
        serializer.save()

    @decorators.action(detail=False, methods=["get"])
    def all_events(self, request):
        """
        Returns combined list of CalendarEvents and Exercises (as deadlines)
        """
        user = request.user
        start_date = request.query_params.get("start")
        end_date = request.query_params.get("end")
        subject_id = request.query_params.get("subject")

        # 1. Get CalendarEvents
        events_qs = self.get_queryset()
        if start_date:
            events_qs = events_qs.filter(start_time__gte=start_date)
        if end_date:
            events_qs = events_qs.filter(end_time__lte=end_date)
        if subject_id:
            events_qs = events_qs.filter(subject_id=subject_id)

        # 2. Get Exercises with deadlines
        exercises_qs = Exercise.objects.filter(deadline__isnull=False).select_related(
            "subject"
        )
        if getattr(user, "role", None) == "TEACHER":
            exercises_qs = exercises_qs.filter(subject__teacher=user)
        elif _is_tutor(user):
            exercises_qs = exercises_qs.filter(
                subject__enrollments__student__tutor=user
            ).distinct()
        elif getattr(user, "role", None) == "STUDENT":
            exercises_qs = exercises_qs.filter(subject__enrollments__student=user)

        if start_date:
            exercises_qs = exercises_qs.filter(deadline__gte=start_date)
        if end_date:
            exercises_qs = exercises_qs.filter(deadline__lte=end_date)
        if subject_id:
            exercises_qs = exercises_qs.filter(subject_id=subject_id)

        # 3. Combine and format
        combined_events = []

        for event in events_qs:
            combined_events.append(
                {
                    "id": f"event-{event.id}",
                    "title": event.title,
                    "start": event.start_time,
                    "end": event.end_time,
                    "allDay": False,
                    "type": event.event_type,
                    "subject": event.subject.name,
                    "color": self._get_color(event.event_type),
                    "description": event.description,
                }
            )

        for ex in exercises_qs:
            combined_events.append(
                {
                    "id": f"exercise-{ex.id}",
                    "title": f"Entrega: {ex.name}",
                    "start": ex.deadline,
                    "end": ex.deadline,  # Point in time
                    "allDay": False,
                    "type": "DEADLINE",
                    "subject": ex.subject.name,
                    "color": "#dc3545",  # Red for deadlines
                    "description": ex.description,
                }
            )

        return Response(combined_events)

    def _get_color(self, event_type):
        colors = {
            "EXAM": "#ffc107",  # Yellow
            "CLASS": "#0d6efd",  # Blue
            "OTHER": "#6c757d",  # Grey
        }
        return colors.get(event_type, "#6c757d")


class ObservationViewSet(viewsets.ModelViewSet):
    """ViewSet for managing teacher observations about student behavior."""

    serializer_class = ObservationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = Observation.objects.select_related("teacher", "student", "subject")

        role = getattr(user, "role", None)
        if role == "ADMIN" or role == "TEACHER":
            # Teachers and admins see all observations
            pass
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = qs.filter(student_id__in=student_ids)
        else:
            # Students only see their own observations
            qs = qs.filter(student=user)

        # Optional query-param filters
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(student_id=student_id)

        category = self.request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            qs = qs.filter(subject_id=subject_id)

        return qs

    def get_permissions(self):
        if self.action in ["create"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        if self.action in ["update", "partial_update", "destroy"]:
            return [
                permissions.IsAuthenticated(),
                IsTeacherOrAdmin(),
            ]
        return super().get_permissions()

    def perform_destroy(self, instance):
        """Only the author teacher or an admin can delete."""
        user = self.request.user
        if getattr(user, "role", None) != "ADMIN" and instance.teacher_id != user.id:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo el autor o un administrador puede eliminar esta observaci\u00f3n."
            )
        instance.delete()

    def perform_update(self, serializer):
        """Only the author teacher or an admin can update."""
        user = self.request.user
        if (
            getattr(user, "role", None) != "ADMIN"
            and serializer.instance.teacher_id != user.id
        ):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo el autor o un administrador puede editar esta observaci\u00f3n."
            )
        serializer.save()


class AbsenceViewSet(viewsets.ModelViewSet):
    """ViewSet for managing student absences (attendance tracking)."""

    serializer_class = AbsenceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = Absence.objects.select_related(
            "enrollment__student",
            "enrollment__subject",
            "recorded_by",
        )

        role = getattr(user, "role", None)
        if role == "ADMIN":
            pass  # admins see all
        elif role == "TEACHER":
            qs = qs.filter(enrollment__subject__teacher=user)
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = qs.filter(enrollment__student_id__in=student_ids)
        else:
            # Students only see their own absences
            qs = qs.filter(enrollment__student=user)

        # Optional query-param filters
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(enrollment__student_id=student_id)

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            qs = qs.filter(enrollment__subject_id=subject_id)

        justified = self.request.query_params.get("justified")
        if justified is not None:
            qs = qs.filter(justified=justified.lower() == "true")

        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(date__gte=date_from)

        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(date__lte=date_to)

        return qs

    def get_permissions(self):
        if self.action in ["create"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        if self.action in ["update", "partial_update", "destroy"]:
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        return super().get_permissions()

    def perform_destroy(self, instance):
        """Only the recording teacher or an admin can delete."""
        user = self.request.user
        if (
            getattr(user, "role", None) != "ADMIN"
            and instance.recorded_by_id != user.id
        ):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo quien registr\u00f3 la falta o un administrador puede eliminarla."
            )
        instance.delete()

    def perform_update(self, serializer):
        """Only the recording teacher or an admin can update."""
        user = self.request.user
        if (
            getattr(user, "role", None) != "ADMIN"
            and serializer.instance.recorded_by_id != user.id
        ):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied(
                "Solo quien registr\u00f3 la falta o un administrador puede editarla."
            )
        serializer.save()

    @decorators.action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """Return per-student absence summary for a given subject."""
        subject_id = request.query_params.get("subject")
        if not subject_id:
            return Response(
                {"detail": "El par\u00e1metro 'subject' es requerido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        qs = self.get_queryset().filter(enrollment__subject_id=subject_id)

        from django.db.models import Count, Q

        stats = (
            qs.values(
                "enrollment__student__email",
                "enrollment__student__first_name",
                "enrollment__student__last_name",
            )
            .annotate(
                total=Count("id"),
                justified_count=Count("id", filter=Q(justified=True)),
                unjustified_count=Count("id", filter=Q(justified=False)),
            )
            .order_by("enrollment__student__first_name")
        )

        result = []
        for s in stats:
            name = f"{s['enrollment__student__first_name']} {s['enrollment__student__last_name']}".strip()
            result.append(
                {
                    "student_email": s["enrollment__student__email"],
                    "student_name": name,
                    "total": s["total"],
                    "justified": s["justified_count"],
                    "unjustified": s["unjustified_count"],
                }
            )

        return Response(result)


# ---------------------------------------------------------------------------
# Academic Period & Bulletin views
# ---------------------------------------------------------------------------


class AcademicPeriodViewSet(viewsets.ModelViewSet):
    """CRUD for academic periods. Only admins can create/update/delete/close."""

    serializer_class = AcademicPeriodSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = AcademicPeriod.objects.all()

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "destroy", "close"]:
            return [permissions.IsAuthenticated(), IsAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        qs = AcademicPeriod.objects.all()
        is_closed = self.request.query_params.get("is_closed")
        if is_closed is not None:
            qs = qs.filter(is_closed=is_closed.lower() == "true")
        year = self.request.query_params.get("year")
        if year is not None:
            qs = qs.filter(year=year)
        return qs

    @decorators.action(detail=True, methods=["post"], url_path="close")
    def close(self, request, pk=None):
        """Close an academic period and generate bulletins for all students."""
        period = self.get_object()

        if period.is_closed:
            return Response(
                {"detail": "Este periodo ya fue cerrado."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.utils import timezone as tz
        from notifications.models import Notification as NotifModel

        period.is_closed = True
        period.closed_at = tz.now()
        period.save(update_fields=["is_closed", "closed_at"])

        # Gather all enrollments that have exercises in this period
        enrollment_ids = (
            StudentExerciseResult.objects.filter(exercise__academic_period=period)
            .values_list("enrollment_id", flat=True)
            .distinct()
        )
        enrollments = Enrollment.objects.filter(id__in=enrollment_ids).select_related(
            "student", "subject"
        )

        bulletins_created = 0

        for enrollment in enrollments:
            student = enrollment.student
            # Create or get bulletin for this student + period
            bulletin, created = Bulletin.objects.get_or_create(
                student=student, academic_period=period
            )

            if not created:
                # Bulletin already exists — skip to avoid overwriting
                continue

            # Compute period-scoped stats
            period_stats = enrollment.stats(academic_period=period)

            # Compile observations for this student + subject during the period
            obs_qs = Observation.objects.filter(
                student=student,
                subject=enrollment.subject,
                created_at__gte=period.created_at,
                created_at__lte=period.closed_at,
            ).order_by("created_at")

            obs_lines = []
            for obs in obs_qs:
                obs_lines.append(
                    f"[{obs.get_category_display()}] {obs.title}: {obs.description}"
                )
            observations_summary = "\n".join(obs_lines)

            BulletinEntry.objects.create(
                bulletin=bulletin,
                enrollment=enrollment,
                grade=period_stats["grade"],
                semaphore=period_stats["semaphore"],
                green_count=period_stats["green_count"],
                yellow_count=period_stats["yellow_count"],
                red_count=period_stats["red_count"],
                total_exercises=period_stats["total_exercises"],
                observations_summary=observations_summary,
                absence_count=period_stats.get("total_absences", 0),
                unjustified_absence_count=period_stats.get("unjustified_absences", 0),
            )

            bulletins_created += 1

        # Send REPORT_READY notifications to all students who got a bulletin
        student_ids = (
            Bulletin.objects.filter(academic_period=period)
            .values_list("student_id", flat=True)
            .distinct()
        )
        notifs = [
            NotifModel(
                recipient_id=sid,
                type=NotifModel.Type.REPORT_READY,
                title=f"\U0001f4cb Bolet\u00edn {period} disponible",
                message=f"Tu bolet\u00edn para {period} ya est\u00e1 disponible. Revisa tus notas.",
                link_url="/my-bulletins",
            )
            for sid in student_ids
        ]
        if notifs:
            NotifModel.objects.bulk_create(notifs)

        return Response(
            {
                "detail": f"Periodo cerrado. Se generaron {bulletins_created} boletines.",
                "bulletins_created": bulletins_created,
            },
            status=status.HTTP_200_OK,
        )


class MyBulletinsView(views.APIView):
    """List bulletins for the authenticated student (or tutor's students)."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        role = getattr(user, "role", None)

        if role == "STUDENT":
            qs = Bulletin.objects.filter(student=user)
        elif role == "TUTOR":
            student_ids = _get_tutor_student_ids(user)
            qs = Bulletin.objects.filter(student_id__in=student_ids)
        elif role in ("ADMIN", "TEACHER"):
            qs = Bulletin.objects.all()
        else:
            qs = Bulletin.objects.none()

        qs = qs.select_related("student", "academic_period").prefetch_related(
            "entries__enrollment__subject"
        )

        # Optional year filter
        year = request.query_params.get("year")
        if year:
            qs = qs.filter(academic_period__year=year)

        serializer = BulletinListSerializer(qs, many=True)
        return Response({"bulletins": serializer.data})


class BulletinDetailView(views.APIView):
    """Retrieve a single bulletin with all entries."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        bulletin = get_object_or_404(
            Bulletin.objects.select_related(
                "student", "academic_period"
            ).prefetch_related(
                "entries__enrollment__subject", "entries__enrollment__student"
            ),
            pk=pk,
        )

        user = request.user
        role = getattr(user, "role", None)

        # Permission check: only owner student, their tutor, or admin/teacher
        if role == "STUDENT" and bulletin.student_id != user.id:
            return Response(
                {"detail": "No tienes permiso para ver este bolet\u00edn."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if role == "TUTOR":
            student_ids = list(_get_tutor_student_ids(user))
            if bulletin.student_id not in student_ids:
                return Response(
                    {"detail": "No tienes permiso para ver este bolet\u00edn."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        serializer = BulletinSerializer(bulletin)
        return Response(serializer.data)
