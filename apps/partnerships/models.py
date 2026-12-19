import uuid
from django.conf import settings
from django.db import models


class Partnership(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING_SIGNATURE = "pending_signature", "Pending signature"
        EXECUTED = "executed", "Executed"
        EXPIRED = "expired", "Expired"
        TERMINATED = "terminated", "Terminated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="partnerships")
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="partnerships")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True, blank=True, related_name="partnerships")
    title = models.CharField(max_length=200)
    scope = models.TextField(blank=True)
    platforms = models.JSONField(default=list, blank=True)
    territory = models.CharField(max_length=120, blank=True)
    duration_days = models.PositiveIntegerField(default=30)
    fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    signature_document = models.ForeignKey("partnerships.Document", on_delete=models.SET_NULL, null=True, blank=True, related_name="partnerships")
    signed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("creator", "status"))]

    def __str__(self):
        return self.title


class Document(models.Model):
    """E-signature document boundary (Part 4). Signature execution is a real provider step — never faked."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING_SIGNATURE = "pending_signature", "Pending signature"
        SIGNED = "signed", "Signed"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200)
    reference = models.CharField(max_length=120, unique=True, db_index=True)
    parties = models.JSONField(default=list, blank=True)
    document_url = models.URLField(blank=True, help_text="Safe reference to stored document; not an executable")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT, db_index=True)
    signature_provider = models.CharField(max_length=40, blank=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    signed_by = models.ManyToManyField(settings.AUTH_USER_MODEL, through="partnerships.DocumentSignature", related_name="signed_documents")
    signed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class DocumentSignature(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="signatures")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    signed_at = models.DateTimeField(null=True, blank=True)
    signature_method = models.CharField(max_length=40, blank=True)
    provider_reference = models.CharField(max_length=120, blank=True)
