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
            "is_active",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)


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
    course_name = serializers.CharField(source="course.display_name", read_only=True)
    curriculum_subject_name = serializers.CharField(
        source="curriculum_subject.name", read_only=True
    )

    class Meta:
        model = CourseSubject
        fields = [
            "id",
            "course",
            "course_name",
            "curriculum_subject",
            "curriculum_subject_name",
            "teacher",
            "code",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)
