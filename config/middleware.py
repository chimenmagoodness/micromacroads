"""Rate-limiting middleware using Django's cache (Redis in production).

Applies a fixed-window counter per (path, identifier) for sensitive endpoints.
Identifier defaults to the remote IP; for authenticated endpoints, the user id is
used instead to avoid penalising users behind shared NAT.

This is a lightweight implementation suitable for launch readiness. For high
traffic production, deploy a dedicated rate limiter (e.g. django-ratelimit or
an edge/CDN WAF) in front of the application.
"""
import time

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse


# Path prefix -> (max_requests, window_seconds)
RATE_LIMITS = {
    "/api/v1/": (20, 60),          # general API: 20 req/min
    "/api/v1/social-accounts/connect/": (5, 300),   # OAuth connect: 5 per 5 min
    "/api/v1/social-accounts/callback/": (5, 300),  # OAuth callback: 5 per 5 min
    "/accounts/": (10, 300),       # auth pages: 10 per 5 min
}


def _identifier(request):
    """Return a rate-limit key component: user id if authenticated, else IP."""
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return f"u:{user.pk}"
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        ip = xff.split(",")[0].strip()
    else:
        ip = request.META.get("REMOTE_ADDR", "unknown")
    return f"ip:{ip}"


class RateLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        for prefix, (limit, window) in RATE_LIMITS.items():
            if path.startswith(prefix):
                key = f"ratelimit:{prefix.strip('/')}:{_identifier(request)}"
                now = int(time.time())
                bucket = now // window
                full_key = f"{key}:{bucket}"
                created = cache.add(full_key, 1, window)
                if created:
                    count = 1
                else:
                    count = cache.incr(full_key)
                if count > limit:
                    retry_after = window - (now % window)
                    return HttpResponse(
                        "Rate limit exceeded. Try again later.",
                        status=429,
                        headers={"Retry-After": str(max(retry_after, 1))},
                    )
                break
        return self.get_response(request)
