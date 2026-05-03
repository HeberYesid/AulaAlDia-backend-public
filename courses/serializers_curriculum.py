from rest_framework import serializers
from django.db import transaction
from django.db.models import Max
from accounts.tenant_context import resolve_active_tenant
from .models_curriculum import (
    GradeLevel,
    CourseSection,
    Course,
    Curriculum,
    CurriculumSubject,
    CourseSubject,
)
from .models import SchoolYear
from .validators import clean_subject_name, normalize_subject_name


def _resolve_tenant_or_raise(request):
    tenant = resolve_active_tenant(request, getattr(request, "user", None))
    if tenant is None:
        raise serializers.ValidationError(
            {"detail": "No se pudo resolver una institución activa para esta operación."}
        )
    return tenant


class GradeLevelSerializer(serializers.ModelSerializer):
    class Meta:
        model = GradeLevel
        fields = ["id", "name", "order", "is_active", "created_at", "updated_at"]

    def create(self, validated_data):
        request = self.context.get("request")
        tenant = _resolve_tenant_or_raise(request)
        validated_data["tenant"] = tenant

        if "order" not in validated_data:
            current_max_order = (
                GradeLevel.objects.filter(tenant=tenant).aggregate(max_order=Max("order"))[
                    "max_order"
                ]
                or 0
            )
            validated_data["order"] = current_max_order + 1

        return super().create(validated_data)


class CourseSectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseSection
        fields = ["id", "name", "is_active", "created_at"]

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)


