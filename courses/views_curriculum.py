from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.http import Http404
from django.db.models import Q
from accounts.tenant_context import resolve_active_tenant
from .models_curriculum import (
    GradeLevel,
    CourseSection,
    Course,
    Curriculum,
    CurriculumSubject,
    CourseSubject,
)
from .serializers_curriculum import (
    GradeLevelSerializer,
    CourseSectionSerializer,
    CourseSerializer,
    CurriculumSerializer,
    CurriculumSubjectSerializer,
    CourseSubjectSerializer,
)
from .serializers import EnrollmentSerializer
from .models import Enrollment, AcademicPeriod, validate_grade_value_for_tenant
from .views.helpers import _is_tutor, _active_school_year_for_request, _tenant_scope_or_none
from .permissions import IsAdmin, IsTeacherOrAdmin


class CurriculumBaseViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsAdmin]
    require_active_school_year = True

    def _apply_active_school_year_scope(self, queryset, school_year):
        return queryset

    def get_queryset(self):
        user = self.request.user
        tenant = resolve_active_tenant(self.request, user)
        if not tenant:
            return self.queryset.none()
        school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=self.require_active_school_year,
        )
        qs = self.queryset.filter(tenant=tenant)
        if school_year is None:
            return qs
        return self._apply_active_school_year_scope(qs, school_year)


class GradeLevelViewSet(CurriculumBaseViewSet):
    queryset = GradeLevel.objects.all()
    serializer_class = GradeLevelSerializer
    require_active_school_year = False

    def _apply_active_school_year_scope(self, queryset, school_year):
        return queryset


class CourseSectionViewSet(CurriculumBaseViewSet):
    queryset = CourseSection.objects.all()
    serializer_class = CourseSectionSerializer
    require_active_school_year = False

    def _apply_active_school_year_scope(self, queryset, school_year):
        return queryset


class CourseViewSet(CurriculumBaseViewSet):
    queryset = Course.objects.all()
    serializer_class = CourseSerializer

    def _apply_active_school_year_scope(self, queryset, school_year):
        return queryset.filter(
            academic_period__isnull=False,
            academic_period__year__gte=school_year.start_date.year,
            academic_period__year__lte=school_year.end_date.year,
        )

    def _validate_active_school_year_period(self, period):
        school_year = _active_school_year_for_request(
            self.request,
            require_active_school_year=True,
        )
        if period is None:
            raise ValidationError(
                {
                    "academic_period": (
                        "Debes asociar el curso a un periodo académico del año activo."
                    )
                }
            )
        if not (school_year.start_date.year <= period.year <= school_year.end_date.year):
            raise ValidationError(
                {
                    "academic_period": (
                        "El periodo académico del curso no pertenece al año escolar activo."
                    )
                }
            )

    def perform_create(self, serializer):
        self._validate_active_school_year_period(serializer.validated_data.get("academic_period"))
        serializer.save()

    def perform_update(self, serializer):
        period = serializer.validated_data.get(
            "academic_period",
            serializer.instance.academic_period,
        )
        self._validate_active_school_year_period(period)
        serializer.save()


