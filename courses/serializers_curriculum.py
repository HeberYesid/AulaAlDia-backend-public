from rest_framework import serializers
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


class CurriculumSerializer(serializers.ModelSerializer):
    grade_level_name = serializers.CharField(source="grade_level.name", read_only=True)
    course_name = serializers.CharField(source="course.display_name", read_only=True)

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
            "is_default",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        request = self.context.get("request")
        validated_data["tenant"] = _resolve_tenant_or_raise(request)
        return super().create(validated_data)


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
