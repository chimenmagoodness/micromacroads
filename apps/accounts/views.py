from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, PasswordResetView, PasswordResetDoneView, PasswordResetConfirmView, PasswordResetCompleteView
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from .forms import SignupForm, LoginForm, ProfileSetupForm
from .models import User

def signup(request):
    requested_role = request.GET.get("role")
    initial = {"role": requested_role} if requested_role in (User.Role.CREATOR, User.Role.BRAND) else None
    form = SignupForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("accounts:onboarding")
    return render(request, "auth/signup.html", {"form": form})

class EmailLoginView(LoginView):
    template_name = "auth/login.html"
    authentication_form = LoginForm

def role_redirect(request):
    user = request.user
    if not user.is_authenticated: return redirect("accounts:login")
    if user.is_superuser or user.role in (User.Role.ADMIN, User.Role.STAFF): return redirect("admin_dashboard:overview")
    if user.role == User.Role.BRAND: return redirect("brand:overview")
    return redirect("creator:overview")

@login_required
def onboarding(request):
    if request.user.role not in (User.Role.BRAND, User.Role.CREATOR):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    setup_form = ProfileSetupForm(request.POST or None)
    setup_form.fields["name"].label = "Company or brand name" if request.user.role == User.Role.BRAND else "Your display name"
    if request.method == "POST" and setup_form.is_valid():
        name = setup_form.cleaned_data["name"]
        if request.user.role == User.Role.BRAND:
            from apps.brands.models import BrandProfile
            from apps.brands.services import ensure_owner_membership
            brand, _ = BrandProfile.objects.get_or_create(user=request.user, defaults={"company_name": name})
            ensure_owner_membership(brand, request.user)
            return redirect("brand:overview")
        from apps.creators.models import CreatorProfile
        CreatorProfile.objects.get_or_create(user=request.user, defaults={"display_name": name[:120]})
        return redirect("creator:overview")
    return render(request, "auth/onboarding.html", {"setup_form": setup_form})

@login_required
def settings_page(request):
    return render(request, "auth/settings.html")

@login_required
def verification_notice(request):
    if request.method == "POST":
        from .services import send_email_verification
        if request.user.email_verified:
            messages.info(request, "Your email is already verified.")
        else:
            send_email_verification(request.user)
            messages.info(request, "If outbound email is configured, a verification link was sent. Your account is not marked verified until you open that link.")
        return redirect("accounts:settings")
    if request.user.email_verified:
        messages.success(request, "Your email is verified.")
    else:
        messages.info(request, "Email verification is available via a link sent to your address. This account is not verified yet.")
    return render(request, "auth/verification.html")


@login_required
def verify_email(request, token):
    from .services import verify_email_token
    from django.core.exceptions import ValidationError
    try:
        verify_email_token(token)
        messages.success(request, "Email verified.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
    return redirect("accounts:settings")

password_reset = PasswordResetView.as_view(template_name="auth/password_reset.html", email_template_name="auth/password_reset_email.txt", success_url=reverse_lazy("accounts:password_reset_done"))
