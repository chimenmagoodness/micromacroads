import uuid
from django.conf import settings
from django.db import models


class SocialAccount(models.Model):
    class Platform(models.TextChoices):
        TIKTOK = "tiktok", "TikTok"
        INSTAGRAM = "instagram", "Instagram"
        YOUTUBE = "youtube", "YouTube"
        X = "x", "X"
        OTHER = "other", "Other"

    class ConnectionState(models.TextChoices):
        NOT_CONNECTED = "not_connected", "Not connected"
        AUTHORIZATION_PENDING = "authorization_pending", "Authorization pending"
        CONNECTED = "connected", "Connected"
        REAUTHORIZATION_REQUIRED = "reauthorization_required", "Reauthorization required"
        PERMISSION_LIMITED = "permission_limited", "Permission limited"
        DISCONNECTED = "disconnected", "Disconnected"
        ERROR = "error", "Error"

    class Verification(models.TextChoices):
        UNVERIFIED = "unverified", "Unverified"
        PENDING = "pending", "Pending review"
        VERIFIED = "verified", "Verified"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="social_accounts")
    platform = models.CharField(max_length=16, choices=Platform.choices)
    handle = models.CharField(max_length=120, blank=True)
    profile_url = models.URLField(blank=True)
    display_name = models.CharField(max_length=120, blank=True)
    avatar_url = models.URLField(blank=True)

    # OAuth / connection
    connection_state = models.CharField(max_length=32, choices=ConnectionState.choices, default=ConnectionState.NOT_CONNECTED, db_index=True)
    granted_scopes = models.TextField(blank=True, help_text="JSON array of OAuth scopes granted by the provider")
    token_encrypted = models.TextField(blank=True, help_text="Fernet-encrypted OAuth access token")
    token_expires_at = models.DateTimeField(null=True, blank=True)
    refresh_token_encrypted = models.TextField(blank=True, help_text="Fernet-encrypted OAuth refresh token")

    # Sync / ownership
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_error_category = models.CharField(max_length=60, blank=True)
    ownership_confirmed = models.BooleanField(default=False)
    ownership_confirmed_at = models.DateTimeField(null=True, blank=True)
    ownership_method = models.CharField(max_length=60, blank=True)

    # Consent
    consent_version = models.CharField(max_length=40, blank=True)
    consented_at = models.DateTimeField(null=True, blank=True)

    disconnected_at = models.DateTimeField(null=True, blank=True)

    # Provider verification (distinct from platform ownership confirmation)
    verification_status = models.CharField(max_length=16, choices=Verification.choices, default=Verification.UNVERIFIED, db_index=True)
    verification_method = models.CharField(max_length=60, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("creator", "platform", "handle"), name="unique_creator_social_handle")]
        indexes = [models.Index(fields=("platform", "connection_state")), models.Index(fields=("creator", "connection_state"))]

    def __str__(self): return f"{self.platform}: {self.handle or self.id}"

    @property
    def is_connected(self):
        return self.connection_state == self.ConnectionState.CONNECTED


class OAuthState(models.Model):
    """One-time OAuth state nonce used to validate provider callbacks (Section 2)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=120, unique=True, db_index=True)
    provider = models.CharField(max_length=40)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="oauth_states")
    redirect_uri = models.URLField()
    scopes = models.TextField(blank=True, help_text="JSON array of requested scopes")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=("state", "expires_at"))]

    def __str__(self): return f"{self.provider}:{self.state[:8]}"

    @property
    def is_expired(self):
        from django.utils import timezone
        return timezone.now() >= self.expires_at

