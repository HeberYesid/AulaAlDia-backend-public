from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    SubjectViewSet,
    ExerciseViewSet,
    StudentExerciseResultViewSet,
    EnrollmentResultsView,
    MyEnrollmentsView,
    NotificationViewSet,
    StudentDashboardView,
    CalendarViewSet,
    AnnouncementViewSet,
    ObservationViewSet,
    AbsenceViewSet,
    TeacherEvaluationViewSet,
    TeacherEvaluationQuestionViewSet,
    SchoolYearViewSet,
    AcademicPeriodViewSet,
    AcademicSettingsView,
    ActiveSchoolYearStatusView,
    MyBulletinsView,
    BulletinDetailView,
    TeacherAttendanceViewSet,
    ScheduleViewSet,
)

from .views.academic import (
    AdminBulletinsView,
    AdminBulletinDetailView,
    AdminBulletinApproveView,
    AdminBulletinIssueView,
    AdminBulletinOfficialPDFView,
    MyBulletinOfficialPDFView,
)

from .views_curriculum import (
    GradeLevelViewSet,
    CourseSectionViewSet,
    CourseViewSet,
    CurriculumViewSet,
    CurriculumSubjectViewSet,
    CourseSubjectViewSet,
)

router = DefaultRouter()
router.include_format_suffixes = False
router.register(r"subjects", SubjectViewSet, basename="subject")
router.register(r"exercises", ExerciseViewSet, basename="exercise")
router.register(r"results", StudentExerciseResultViewSet, basename="result")
router.register(r"notifications", NotificationViewSet, basename="notification")
router.register(r"calendar", CalendarViewSet, basename="calendar")
router.register(r"announcements", AnnouncementViewSet, basename="announcement")
router.register(r"observations", ObservationViewSet, basename="observation")
router.register(r"absences", AbsenceViewSet, basename="absence")
router.register(
    r"teacher-evaluations",
    TeacherEvaluationViewSet,
    basename="teacher-evaluation",
)
router.register(
    r"teacher-evaluation-questions",
    TeacherEvaluationQuestionViewSet,
    basename="teacher-evaluation-question",
)
router.register(r"school-years", SchoolYearViewSet, basename="school-year")
router.register(r"academic-periods", AcademicPeriodViewSet, basename="academic-period")
router.register(r"teacher-attendance", TeacherAttendanceViewSet, basename="teacher-attendance")
router.register(r"schedules", ScheduleViewSet, basename="schedule")

# Nuevos endpoints (mallas y cursos)
router.register(r"grade-levels", GradeLevelViewSet, basename="grade-level")
router.register(r"course-sections", CourseSectionViewSet, basename="course-section")
router.register(r"courses", CourseViewSet, basename="course")
router.register(r"curriculums", CurriculumViewSet, basename="curriculum")
router.register(r"curriculum-subjects", CurriculumSubjectViewSet, basename="curriculum-subject")
router.register(r"course-subjects", CourseSubjectViewSet, basename="course-subject")

urlpatterns = [
    path("", include(router.urls)),
    path("academic-settings/", AcademicSettingsView.as_view(), name="academic-settings"),
    path(
        "active-school-year-status/",
        ActiveSchoolYearStatusView.as_view(),
        name="active-school-year-status",
    ),
    path(
        "enrollments/<int:pk>/results/",
        EnrollmentResultsView.as_view({"get": "list_results"}),
        name="enrollment-results",
    ),
    path("my-enrollments/", MyEnrollmentsView.as_view(), name="my-enrollments"),
    path("student-dashboard/", StudentDashboardView.as_view(), name="student-dashboard"),
    path("my-bulletins/", MyBulletinsView.as_view(), name="my-bulletins"),
    path(
        "my-bulletins/<int:pk>/",
        BulletinDetailView.as_view(),
        name="bulletin-detail",
    ),
    path(
        "my-bulletins/<int:pk>/official-pdf/",
        MyBulletinOfficialPDFView.as_view(),
        name="my-bulletin-official-pdf",
    ),
    path("admin-bulletins/", AdminBulletinsView.as_view(), name="admin-bulletins"),
    path(
        "admin-bulletins/<int:pk>/",
        AdminBulletinDetailView.as_view(),
        name="admin-bulletin-detail",
    ),
    path(
        "admin-bulletins/<int:pk>/approve/",
        AdminBulletinApproveView.as_view(),
        name="admin-bulletin-approve",
    ),
    path(
        "admin-bulletins/<int:pk>/issue/",
        AdminBulletinIssueView.as_view(),
        name="admin-bulletin-issue",
    ),
    path(
        "admin-bulletins/<int:pk>/official-pdf/",
        AdminBulletinOfficialPDFView.as_view(),
        name="admin-bulletin-official-pdf",
    ),
]
