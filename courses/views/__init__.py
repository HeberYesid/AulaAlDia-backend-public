"""
Course views module.
Re-exports views for routing.
"""

from .subjects import (
    SubjectViewSet,
    MyEnrollmentsView,
)

from .exercises import (
    ExerciseViewSet,
    EnrollmentResultsView,
    StudentExerciseResultViewSet,
)

from .dashboard import (
    NotificationViewSet,
    StudentDashboardView,
)

from .calendar_events import (
    CalendarViewSet,
    AnnouncementViewSet,
)

from .tracking import (
    ObservationViewSet,
    AbsenceViewSet,
)

from .academic import (
    SchoolYearViewSet,
    AcademicPeriodViewSet,
    AcademicSettingsView,
    ActiveSchoolYearStatusView,
    GradingScaleViewSet,
    MyBulletinsView,
    BulletinDetailView,
)

__all__ = [
    "SubjectViewSet",
    "MyEnrollmentsView",
    "ExerciseViewSet",
    "EnrollmentResultsView",
    "StudentExerciseResultViewSet",
    "NotificationViewSet",
    "StudentDashboardView",
    "CalendarViewSet",
    "AnnouncementViewSet",
    "ObservationViewSet",
    "AbsenceViewSet",
    "SchoolYearViewSet",
    "AcademicPeriodViewSet",
    "AcademicSettingsView",
    "ActiveSchoolYearStatusView",
    "GradingScaleViewSet",
    "MyBulletinsView",
    "BulletinDetailView",
]