class CourseSerializer(serializers.ModelSerializer):
    grade_level_name = serializers.CharField(source="grade_level.name", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)
    school_year_label = serializers.CharField(source="school_year.label", read_only=True)
    school_year = serializers.PrimaryKeyRelatedField(queryset=SchoolYear.objects.all())
    curriculum_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)

    class Meta:
        model = Course
        fields = [
            "id",
            "grade_level",
            "grade_level_name",
            "section",
            "section_name",
            "display_name",
            "school_year",
            "school_year_label",
            "curriculum_id",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        tenant = _resolve_tenant_or_raise(request)

        if "curriculum_id" not in attrs:
            return attrs

        curriculum_id = attrs.get("curriculum_id")
        resolved_curriculum = None

        if curriculum_id:
            resolved_curriculum = Curriculum.objects.filter(
                id=curriculum_id,
                tenant=tenant,
                is_active=True,
            ).first()
            if resolved_curriculum is None:
                raise serializers.ValidationError(
                    {
                        "curriculum_id": (
                            "La malla seleccionada no existe, no está activa o no pertenece a tu institución."
                        )
                    }
                )

            if resolved_curriculum.scope_type == Curriculum.ScopeType.COURSE:
                raise serializers.ValidationError(
                    {
                        "curriculum_id": (
                            "Solo puedes enlazar mallas globales o por grado al crear un curso."
                        )
                    }
                )

            grade_level = attrs.get("grade_level")
            if self.instance is not None and grade_level is None:
                grade_level = self.instance.grade_level

            if (
                resolved_curriculum.scope_type == Curriculum.ScopeType.GRADE
                and resolved_curriculum.grade_level_id != getattr(grade_level, "id", None)
            ):
                raise serializers.ValidationError(
                    {"curriculum_id": ("La malla seleccionada no corresponde al grado del curso.")}
                )

        attrs["_resolved_curriculum"] = resolved_curriculum
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        tenant = _resolve_tenant_or_raise(request)
        selected_curriculum = validated_data.pop("_resolved_curriculum", None)
        validated_data.pop("curriculum_id", None)
        validated_data["tenant"] = tenant

        with transaction.atomic():
            course = super().create(validated_data)

            if selected_curriculum is not None:
                self._clone_curriculum_to_course(
                    tenant=tenant,
                    course=course,
                    source_curriculum=selected_curriculum,
                )

        return course

    def update(self, instance, validated_data):
        request = self.context.get("request")
        tenant = _resolve_tenant_or_raise(request)
        selected_curriculum = validated_data.pop("_resolved_curriculum", None)
        validated_data.pop("curriculum_id", None)

        with transaction.atomic():
            course = super().update(instance, validated_data)
            if selected_curriculum is not None:
                self._replace_course_curriculum(
                    tenant=tenant,
                    course=course,
                    source_curriculum=selected_curriculum,
                )
        return course

    def _clone_curriculum_to_course(self, *, tenant, course, source_curriculum):
        course_curriculum = Curriculum.objects.create(
            tenant=tenant,
            name=f"{source_curriculum.name} - {course.display_name}",
            scope_type=Curriculum.ScopeType.COURSE,
            course=course,
            is_default=False,
            is_active=True,
        )

        source_subjects = source_curriculum.subjects.order_by("order", "id")
        course_subjects_to_create = []

        for source_subject in source_subjects:
            cloned_subject = CurriculumSubject.objects.create(
                tenant=tenant,
                curriculum=course_curriculum,
                name=source_subject.name,
                code=source_subject.code,
                order=source_subject.order,
                is_active=source_subject.is_active,
            )

            course_subjects_to_create.append(
                CourseSubject(
                    tenant=tenant,
                    course=course,
                    curriculum_subject=cloned_subject,
                    code=(source_subject.code or source_subject.name)[:50],
                    is_active=source_subject.is_active,
                )
            )

        if course_subjects_to_create:
            CourseSubject.objects.bulk_create(course_subjects_to_create)

    def _replace_course_curriculum(self, *, tenant, course, source_curriculum):
        course_subject_ids = list(course.course_subjects.values_list("id", flat=True))
        if course_subject_ids:
            has_dependencies = (
                course.course_subjects.filter(enrollments__isnull=False).exists()
                or course.course_subjects.filter(exercises__isnull=False).exists()
            )
            if has_dependencies:
                raise serializers.ValidationError(
                    {
                        "curriculum_id": (
                            "No puedes cambiar la malla de un curso que ya tiene matrículas o evaluaciones asociadas."
                        )
                    }
                )

        CourseSubject.objects.filter(id__in=course_subject_ids).delete()
        CurriculumSubject.objects.filter(
            tenant=tenant,
            curriculum__course=course,
            curriculum__scope_type=Curriculum.ScopeType.COURSE,
        ).delete()
        Curriculum.objects.filter(
            tenant=tenant,
            course=course,
            scope_type=Curriculum.ScopeType.COURSE,
        ).delete()

        self._clone_curriculum_to_course(
            tenant=tenant,
            course=course,
            source_curriculum=source_curriculum,
        )


class CurriculumSubjectPayloadSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    code = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    order = serializers.IntegerField(min_value=1, required=False)
    is_active = serializers.BooleanField(required=False, default=True)


class CurriculumSerializer(serializers.ModelSerializer):
    grade_level_name = serializers.CharField(source="grade_level.name", read_only=True)
    course_name = serializers.CharField(source="course.display_name", read_only=True)
    subjects = CurriculumSubjectPayloadSerializer(many=True, write_only=True, required=False)

    class Meta:
        model = Curriculum
        fields = [
            "id",
            "name",
            "scope_type",
            "grade_level",
            "grade_level_name",
            "course",
            "course_name",
            "subjects",
            "is_default",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def validate_subjects(self, value):
        normalized_names: dict[str, int] = {}
        cleaned_subjects = []

        for index, subject_data in enumerate(value, start=1):
            raw_name = subject_data.get("name", "")
            cleaned_name = clean_subject_name(raw_name)
            if not cleaned_name:
                raise serializers.ValidationError(
                    f"La materia #{index} debe incluir un nombre valido."
                )

            normalized_name = normalize_subject_name(cleaned_name)
            repeated_at = normalized_names.get(normalized_name)
            if repeated_at is not None:
                raise serializers.ValidationError(
                    (
                        "No se permiten materias duplicadas en la misma malla. "
                        f"Conflicto entre las posiciones #{repeated_at} y #{index}."
                    )
                )
            normalized_names[normalized_name] = index

            cleaned_subjects.append(
                {
                    **subject_data,
                    "name": cleaned_name,
                    "code": (subject_data.get("code") or "").strip(),
                }
            )

        return cleaned_subjects

    def create(self, validated_data):
        request = self.context.get("request")
        subjects_data = validated_data.pop("subjects", [])
        validated_data["tenant"] = _resolve_tenant_or_raise(request)

        with transaction.atomic():
            curriculum = super().create(validated_data)
            for index, subject_data in enumerate(subjects_data, start=1):
                explicit_order = subject_data.get("order")
                resolved_order = explicit_order if explicit_order is not None else index
                CurriculumSubject.objects.create(
                    tenant=curriculum.tenant,
                    curriculum=curriculum,
                    name=subject_data["name"],
                    code=subject_data.get("code", ""),
                    order=resolved_order,
                    is_active=subject_data.get("is_active", True),
                )

        return curriculum

    def update(self, instance, validated_data):
        if "subjects" in validated_data:
            raise serializers.ValidationError(
                {
                    "subjects": (
                        "La actualizacion masiva de materias no esta disponible desde este endpoint. "
                        "Usa /api/v1/courses/curriculum-subjects/."
                    )
                }
            )

        return super().update(instance, validated_data)


class CurriculumSubjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = CurriculumSubject
        fields = [
            "id",
            "curriculum",
            "name",
            "code",
            "order",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)


class CourseSubjectSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="curriculum_subject.name", read_only=True)
    course_name = serializers.CharField(source="course.display_name", read_only=True)
    curriculum_subject_name = serializers.CharField(
        source="curriculum_subject.name", read_only=True
    )
    teacher = serializers.SerializerMethodField()
    course = serializers.SerializerMethodField()
    enrollments_count = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    course_context = serializers.SerializerMethodField()

    class Meta:
        model = CourseSubject
        fields = [
            "id",
            "name",
            "course",
            "course_name",
            "curriculum_subject",
            "curriculum_subject_name",
            "teacher",
            "code",
            "enrollments_count",
            "can_delete",
            "course_context",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def get_teacher(self, obj):
        teacher = getattr(obj, "teacher", None)
        if teacher is None:
            return None
        return {
            "id": teacher.id,
            "email": teacher.email,
            "first_name": teacher.first_name,
            "last_name": teacher.last_name,
            "role": teacher.role,
            "full_name": f"{teacher.first_name} {teacher.last_name}".strip() or teacher.email,
        }

    def get_course(self, obj):
        course = getattr(obj, "course", None)
        if course is None:
            return None

        grade_level = getattr(course, "grade_level", None)
        section = getattr(course, "section", None)
        school_year = getattr(course, "school_year", None)
        return {
            "id": course.id,
            "display_name": course.display_name,
            "grade_level_id": grade_level.id if grade_level else None,
            "grade_level": grade_level.name if grade_level else None,
            "section_id": section.id if section else None,
            "section": section.name if section else None,
            "school_year_id": school_year.id if school_year else None,
            "school_year_label": school_year.label if school_year else None,
        }

    def get_enrollments_count(self, obj):
        annotated_count = getattr(obj, "enrollments_count", None)
        if annotated_count is not None:
            return annotated_count

        request = self.context.get("request")
        user = getattr(request, "user", None)
        enrollments = obj.enrollments.all()
        if user and getattr(user, "role", None) == "TUTOR":
            enrollments = enrollments.filter(student__tutor=user)
        return enrollments.count()

    def get_can_delete(self, obj):
        return False

    def get_course_context(self, obj):
        course = getattr(obj, "course", None)
        curriculum_subject = getattr(obj, "curriculum_subject", None)
        return {
            "course_id": course.id if course else None,
            "course_name": course.display_name if course else None,
            "grade_level": course.grade_level.name if course and course.grade_level else None,
            "section": course.section.name if course and course.section else None,
            "curriculum_subject_id": curriculum_subject.id if curriculum_subject else None,
            "curriculum_id": curriculum_subject.curriculum_id if curriculum_subject else None,
            "curriculum_name": (
                curriculum_subject.curriculum.name
                if curriculum_subject and curriculum_subject.curriculum
                else None
            ),
        }

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)
