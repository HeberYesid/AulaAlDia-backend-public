from unittest.mock import MagicMock
from accounts.permissions import IsAdmin, IsTeacher, IsStudent, IsGlobalAdmin

class TestPermissions:
    def setup_method(self):
        self.request = MagicMock()
        self.view = MagicMock()
        self.user = MagicMock()
        self.request.user = self.user

    def test_is_admin_permission_true(self):
        self.user.is_authenticated = True
        self.user.role = "ADMIN"
        permission = IsAdmin()
        assert permission.has_permission(self.request, self.view) is True

    def test_is_admin_permission_false(self):
        self.user.is_authenticated = True
        self.user.role = "STUDENT"
        permission = IsAdmin()
        assert permission.has_permission(self.request, self.view) is False

        self.user.is_authenticated = False
        self.user.role = "ADMIN"
        assert permission.has_permission(self.request, self.view) is False

    def test_is_teacher_permission_true(self):
        self.user.is_authenticated = True
        self.user.role = "TEACHER"
        permission = IsTeacher()
        assert permission.has_permission(self.request, self.view) is True

    def test_is_teacher_permission_false(self):
        self.user.is_authenticated = True
        self.user.role = "STUDENT"
        permission = IsTeacher()
        assert permission.has_permission(self.request, self.view) is False

    def test_is_student_permission_true(self):
        self.user.is_authenticated = True
        self.user.role = "STUDENT"
        permission = IsStudent()
        assert permission.has_permission(self.request, self.view) is True

    def test_is_student_permission_false(self):
        self.user.is_authenticated = True
        self.user.role = "TEACHER"
        permission = IsStudent()
        assert permission.has_permission(self.request, self.view) is False

    def test_is_global_admin_permission_true(self):
        self.user.is_authenticated = True
        self.user.is_global_admin = True
        permission = IsGlobalAdmin()
        assert permission.has_permission(self.request, self.view) is True

    def test_is_global_admin_permission_false_no_attr(self):
        self.user.is_authenticated = True
        # Delete is_global_admin attribute to test getattr default
        del self.user.is_global_admin 
        permission = IsGlobalAdmin()
        assert permission.has_permission(self.request, self.view) is False

    def test_is_global_admin_permission_false_unauthenticated(self):
        self.user.is_authenticated = False
        self.user.is_global_admin = True
        permission = IsGlobalAdmin()
        assert permission.has_permission(self.request, self.view) is False
