from django.urls import path
from . import views
app_name = "brand"
urlpatterns = [path("", views.dashboard, name="overview")] + [path(f"{slug}/", views.dashboard, {"page": slug}, name=slug) for slug in ("campaigns", "create", "creators", "invitations", "marketplace", "licensing", "crm", "proposals", "deliverables", "invoices", "reminders", "finance", "analytics", "messages", "team", "notifications", "settings")]