class CurriculumViewSet(CurriculumBaseViewSet):
    queryset = Curriculum.objects.all()
    serializer_class = CurriculumSerializer

    @action(detail=True, methods=["post"], url_path="clone-to-grade")
    def clone_to_grade(self, request, pk=None):
        source_curriculum = self.get_object()
        grade_id = request.data.get("grade_level_id")
        if not grade_id:
            return Response(
                {"detail": "grade_level_id es requerido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            grade = GradeLevel.objects.get(id=grade_id, tenant=source_curriculum.tenant)
        except GradeLevel.DoesNotExist:
            return Response({"detail": "Grado no encontrado."}, status=status.HTTP_404_NOT_FOUND)

        new_name = f"Copia de {source_curriculum.name} - Grado {grade.name}"
        new_curriculum = Curriculum.objects.create(
            tenant=source_curriculum.tenant,
            name=new_name,
            scope_type=Curriculum.ScopeType.GRADE,
            grade_level=grade,
            is_default=False,
            is_active=True,
        )

        for subj in source_curriculum.subjects.all():
            CurriculumSubject.objects.create(
                tenant=new_curriculum.tenant,
                curriculum=new_curriculum,
                name=subj.name,
                code=subj.code,
                order=subj.order,
                is_active=subj.is_active,
            )

        return Response(CurriculumSerializer(new_curriculum).data, status=status.HTTP_201_CREATED)


class CurriculumSubjectViewSet(CurriculumBaseViewSet):
    queryset = CurriculumSubject.objects.all()
    serializer_class = CurriculumSubjectSerializer


class CourseSubjectViewSet(CurriculumBaseViewSet):
    queryset = CourseSubject.objects.all()
    serializer_class = CourseSubjectSerializer

    def get_permissions(self):
        if self.action == "enrollments":
            return [permissions.IsAuthenticated(), IsTeacherOrAdmin()]
        return super().get_permissions()

    def _apply_active_school_year_scope(self, queryset, school_year):
        return queryset.filter(
            course__academic_period__isnull=False,
            course__academic_period__year__gte=school_year.start_date.year,
            course__academic_period__year__lte=school_year.end_date.year,
        )

    @action(detail=True, methods=["get", "post", "patch"], url_path="enrollments")
    def enrollments(self, request, pk=None):
        course_subject = self.get_object()
        if (
            getattr(request.user, "role", None) == "TEACHER"
            and course_subject.teacher_id != request.user.id
        ):
            return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)

        school_year = _active_school_year_for_request(
            request,
            require_active_school_year=True,
        )
        enrollments_base = course_subject.enrollments.filter(
            Q(
                created_at__date__gte=school_year.start_date,
                created_at__date__lte=school_year.end_date,
            )
            | Q(
                course_subject__course__academic_period__year__gte=school_year.start_date.year,
                course_subject__course__academic_period__year__lte=school_year.end_date.year,
            )
        ).distinct()
        if request.method == "GET":
            enrollments = enrollments_base.select_related("student")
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
                    "manual_final_grade": e.manual_final_grade,
                    "created_at": e.created_at,
                    "course_subject_id": e.course_subject_id,
                    "subject_id": e.subject_id,
                }
                for e in enrollments
            ]
            return Response(data)
        elif request.method == "POST":
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)
            serializer = EnrollmentSerializer(
                data=request.data,
                context={"request": request, "course_subject": course_subject},
            )
            serializer.is_valid(raise_exception=True)
            enrollment = serializer.save()
            return Response(EnrollmentSerializer(enrollment).data, status=status.HTTP_201_CREATED)
        else:
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response({"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN)

            enrollment_id = request.data.get("enrollment_id")
            manual_final_grade = request.data.get("manual_final_grade")

            if enrollment_id is None or manual_final_grade is None:
                return Response(
                    {"detail": "Debes enviar enrollment_id y manual_final_grade (1.0 a 5.0)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                parsed_grade = float(manual_final_grade)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "manual_final_grade debe ser un número válido."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                academic_period_id = request.data.get("academic_period_id")
                if academic_period_id:
                    period = get_object_or_404(
                        _tenant_scope_or_none(
                            AcademicPeriod.objects.all(),
                            "tenant",
                            request,
                            include_unscoped=False,
                        ),
                        id=academic_period_id,
                    )
                    if period.is_grade_locked():
                        return Response(
                            {"detail": "El periodo académico seleccionado tiene bloqueo de notas."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                enrollment = enrollments_base.get(id=enrollment_id)
                validate_grade_value_for_tenant(parsed_grade, course_subject.course.tenant)
                enrollment.manual_final_grade = round(parsed_grade, 2)
                enrollment.save(update_fields=["manual_final_grade"])
                return Response(EnrollmentSerializer(enrollment).data)
            except Enrollment.DoesNotExist:
                return Response(
                    {"detail": "Inscripción no encontrada en esta materia."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            except Http404:
                return Response(
                    {"detail": "Periodo académico no encontrado en esta institución."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            except Exception as e:
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
