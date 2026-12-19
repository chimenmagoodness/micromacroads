import os
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from apps.accounts.services import assert_active
from apps.notifications.services import notify
from .models import Conversation, ConversationParticipant, Message, MessageReadState

ALLOWED_ATTACHMENT_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".txt", ".mp4"}


def validate_attachment(uploaded):
    if not uploaded:
        return
    ext = os.path.splitext(uploaded.name)[1].lower()
    if ext not in ALLOWED_ATTACHMENT_EXTENSIONS:
        raise ValidationError(f"Attachment type '{ext}' is not allowed.")
    if getattr(uploaded, "size", 0) > 25 * 1024 * 1024:
        raise ValidationError("Attachment exceeds 25 MB.")


@transaction.atomic
def get_or_create_conversation(*, users, actor, subject="", campaign=None, proposal=None, licensing_request=None):
    assert_active(actor)
    user_ids = {u.pk for u in users} | {actor.pk}
    # Find an existing conversation with exactly this participant set + same context ids
    candidates = Conversation.objects.filter(campaign=campaign, proposal=proposal, licensing_request=licensing_request)
    for conv in candidates:
        pids = set(conv.participants.values_list("user_id", flat=True))
        if pids == user_ids:
            return conv
    conv = Conversation.objects.create(subject=subject, campaign=campaign, proposal=proposal, licensing_request=licensing_request)
    ConversationParticipant.objects.bulk_create([ConversationParticipant(conversation=conv, user_id=uid) for uid in user_ids])
    return conv


def is_participant(user, conversation):
    return ConversationParticipant.objects.filter(conversation=conversation, user=user).exists()


def require_participant(user, conversation):
    if not is_participant(user, conversation):
        raise PermissionDenied("You are not a participant in this conversation.")


@transaction.atomic
def send_message(*, conversation, actor, body, attachment=None, attachment_reference=""):
    assert_active(actor)
    require_participant(actor, conversation)
    if not (body or "").strip() and not attachment and not attachment_reference:
        raise ValidationError("Message body is required.")
    validate_attachment(attachment)
    msg = Message.objects.create(conversation=conversation, sender=actor, body=body, attachment=attachment, attachment_reference=attachment_reference)
    conversation.last_message_at = timezone.now()
    conversation.save(update_fields=["last_message_at", "updated_at"])
    for uid in conversation.participants.exclude(user=actor).values_list("user_id", flat=True):
        from apps.accounts.models import User
        recipient = User.objects.filter(pk=uid).first()
        if recipient:
            notify(recipient=recipient, title="New message", body=(body[:200] if body else "Attachment received"), notification_type="message", related=conversation)
    return msg


def mark_read(*, conversation, user):
    require_participant(user, conversation)
    state, _ = MessageReadState.objects.get_or_create(conversation=conversation, user=user)
    state.last_read_at = timezone.now()
    state.save(update_fields=["last_read_at"])
    return state


def unread_count(user, conversation):
    state = MessageReadState.objects.filter(conversation=conversation, user=user).first()
    qs = Message.objects.filter(conversation=conversation).exclude(sender=user)
    if state and state.last_read_at:
        qs = qs.filter(created_at__gt=state.last_read_at)
    return qs.count()
