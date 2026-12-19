import uuid
from decimal import Decimal
from django.conf import settings
from django.db import models


class SubscriptionPlan(models.Model):
    """Configurable subscription plans for brands, creators or organizations."""

    class Audience(models.TextChoices):
        BRAND = "brand", "Brand"
        CREATOR = "creator", "Creator"
        ORGANIZATION = "organization", "Organization"

    class BillingInterval(models.TextChoices):
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    class PlanStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    audience = models.CharField(max_length=20, choices=Audience.choices, db_index=True)
    billing_interval = models.CharField(max_length=12, choices=BillingInterval.choices, default=BillingInterval.MONTHLY)
    price = models.DecimalField(max_digits=14, decimal_places=2, validators=[__import__("django.core.validators", fromlist=["MinValueValidator"]).MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="NGN")
    features = models.JSONField(default=dict, help_text="e.g. {\"campaign_limit\":10,\"team_member_limit\":5,\"advanced_analytics\":true}")
    trial_days = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    status = models.CharField(max_length=20, choices=PlanStatus.choices, default=PlanStatus.ACTIVE)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="subscription_plans_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["name", "billing_interval"], name="unique_plan_name_interval"),
        ]
        indexes = [models.Index(fields=("audience", "billing_interval", "is_active"))]

    def __str__(self):
        return f"{self.name} ({self.audience})"


class Subscription(models.Model):
    """Active subscription linking a user/org to a plan with billing status."""

    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past due"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="subscriptions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscriptions")
    brand = models.ForeignKey("brands.BrandProfile", on_delete=models.CASCADE, related_name="subscriptions", null=True, blank=True)
    creator = models.ForeignKey("creators.CreatorProfile", on_delete=models.CASCADE, related_name="subscriptions", null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TRIALING, db_index=True)
    trial_start = models.DateTimeField(null=True, blank=True)
    trial_end = models.DateTimeField(null=True, blank=True)
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    auto_renew = models.BooleanField(default=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    payment_transaction = models.ForeignKey("payments.PaymentTransaction", on_delete=models.SET_NULL, null=True, blank=True, related_name="subscriptions")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "user"], condition=models.Q(status__in=["trialing", "active", "past_due"]), name="unique_active_subscription_per_user_plan"),
        ]
        indexes = [models.Index(fields=("user", "status")), models.Index(fields=("brand", "status")), models.Index(fields=("creator", "status"))]

    def __str__(self):
        return f"{self.user_id} · {self.plan.name} · {self.status}"


class SubscriptionTransaction(models.Model):
    """Billing history: payment attempts for subscriptions."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, related_name="transactions")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status.choices, db_index=True)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    provider_response = models.JSONField(default=dict, blank=True)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=("subscription", "status"))]


class PlatformFeeRule(models.Model):
    """Configurable platform service fees (percentage/fixed) for monetization."""

    class FeeType(models.TextChoices):
        CAMPAIGN_CREATION = "campaign_creation", "Campaign creation"
        LICENSING = "licensing", "Licensing"
        SUBSCRIPTION = "subscription", "Subscription"

    class Model(models.TextChoices):
        PERCENTAGE = "percentage", "Percentage"
        FIXED = "fixed", "Fixed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fee_type = models.CharField(max_length=40, choices=FeeType.choices, db_index=True)
    fee_model = models.CharField(max_length=20, choices=Model.choices, default=Model.PERCENTAGE)
    rate = models.DecimalField(max_digits=8, decimal_places=6, default=Decimal("0"), help_text="Percentage as 0.05 = 5% for percentage model")
    fixed_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"), help_text="Used for fixed model")
    currency = models.CharField(max_length=3, default="NGN")
    campaign_type = models.CharField(max_length=24, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    effective_from = models.DateField(auto_now_add=True)
    effective_to = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-effective_from"]
        indexes = [models.Index(fields=("fee_type", "is_active"))]

    def __str__(self):
        return f"Fee {self.fee_type} {self.rate} {self.currency}"
