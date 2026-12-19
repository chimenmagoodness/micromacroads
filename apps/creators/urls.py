from django.urls import path
from . import views
app_name = "creator"
urlpatterns = [path("", views.dashboard, name="overview")] + [path(f"{slug}/", views.dashboard, {"page": slug}, name=slug) for slug in ("discover", "campaigns", "submissions", "earnings", "marketplace", "invitations", "partnerships", "analytics", "reputation", "messages", "notifications", "profile")]
