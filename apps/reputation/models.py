import uuid
from decimal import Decimal
from django.db import models


class ReputationProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.OneToOneField("creators.CreatorProfile", on_delete=models.CASCADE, related_name="reputation")
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, help_text="0-100, null until enough review history exists")
    completed_campaigns = models.PositiveIntegerField(default=0)
    approved_submissions = models.PositiveIntegerField(default=0)
    rejected_submissions = models.PositiveIntegerField(default=0)
    revision_requests = models.PositiveIntegerField(default=0)
    total_reviews = models.PositiveIntegerField(default=0)
    on_time_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    rating_average = models.DecimalField(max_digits=3, decimal_places=2, null=True, blank=True)
    rating_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Reputation {self.creator_id}: {self.score}"
