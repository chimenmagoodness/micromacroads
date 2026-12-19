from django.urls import path
from .views import admin_dashboard

app_name = "admin_dashboard"
urlpatterns = [path("", admin_dashboard, name="overview")] + [path(f"{slug}/", admin_dashboard, {"page": slug}, name=slug) for slug in ("users", "creators", "brands", "campaigns", "reservations", "submissions", "deliverables", "verification", "risk", "disputes", "moderation", "licensing", "payments", "wallet", "invoices", "crm", "revenue", "analytics", "notifications", "support", "staff", "settings", "audit")]
