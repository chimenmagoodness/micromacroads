from rest_framework import permissions
from apps.accounts.models import User


class IsActiveNotSuspended(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and u.is_active and not u.suspended_at)


class IsCreator(IsActiveNotSuspended):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role == User.Role.CREATOR


class IsBrandUser(IsActiveNotSuspended):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role == User.Role.BRAND


class IsStaffOrAdmin(IsActiveNotSuspended):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (request.user.is_superuser or request.user.role in (User.Role.ADMIN, User.Role.STAFF))


class IsPlatformAdmin(IsActiveNotSuspended):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (request.user.is_superuser or request.user.role == User.Role.ADMIN)
