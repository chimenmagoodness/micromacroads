from django.urls import path
from . import views
app_name = "public"
urlpatterns = [path("", views.home, name="home"), path("contact/", views.contact, name="contact")] + [path(f"{slug}/", views.page, {"slug": slug}, name=slug.replace("-", "_")) for slug in ("about", "how-it-works", "brands", "creators", "pricing", "marketplace", "faq", "help", "terms", "privacy")]
