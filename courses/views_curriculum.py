from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from rest_framework.decorators import action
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
from .views.helpers import _is_tutor


class CurriculumBaseViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        tenant = resolve_active_tenant(self.request, user)
        if not tenant:
            return self.queryset.none()
        return self.queryset.filter(tenant=tenant)


class GradeLevelViewSet(CurriculumBaseViewSet):
    queryset = GradeLevel.objects.all()
    serializer_class = GradeLevelSerializer


class CourseSectionViewSet(CurriculumBaseViewSet):
    queryset = CourseSection.objects.all()
    serializer_class = CourseSectionSerializer


class CourseViewSet(CurriculumBaseViewSet):
    queryset = Course.objects.all()
    serializer_class = CourseSerializer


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
            return Response(
                {"detail": "Grado no encontrado."}, status=status.HTTP_404_NOT_FOUND
            )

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

        return Response(
            CurriculumSerializer(new_curriculum).data, status=status.HTTP_201_CREATED
        )


class CurriculumSubjectViewSet(CurriculumBaseViewSet):
    queryset = CurriculumSubject.objects.all()
    serializer_class = CurriculumSubjectSerializer


class CourseSubjectViewSet(CurriculumBaseViewSet):
    queryset = CourseSubject.objects.all()
    serializer_class = CourseSubjectSerializer

    @action(detail=True, methods=["get", "post", "patch"], url_path="enrollments")
    def enrollments(self, request, pk=None):
        course_subject = self.get_object()
        if request.method == "GET":
            enrollments = course_subject.enrollments.select_related("student")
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
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )
            serializer = EnrollmentSerializer(
                data=request.data,
                context={"request": request, "course_subject": course_subject},
            )
            serializer.is_valid(raise_exception=True)
            enrollment = serializer.save()
            return Response(
                EnrollmentSerializer(enrollment).data, status=status.HTTP_201_CREATED
            )
        else:
            if getattr(request.user, "role", None) not in ["ADMIN", "TEACHER"]:
                return Response(
                    {"detail": "No autorizado."}, status=status.HTTP_403_FORBIDDEN
                )

            enrollment_id = request.data.get("enrollment_id")
            manual_final_grade = request.data.get("manual_final_grade")

            if enrollment_id is None or manual_final_grade is None:
                return Response(
                    {
                        "detail": "Debes enviar enrollment_id y manual_final_grade (1.0 a 5.0)."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                enrollment = course_subject.enrollments.get(id=enrollment_id)
                from courses.models import validate_grade_value_for_tenant

                validate_grade_value_for_tenant(
                    manual_final_grade, course_subject.course.tenant
                )
                enrollment.manual_final_grade = manual_final_grade
                enrollment.save(update_fields=["manual_final_grade"])
                return Response(EnrollmentSerializer(enrollment).data)
            except Enrollment.DoesNotExist:
                return Response(
                    {"detail": "Inscripción no encontrada en esta materia."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            except Exception as e:
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
