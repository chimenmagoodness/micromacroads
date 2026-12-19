"""Request ID correlation filter for structured logging (Part I)."""
import logging
import threading

_local = threading.local()


class RequestIdFilter(logging.Filter):
    """Adds a request_id to each log record."""
    def filter(self, record):
        if not hasattr(record, "request_id"):
            record.request_id = getattr(_local, "request_id", "-")
        return True


def set_request_id(request_id: str):
    _local.request_id = request_id


def clear_request_id():
    if hasattr(_local, "request_id"):
        del _local.request_id
