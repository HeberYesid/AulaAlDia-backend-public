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

from .teacher_evaluations import (
    TeacherEvaluationViewSet,
    TeacherEvaluationQuestionViewSet,
)

from .academic import (
    SchoolYearViewSet,
    AcademicPeriodViewSet,
    AcademicSettingsView,
    ActiveSchoolYearStatusView,
    MyBulletinsView,
    BulletinDetailView,
)

from .teacher_attendance import TeacherAttendanceViewSet
from .schedules import ScheduleViewSet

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
    "TeacherEvaluationViewSet",
    "TeacherEvaluationQuestionViewSet",
    "SchoolYearViewSet",
    "AcademicPeriodViewSet",
    "AcademicSettingsView",
    "ActiveSchoolYearStatusView",
    "MyBulletinsView",
    "BulletinDetailView",
    "TeacherAttendanceViewSet",
    "ScheduleViewSet",
]
