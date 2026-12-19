import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Lead(models.Model):
    class PipelineStage(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        INTERESTED = "interested", "Interested"
        PROPOSAL_SENT = "proposal_sent", "Proposal sent"
        NEGOTIATION = "negotiation", "Negotiation"
        WON = "won", "Won"
        LOST = "lost", "Lost"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="crm_leads")
    company_name = models.CharField(max_length=200)
    website = models.URLField(blank=True)
    industry = models.CharField(max_length=100, blank=True)
    lead_source = models.CharField(max_length=80, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_leads")
    status = models.CharField(max_length=20, choices=PipelineStage.choices, default=PipelineStage.NEW, db_index=True)
    estimated_value = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    notes = models.TextField(blank=True)
    follow_up_date = models.DateTimeField(null=True, blank=True)
    tags = models.JSONField(default=list, blank=True)
    is_client = models.BooleanField(default=False)
    converted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("brand", "status")), models.Index(fields=("brand", "follow_up_date"))]

    def __str__(self):
        return self.company_name


class Contact(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="crm_contacts")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="contacts", null=True, blank=True)
    name = models.CharField(max_length=160)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("brand", "email"))]

    def __str__(self):
        return self.name


class LeadActivity(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="crm_activities")
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="activities")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    activity_type = models.CharField(max_length=40, default="note")
    description = models.TextField(blank=True)
    activity_at = models.DateTimeField(auto_now_add=True)
    follow_up_date = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-activity_at"]
