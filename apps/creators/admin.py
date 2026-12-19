from django.contrib import admin
from .models import CreatorProfile

@admin.register(CreatorProfile)
class CreatorProfileAdmin(admin.ModelAdmin):
    list_display = ("display_name", "niche", "country", "profile_complete", "created_at")
    search_fields = ("display_name", "user__email", "niche")
    readonly_fields = ("created_at", "updated_at")
