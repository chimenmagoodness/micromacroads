from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User
@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Platform access", {"fields": ("role", "email_verified")} ),)
    list_display = ("email", "username", "role", "is_active", "is_staff")
