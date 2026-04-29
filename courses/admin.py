from django.contrib import admin
from .models import (
    SchoolYear,
    Subject,
    Enrollment,
    Exercise,
    StudentExerciseResult,
    Notification,
    Observation,
    Absence,
    TeacherEvaluation,
    TeacherEvaluationQuestion,
    TeacherEvaluationExtraResponse,
    AcademicPeriod,
    Bulletin,
    BulletinEntry,
    CalendarEvent,
    TeacherAttendanceShift,
)


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("id", "tenant", "code", "name", "teacher", "created_at")
    search_fields = ("code", "name", "teacher__email")
    list_filter = (
        "tenant",
        "teacher",
    )


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("id", "tenant", "subject", "student", "created_at")
    search_fields = ("subject__code", "student__email")
    list_filter = ("tenant", "subject")


@admin.register(Exercise)
class ExerciseAdmin(admin.ModelAdmin):
    list_display = ("id", "tenant", "subject", "name", "order")
    search_fields = ("subject__code", "name")
    list_filter = ("tenant", "subject")


@admin.register(StudentExerciseResult)
class StudentExerciseResultAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "enrollment",
        "exercise",
        "status",
        "score",
        "created_at",
        "updated_at",
    )
    search_fields = ("enrollment__student__email", "exercise__name")
    list_filter = ("tenant", "status", "exercise__subject")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "user",
        "notification_type",
        "title",
        "is_read",
        "created_at",
    )
    search_fields = ("user__email", "title", "message")
    list_filter = ("tenant", "notification_type", "is_read", "created_at")
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(Observation)
class ObservationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "student",
        "teacher",
        "category",
        "title",
        "subject",
        "created_at",
    )
    search_fields = ("student__email", "teacher__email", "title", "description")
    list_filter = ("tenant", "category", "created_at", "subject")
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(Absence)
class AbsenceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "enrollment",
        "date",
        "justified",
        "recorded_by",
        "created_at",
    )
    search_fields = (
        "enrollment__student__email",
        "enrollment__subject__code",
        "reason",
    )
    list_filter = ("tenant", "justified", "date", "enrollment__subject")
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(TeacherEvaluation)
class TeacherEvaluationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "teacher",
        "enrollment",
        "academic_period",
        "overall_score_display",
        "created_at",
    )
    search_fields = (
        "teacher__email",
        "enrollment__student__email",
        "enrollment__subject__code",
        "enrollment__course_subject__code",
    )
    list_filter = ("academic_period", "teacher", "tenant")
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50

    @staticmethod
    def overall_score_display(obj):
        return obj.overall_score

    overall_score_display.short_description = "Promedio"


@admin.register(TeacherEvaluationQuestion)
class TeacherEvaluationQuestionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "code",
        "prompt",
        "question_type",
        "is_required",
        "is_active",
        "display_order",
        "created_at",
    )
    search_fields = ("prompt", "code", "tenant__name")
    list_filter = ("tenant", "question_type", "is_required", "is_active")
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50


@admin.register(TeacherEvaluationExtraResponse)
class TeacherEvaluationExtraResponseAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "evaluation",
        "question",
        "numeric_score",
        "created_at",
    )
    search_fields = (
        "evaluation__teacher__email",
        "evaluation__enrollment__student__email",
        "question__prompt",
    )
    list_filter = ("tenant", "question__question_type", "question__is_active")
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50


@admin.register(AcademicPeriod)
class AcademicPeriodAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "year",
        "sequence",
        "is_closed",
        "closed_at",
        "created_by",
        "created_at",
    )
    search_fields = ("year",)
    list_filter = ("tenant", "year", "is_closed")
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(SchoolYear)
class SchoolYearAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "start_date",
        "end_date",
        "enrollment_open_date",
        "enrollment_close_date",
        "evaluation_type",
        "is_active",
        "created_by",
        "created_at",
    )
    search_fields = ("tenant__name", "created_by__email")
    list_filter = ("evaluation_type", "is_active", "tenant")
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50


@admin.register(Bulletin)
class BulletinAdmin(admin.ModelAdmin):
    list_display = ("id", "tenant", "student", "academic_period", "created_at")
    search_fields = ("student__email",)
    list_filter = (
        "tenant",
        "academic_period__year",
        "academic_period__sequence",
    )
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(BulletinEntry)
class BulletinEntryAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "bulletin",
        "enrollment",
        "grade",
        "average_score",
        "graded_count",
        "total_exercises",
    )
    search_fields = ("bulletin__student__email", "enrollment__subject__code")
    list_filter = ("tenant", "bulletin__academic_period__year")
    list_per_page = 50


@admin.register(CalendarEvent)
class CalendarEventAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "subject",
        "title",
        "event_type",
        "start_time",
        "end_time",
        "created_at",
    )
    search_fields = ("subject__code", "title")
    list_filter = ("tenant", "event_type", "start_time", "subject")
    readonly_fields = ("created_at",)
    list_per_page = 50


@admin.register(TeacherAttendanceShift)
class TeacherAttendanceShiftAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tenant",
        "teacher",
        "working_date",
        "check_in_at",
        "check_out_at",
        "status_display",
        "created_at",
    )
    search_fields = (
        "teacher__email",
        "teacher__first_name",
        "teacher__last_name",
        "tenant__name",
    )
    list_filter = (
        "tenant",
        "working_date",
        "check_in_at",
    )
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-working_date", "-check_in_at", "-id")
    list_per_page = 50

    @staticmethod
    def status_display(obj):
        return "Abierto" if obj.check_out_at is None else "Cerrado"

    status_display.short_description = "Estado"
