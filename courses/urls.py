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
    AcademicPeriodViewSet,
    AcademicSettingsView,
    GradingScaleViewSet,
    MyBulletinsView,
    BulletinDetailView,
)

router = DefaultRouter()
router.register(r"subjects", SubjectViewSet, basename="subject")
router.register(r"exercises", ExerciseViewSet, basename="exercise")
router.register(r"results", StudentExerciseResultViewSet, basename="result")
router.register(r"notifications", NotificationViewSet, basename="notification")
router.register(r"calendar", CalendarViewSet, basename="calendar")
router.register(r"announcements", AnnouncementViewSet, basename="announcement")
router.register(r"observations", ObservationViewSet, basename="observation")
router.register(r"absences", AbsenceViewSet, basename="absence")
router.register(r"academic-periods", AcademicPeriodViewSet, basename="academic-period")
router.register(r"grading-scales", GradingScaleViewSet, basename="grading-scale")

urlpatterns = [
    path("", include(router.urls)),
    path(
        "academic-settings/", AcademicSettingsView.as_view(), name="academic-settings"
    ),
    path(
        "enrollments/<int:pk>/results/",
        EnrollmentResultsView.as_view({"get": "list_results"}),
        name="enrollment-results",
    ),
    path("my-enrollments/", MyEnrollmentsView.as_view(), name="my-enrollments"),
    path(
        "student-dashboard/", StudentDashboardView.as_view(), name="student-dashboard"
    ),
    path("my-bulletins/", MyBulletinsView.as_view(), name="my-bulletins"),
    path(
        "my-bulletins/<int:pk>/",
        BulletinDetailView.as_view(),
        name="bulletin-detail",
    ),
]
