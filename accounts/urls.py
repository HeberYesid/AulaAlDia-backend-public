from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView
from .views import (
    RegisterView,
    LoginView,
    VerifyCodeView,
    ResendCodeView,
    MeView,
    RegisterTeacherView,
    RegisterTutorView,
    ProfileView,
    ChangePasswordView,
    ForgotPasswordView,
    ResetPasswordView,
    CheckUserExistsView,
    ContactMessageView,
    GoogleLoginView,
    CompleteGoogleRegistrationView,
)

urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    path("register-teacher/", RegisterTeacherView.as_view(), name="register-teacher"),
    path("register-tutor/", RegisterTutorView.as_view(), name="register-tutor"),
    path("login/", LoginView.as_view(), name="login"),
    path("google-login/", GoogleLoginView.as_view(), name="google-login"),
    path("complete-google-registration/", CompleteGoogleRegistrationView.as_view(), name="complete-google-registration"),
    path("verify-code/", VerifyCodeView.as_view(), name="verify-code"),
    path("resend-code/", ResendCodeView.as_view(), name="resend-code"),
    path("me/", MeView.as_view(), name="me"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("change-password/", ChangePasswordView.as_view(), name="change-password"),
    path("forgot-password/", ForgotPasswordView.as_view(), name="forgot-password"),
    path("reset-password/", ResetPasswordView.as_view(), name="reset-password"),
    path("check-user-exists/", CheckUserExistsView.as_view(), name="check-user-exists"),
    path("contact/", ContactMessageView.as_view(), name="contact"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
]
