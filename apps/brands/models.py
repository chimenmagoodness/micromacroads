import uuid
from django.utils.text import slugify
from django.conf import settings
from django.db import models

class BrandProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="brand_profile")
    company_name = models.CharField(max_length=160)
    website = models.URLField(blank=True)
    industry = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=80, blank=True)
    slug = models.SlugField(max_length=180, unique=True, blank=True)
    billing_email = models.EmailField(blank=True)
    billing_address = models.TextField(blank=True)
    logo_url = models.URLField(blank=True)
    settings = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.company_name)[:150] or str(self.id)[:8]
            candidate, index = base, 2
            while BrandProfile.objects.exclude(pk=self.pk).filter(slug=candidate).exists():
                candidate, index = f"{base}-{index}", index + 1
            self.slug = candidate
        super().save(*args, **kwargs)
    def __str__(self): return self.company_name

class BrandMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Administrator"
        MANAGER = "manager", "Campaign manager"
        REVIEWER = "reviewer", "Reviewer"
        MEMBER = "member", "Member"
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INVITED = "invited", "Invited"
        SUSPENDED = "suspended", "Suspended"
    brand = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="brand_memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.MEMBER)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=("brand", "user"), name="unique_brand_member")]
        indexes = [models.Index(fields=("user", "status")), models.Index(fields=("brand", "role", "status"))]
    def __str__(self): return f"{self.user_id} · {self.brand_id} · {self.role}"

class BrandInvitation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=16, choices=BrandMembership.Role.choices, default=BrandMembership.Role.MEMBER)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="brand_invitations_sent")
    expires_at = models.DateTimeField(db_index=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        indexes = [models.Index(fields=("brand", "email", "expires_at"))]
