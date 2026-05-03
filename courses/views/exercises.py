"""Exercise and result views."""

import os

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model
from django.utils.decorators import method_decorator
from django.db.models import Q

from rest_framework import viewsets, permissions, status, decorators, parsers
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiTypes, inline_serializer
from rest_framework import serializers
import traceback

from accounts.ratelimit import ratelimit_upload
from accounts.audit import TenantOperationAuditMixin
from accounts.utils import ALLOWED_SUBMISSION_FILE_TYPES

from courses.models import (
    Exercise,
    Enrollment,
    StudentExerciseResult,
    validate_grade_value_for_tenant,
)
from courses.serializers import (
    ExerciseSerializer,
    StudentExerciseResultSerializer,
)
from courses.permissions import (
    IsOwnerTeacherOrAdmin,
    IsTeacherOrAdmin,
)
from courses.validators import validate_file_content
from accounts.tenant_context import resolve_active_tenant

from courses.ai_service import generate_grading_feedback
from courses.subject_identity import decode_subject_api_id

from .helpers import (
    _is_tutor,
    _get_tutor_student_ids,
    _is_global_support_user,
    _active_tenant_for_request,
    _active_school_year_for_request,
    _active_academic_period_for_request,
    _filter_queryset_by_school_year_period,
    _filter_queryset_by_academic_period,
    _filter_queryset_by_school_year_datetime,
    _tenant_scope_or_none,
    _ensure_grade_period_is_editable,
    _file_belongs_to_tenant,
    _build_signed_download_redirect,
)

User = get_user_model()


def _split_subject_filter(raw_subject_id):
    if not raw_subject_id:
        return None, None
    try:
        subject_type, object_pk = decode_subject_api_id(raw_subject_id)
    except ValueError:
        return "invalid", None
    return subject_type, object_pk


class ExerciseViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    serializer_class = ExerciseSerializer
    permission_classes = [permissions.IsAuthenticated]

    def _validate_period_for_write(self, period):
        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        if active_period is None:
            return

        if period is None:
            raise serializers.ValidationError(
                {
                    "academic_period": "Debes asociar el ejercicio al periodo académico vigente.",
                }
            )

        if period.id != active_period.id:
            raise serializers.ValidationError(
                {
                    "academic_period": (
                        "El ejercicio debe pertenecer al periodo académico vigente."
                    ),
                }
            )

    def perform_create(self, serializer):
        period = serializer.validated_data.get("academic_period")
        if period is None:
            period = _active_academic_period_for_request(
                self.request,
                require_active_academic_period=True,
            )

        if period is not None and period.is_grade_locked():
            raise serializers.ValidationError(
                {
                    "academic_period": (
                        "No puedes asociar ejercicios a un periodo académico bloqueado."
                    )
                }
            )

        self._validate_period_for_write(period)
        serializer.save(academic_period=period)

    def perform_update(self, serializer):
        period = serializer.validated_data.get(
            "academic_period",
            serializer.instance.academic_period,
        )
        self._validate_period_for_write(period)
        serializer.save()

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        qs = Exercise.objects.select_related(
            "subject",
            "subject__teacher",
            "course_subject",
            "course_subject__teacher",
            "course_subject__curriculum_subject",
        )
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
            require_active_academic_period=True,
        )
        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        qs = _filter_queryset_by_academic_period(
            qs,
            active_period,
            period_lookup="academic_period",
        )
        if active_period is not None:
            qs = qs.filter(academic_period__isnull=False)

        if role == "ADMIN" or _is_global_support_user(user):
            filtered_qs = qs
        elif role == "TEACHER":
            filtered_qs = qs.filter(
                Q(subject__teacher=user)
                | Q(course_subject__teacher=user)
                | Q(subject__enrollments__student=user)
                | Q(course_subject__enrollments__student=user)
            ).distinct()
        elif _is_tutor(user):
            filtered_qs = qs.filter(
                Q(subject__enrollments__student__tutor=user)
                | Q(course_subject__enrollments__student__tutor=user)
                | Q(subject__enrollments__student=user)
                | Q(course_subject__enrollments__student=user)
            ).distinct()
        else:
            filtered_qs = qs.filter(
                Q(subject__enrollments__student=user)
                | Q(course_subject__enrollments__student=user)
            ).distinct()

        subject_id = self.request.query_params.get("subject")
        if subject_id:
            subject_type, object_pk = _split_subject_filter(subject_id)
            if subject_type == "course_subject":
                filtered_qs = filtered_qs.filter(course_subject_id=object_pk)
            elif subject_type == "subject":
                filtered_qs = filtered_qs.filter(subject_id=object_pk)
            else:
                filtered_qs = filtered_qs.none()

        course_subject_id = self.request.query_params.get("course_subject")
        if course_subject_id:
            filtered_qs = filtered_qs.filter(course_subject_id=course_subject_id)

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
        active_period = _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )

        if active_period is not None and exercise.academic_period_id != active_period.id:
            return Response(
                {"detail": "Solo puedes enviar soluciones del periodo académico vigente."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if getattr(user, "role", None) != "STUDENT":
            return Response(
                {"detail": "Solo estudiantes pueden enviar soluciones."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Verify user is a student enrolled in the subject
        try:
            enrollment_filters = {"student": user}
            if exercise.course_subject_id:
                enrollment_filters["course_subject"] = exercise.course_subject
            else:
                enrollment_filters["subject"] = exercise.subject
            enrollment = Enrollment.objects.get(**enrollment_filters)
        except Enrollment.DoesNotExist:
            return Response(
                {"detail": "No estás inscrito en esta materia."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get or create result
        result, created = StudentExerciseResult.objects.get_or_create(
            enrollment=enrollment,
            exercise=exercise,
            defaults={"tenant": enrollment.tenant, "status": "SUBMITTED"},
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
                validate_file_content(submission_file, allowed_types=ALLOWED_SUBMISSION_FILE_TYPES)
            except Exception as e:
                # Check if e is ValidationError (has .detail) or not
                if hasattr(e, "detail"):
                    return Response({"detail": e.detail}, status=status.HTTP_400_BAD_REQUEST)
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

            # Validate file size (1MB = 1024 * 1024 bytes)
            if submission_file.size > 1024 * 1024:
                return Response(
                    {"detail": "El archivo excede el tamaño máximo de 1MB."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            result._tenant_for_storage = resolve_active_tenant(request, user)
            result.submission_file = submission_file

        if submission_text:
            if len(submission_text) > 5000:
                return Response(
                    {"detail": "El texto excede el límite de 5000 caracteres."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            result.submission_text = submission_text

        result.status = "SUBMITTED"
        result.score = None
        result.save()

        # AI Auto-Grading is currently disabled.
        # To re-enable, restore the grading block and ensure GEMINI_API_KEY is configured.

        return Response(StudentExerciseResultSerializer(result, context={"request": request}).data)

    @extend_schema(
        summary="Download exercise attachment",
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
    )
    @decorators.action(detail=True, methods=["get"], url_path="download-attachment")
    def download_attachment(self, request, pk=None):
        exercise = self.get_object()

        if not exercise.attachment:
            return Response(
                {"detail": "Este ejercicio no tiene archivo adjunto."},
                status=status.HTTP_404_NOT_FOUND,
            )

        active_tenant = resolve_active_tenant(request, request.user)
        file_name = exercise.attachment.name

        if file_name.startswith("tenants/"):
            if not active_tenant:
                return Response(
                    {"detail": "No tienes una institución activa válida."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if not _file_belongs_to_tenant(file_name, str(active_tenant.public_id)):
                return Response(
                    {"detail": "Archivo no disponible para tu institución activa."},
                    status=status.HTTP_404_NOT_FOUND,
                )

        signed_redirect = _build_signed_download_redirect(exercise.attachment)
        if signed_redirect:
            return signed_redirect

        try:
            file_handle = exercise.attachment.open("rb")
        except Exception:
            return Response(
                {"detail": "No se pudo abrir el archivo adjunto."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(
            file_handle,
            as_attachment=True,
            filename=os.path.basename(file_name),
        )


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
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        active_period = _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )
        enrollment_qs = Enrollment.objects.select_related("subject", "student")
        enrollment_qs = _tenant_scope_or_none(
            enrollment_qs,
            "tenant",
            request,
            require_active_school_year=True,
        )
        enrollment_qs = _filter_queryset_by_school_year_datetime(
            enrollment_qs,
            active_school_year,
            datetime_lookup="created_at",
        )
        enrollment = get_object_or_404(enrollment_qs, pk=pk)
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

        results = StudentExerciseResult.objects.filter(enrollment=enrollment).select_related(
            "exercise"
        )
        results = _filter_queryset_by_academic_period(
            results,
            active_period,
            period_lookup="exercise__academic_period",
        )
        if active_period is not None:
            results = results.filter(exercise__academic_period__isnull=False)
        graded_qs = results.filter(score__isnull=False)
        graded_count = graded_qs.count()
        total_results = results.count()
        average_score = (
            round(
                sum(float(result.score) for result in graded_qs if result.score is not None)
                / graded_count,
                2,
            )
            if graded_count
            else 0.0
        )
        data = [
            {
                "exercise_id": r.exercise_id,
                "exercise_name": r.exercise.name,
                "status": r.status,
                "score": r.score,
                "updated_at": r.updated_at,
            }
            for r in results
        ]
        return Response(
            {
                "enrollment_id": enrollment.id,
                "student_email": enrollment.student.email,
                "results": data,
                "stats": {
                    "total_exercises": total_results,
                    "graded_count": graded_count,
                    "submitted_count": results.filter(
                        status=StudentExerciseResult.Status.SUBMITTED
                    ).count(),
                    "average_score": average_score,
                    "grade": (
                        float(enrollment.manual_final_grade)
                        if enrollment.manual_final_grade is not None
                        else 0.0
                    ),
                    "has_manual_grade": enrollment.manual_final_grade is not None,
                    "total_absences": 0,
                    "justified_absences": 0,
                    "unjustified_absences": 0,
                },
            }
        )


class StudentExerciseResultViewSet(TenantOperationAuditMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing individual student exercise results.
    Allows teachers and admins to create and update result scores.
    """

    serializer_class = StudentExerciseResultSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role = getattr(user, "role", None)
        require_active_tenant = role in {"TEACHER", "ADMIN", "TUTOR"} and self.action == "list"
        qs = StudentExerciseResult.objects.select_related(
            "enrollment__student",
            "enrollment__subject",
            "enrollment__subject__teacher",
            "enrollment__course_subject",
            "enrollment__course_subject__teacher",
            "exercise",
        )
        qs = _tenant_scope_or_none(
            qs,
            "tenant",
            self.request,
            require_active_tenant=require_active_tenant,
            require_active_academic_period=True,
        )
        active_period = _active_academic_period_for_request(
            self.request,
            require_active_academic_period=True,
        )
        qs = _filter_queryset_by_academic_period(
            qs,
            active_period,
            period_lookup="exercise__academic_period",
        )
        if active_period is not None:
            qs = qs.filter(exercise__academic_period__isnull=False)

        # Filter by subject if provided
        subject_id = self.request.query_params.get("subject")
        if subject_id:
            subject_type, object_pk = _split_subject_filter(subject_id)
            if subject_type == "course_subject":
                qs = qs.filter(enrollment__course_subject_id=object_pk)
            elif subject_type == "subject":
                qs = qs.filter(enrollment__subject_id=object_pk)
            else:
                qs = qs.none()

        course_subject_id = self.request.query_params.get("course_subject")
        if course_subject_id:
            qs = qs.filter(enrollment__course_subject_id=course_subject_id)

        # Filter by exercise if provided
        exercise_id = self.request.query_params.get("exercise")
        if exercise_id:
            qs = qs.filter(exercise_id=exercise_id)

        # Permission filtering
        if role == "ADMIN" or _is_global_support_user(user):
            return qs
        if role == "TEACHER":
            return qs.filter(
                Q(enrollment__subject__teacher=user)
                | Q(enrollment__course_subject__teacher=user)
                | Q(enrollment__student=user)
            )
        if _is_tutor(user):
            return qs.filter(Q(enrollment__student__tutor=user) | Q(enrollment__student=user))
        # Students can only see their own results
        return qs.filter(enrollment__student=user)

    def create(self, request, *args, **kwargs):
        """Create a new result for a student-exercise pair"""
        user = request.user
        user_role = getattr(user, "role", None)

        # Only teachers and admins can create results
        if user_role not in ["ADMIN", "TEACHER"]:
            return Response(
                {"detail": "Solo profesores y administradores pueden crear resultados."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get enrollment and exercise from request
        enrollment_id = request.data.get("enrollment")
        exercise_id = request.data.get("exercise")
        result_score = request.data.get("score")
        comment = request.data.get("comment", "")

        if not enrollment_id or not exercise_id or result_score is None:
            return Response(
                {
                    "detail": "Faltan datos para registrar el resultado. Por favor, completa todos los campos."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            parsed_score = float(result_score)
        except (TypeError, ValueError):
            return Response(
                {"detail": "La nota debe ser un número válido dentro de la escala activa."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        active_tenant = _active_tenant_for_request(request)
        active_school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        active_period = _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )
        try:
            validate_grade_value_for_tenant(parsed_score, active_tenant)
        except Exception as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            enrollment_qs = Enrollment.objects.select_related("subject", "course_subject")
            enrollment_qs = _tenant_scope_or_none(
                enrollment_qs,
                "tenant",
                request,
                require_active_school_year=True,
            )
            enrollment_qs = enrollment_qs.filter(
                Q(
                    created_at__date__gte=active_school_year.start_date,
                    created_at__date__lte=active_school_year.end_date,
                )
                | Q(
                    course_subject__course__academic_period__year__gte=active_school_year.start_date.year,
                    course_subject__course__academic_period__year__lte=active_school_year.end_date.year,
                )
            ).distinct()
            exercise_qs = _tenant_scope_or_none(
                Exercise.objects.all(),
                "tenant",
                request,
                require_active_school_year=True,
            )
            exercise_qs = _filter_queryset_by_school_year_period(
                exercise_qs,
                active_school_year,
                period_year_lookup="academic_period__year",
            )

            enrollment = enrollment_qs.get(id=enrollment_id)
            exercise = exercise_qs.get(id=exercise_id)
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
        if (
            exercise.subject_id != enrollment.subject_id
            or exercise.course_subject_id != enrollment.course_subject_id
        ):
            return Response(
                {"detail": "El ejercicio no pertenece a la materia del estudiante."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if active_period is not None and exercise.academic_period_id != active_period.id:
            return Response(
                {
                    "detail": "Solo puedes registrar resultados para ejercicios del periodo académico vigente."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Teachers can only create results for their own subjects
        if user_role == "TEACHER":
            teacher_id = (
                enrollment.course_subject.teacher_id
                if enrollment.course_subject_id and enrollment.course_subject
                else enrollment.subject.teacher_id
            )
            if teacher_id != user.id:
                return Response(
                    {"detail": "No tienes permiso para crear resultados en esta materia."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Check if result already exists
        existing = StudentExerciseResult.objects.filter(
            enrollment=enrollment, exercise=exercise
        ).first()
        if existing:
            return Response(
                {
                    "detail": "Este estudiante ya tiene un resultado registrado para este ejercicio. Puedes editarlo desde la lista de resultados.",
                    "existing_result_id": existing.id,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            _ensure_grade_period_is_editable(exercise.academic_period)
        except serializers.ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        # Create the result
        result = StudentExerciseResult.objects.create(
            tenant=enrollment.tenant,
            enrollment=enrollment,
            exercise=exercise,
            score=round(parsed_score, 2),
            status=None,
            comment=comment,
        )

        serializer = self.get_serializer(result)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """Update a result"""
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        # Verify user can modify this result
        user = request.user
        user_role = getattr(user, "role", None)

        # Only teachers and admins can edit
        if user_role not in ["ADMIN", "TEACHER"]:
            return Response(
                {"detail": "Solo profesores y administradores pueden editar resultados."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Teachers can only edit results from their own subjects
        if user_role == "TEACHER":
            teacher_id = (
                instance.enrollment.course_subject.teacher_id
                if instance.enrollment.course_subject_id and instance.enrollment.course_subject
                else instance.enrollment.subject.teacher_id
            )
            if teacher_id != user.id:
                return Response(
                    {"detail": "No tienes permiso para modificar resultados de esta materia."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        active_period = _active_academic_period_for_request(
            request,
            require_active_academic_period=True,
        )
        if active_period is not None and instance.exercise.academic_period_id != active_period.id:
            return Response(
                {"detail": "Solo puedes editar resultados del periodo académico vigente."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            _ensure_grade_period_is_editable(instance.exercise.academic_period)
        except serializers.ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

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
        Generate AI feedback for a result. Currently disabled.
        """
        return Response(
            {"detail": "La generación de feedback con IA está deshabilitada."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    def _generate_ai_feedback_disabled(self, request):
        """
        Original generate_ai_feedback implementation (disabled).
        Expects: {
            "exercise_id": int,
            "score": float,
            "current_comment": "..." (optional),
            "student_email": "..." (optional, for context)
        }
        """
        user = request.user
        if getattr(user, "role", None) not in ["ADMIN", "TEACHER"]:
            return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)

        exercise_id = request.data.get("exercise_id")
        result_score = request.data.get("score")
        current_comment = request.data.get("current_comment")
        student_email = request.data.get("student_email", "student@example.com")

        if not exercise_id or result_score is None:
            return Response(
                {
                    "detail": "Faltan datos para generar el feedback. Por favor, completa todos los campos."
                },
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
            enrollment = Enrollment.objects.get(subject=exercise.subject, student=student_user)
            # Find the result
            result = StudentExerciseResult.objects.get(enrollment=enrollment, exercise=exercise)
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
                score=result_score,
                current_comment=current_comment,
                submission_file=submission_file,
                submission_file_name=submission_file_name,
            )
            return Response({"feedback": feedback})
        except Exception:
            traceback.print_exc()
            return Response(
                {"detail": "Ocurrió un error inesperado. Por favor, inténtalo de nuevo más tarde."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        finally:
            if submission_file:
                submission_file.close()

    @extend_schema(
        summary="Download submission file",
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
    )
    @decorators.action(detail=True, methods=["get"], url_path="download-submission")
    def download_submission(self, request, pk=None):
        result = self.get_object()

        if not result.submission_file:
            return Response(
                {"detail": "Este resultado no tiene archivo de entrega."},
                status=status.HTTP_404_NOT_FOUND,
            )

        active_tenant = resolve_active_tenant(request, request.user)
        file_name = result.submission_file.name

        if file_name.startswith("tenants/"):
            if not active_tenant:
                return Response(
                    {"detail": "No tienes una institución activa válida."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if not _file_belongs_to_tenant(file_name, str(active_tenant.public_id)):
                return Response(
                    {"detail": "Archivo no disponible para tu institución activa."},
                    status=status.HTTP_404_NOT_FOUND,
                )

        signed_redirect = _build_signed_download_redirect(result.submission_file)
        if signed_redirect:
            return signed_redirect

        try:
            file_handle = result.submission_file.open("rb")
        except Exception:
            return Response(
                {"detail": "No se pudo abrir el archivo de entrega."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return FileResponse(
            file_handle,
            as_attachment=True,
            filename=os.path.basename(file_name),
        )
