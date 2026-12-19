"""Health and readiness endpoints for observability (Part I).

Public endpoints return only lightweight status — no secrets, no infrastructure
details. Use with load balancers, Kubernetes probes, and monitoring.
"""
from django.http import JsonResponse
from django.db import connection
from django.core.cache import cache
from django.conf import settings
import time


def health(request):
    """Liveness probe: confirms the application process is running."""
    return JsonResponse({"status": "ok", "service": "micromacro-ads"})


def readiness(request):
    """Readiness probe: confirms DB and Redis are reachable.

    Returns 200 when all dependencies are available, 503 otherwise.
    Never exposes connection strings, credentials or internal topology.
    """
    checks = {}
    overall = True

    # Database check
    try:
        t0 = time.time()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = {"ok": True, "latency_ms": round((time.time() - t0) * 1000, 2)}
    except Exception as exc:
        checks["database"] = {"ok": False, "error": "database_unreachable"}
        overall = False

    # Redis / cache check
    try:
        t0 = time.time()
        cache.set("_health_check", "ok", 5)
        cache.get("_health_check")
        checks["cache"] = {"ok": True, "latency_ms": round((time.time() - t0) * 1000, 2)}
    except Exception:
        checks["cache"] = {"ok": False, "error": "cache_unreachable"}
        overall = False

    status = 200 if overall else 503
    return JsonResponse({"status": "ok" if overall else "degraded", "checks": checks}, status=status)
