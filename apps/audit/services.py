from .models import AuditEvent

def record_event(*, actor, action, target, metadata=None):
    safe_metadata = metadata or {}
    target_type = target._meta.label if target is not None else ""
    target_id = str(target.pk) if target is not None else ""
    return AuditEvent.objects.create(actor=actor if getattr(actor, "is_authenticated", False) else None, action=action, target_type=target_type, target_id=target_id, metadata=safe_metadata)
