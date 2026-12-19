from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.audit.services import record_event
from apps.brands.permissions import require_brand_permission
from apps.reservations.models import Participant, Reservation
from .models import Deliverable


@transaction.atomic
def create_deliverable(*, participant, actor, title, deliverable_type="video", description="", platform="", due_date=None, instructions=""):
    if not (actor.is_superuser or actor.role == "admin"):
        require_brand_permission(actor, participant.campaign.brand, "campaigns")
    return Deliverable.objects.create(participant=participant, campaign=participant.campaign, creator=participant.creator, title=title, deliverable_type=deliverable_type, description=description, platform=platform, due_date=due_date, instructions=instructions)
