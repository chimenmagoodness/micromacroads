from .models import BrandMembership, BrandProfile

ROLE_PERMISSIONS = {
    BrandMembership.Role.OWNER: {"manage", "campaigns", "review", "crm", "finance", "team"},
    BrandMembership.Role.ADMIN: {"manage", "campaigns", "review", "crm", "finance", "team"},
    BrandMembership.Role.MANAGER: {"campaigns", "review", "crm"},
    BrandMembership.Role.REVIEWER: {"review"},
    BrandMembership.Role.MEMBER: set(),
}

def accessible_brands(user, permission=None):
    if not user.is_authenticated or not user.is_active or user.suspended_at:
        return BrandProfile.objects.none()
    memberships = BrandMembership.objects.filter(user=user, status=BrandMembership.Status.ACTIVE)
    if permission:
        memberships = [m.brand_id for m in memberships if permission in ROLE_PERMISSIONS.get(m.role, set())]
        return BrandProfile.objects.filter(pk__in=memberships)
    return BrandProfile.objects.filter(memberships__in=memberships).distinct()

def has_brand_permission(user, brand, permission):
    if not user.is_authenticated or not user.is_active or user.suspended_at:
        return False
    return BrandMembership.objects.filter(brand=brand, user=user, status=BrandMembership.Status.ACTIVE, role__in=[role for role, permissions in ROLE_PERMISSIONS.items() if permission in permissions]).exists()

def require_brand_permission(user, brand, permission):
    from django.core.exceptions import PermissionDenied
    if not has_brand_permission(user, brand, permission):
        raise PermissionDenied
