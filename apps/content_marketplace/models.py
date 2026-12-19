import uuid
from decimal import Decimal
from django.core.validators import MinValueValidator
from django.db import models


class ContentListing(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING_REVIEW = "pending_review", "Pending review"
        PUBLISHED = "published", "Published"
        UNAVAILABLE = "unavailable", "Unavailable"
        LICENSED = "licensed", "Licensed"
        REJECTED = "rejected", "Rejected"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="content_listings")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    preview_reference = models.CharField(max_length=500, blank=True, help_text="Protected preview reference, never a public unrestricted download")
    published_url = models.URLField(blank=True)
    category = models.CharField(max_length=80, blank=True)
    niche = models.CharField(max_length=80, blank=True)
    platforms = models.JSONField(default=list, blank=True)
    caption = models.TextField(blank=True)
    hashtags = models.JSONField(default=list, blank=True)
    performance_summary = models.JSONField(default=dict, blank=True, help_text="{views,likes,source,observed_at} - source must be labelled honestly")
    asking_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    is_available = models.BooleanField(default=True)
    licensing_options = models.JSONField(default=list, blank=True)
    rights_declaration = models.TextField(blank=True)
    rights_declared_at = models.DateTimeField(null=True, blank=True)
    review_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("status", "is_available")), models.Index(fields=("creator", "status")), models.Index(fields=("category",))]

    def __str__(self):
        return self.title


class ListingFavorite(models.Model):
    brand_user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="listing_favorites")
    listing = models.ForeignKey(ContentListing, on_delete=models.CASCADE, related_name="favorites")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("brand_user", "listing"), name="unique_listing_favorite")]
