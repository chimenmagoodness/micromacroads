from django.contrib.auth import views as auth_views
from django.urls import path
from . import views

app_name = "accounts"
urlpatterns = [
    path("signup/", views.signup, name="signup"), path("login/", views.EmailLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"), path("redirect/", views.role_redirect, name="redirect"),
    path("onboarding/", views.onboarding, name="onboarding"), path("settings/", views.settings_page, name="settings"),
    path("verify-email/", views.verification_notice, name="verify_email"), path("verify-email/<token>/", views.verify_email, name="verify_email_token"), path("password-reset/", views.password_reset, name="password_reset"),
    path("password-reset/done/", auth_views.PasswordResetDoneView.as_view(template_name="auth/password_reset_done.html"), name="password_reset_done"),
    path("reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(template_name="auth/password_reset_confirm.html", success_url="/accounts/reset/complete/"), name="password_reset_confirm"),
    path("reset/complete/", auth_views.PasswordResetCompleteView.as_view(template_name="auth/password_reset_complete.html"), name="password_reset_complete"),
]
