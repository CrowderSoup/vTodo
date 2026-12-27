"""Fixed-window rate limits in the cache, for endpoints anyone can call."""

from django.conf import settings
from django.core.cache import cache


def client_ip(request) -> str:
    """Caller IP, matching DRF's NUM_PROXIES handling for kamal-proxy."""
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    num_proxies = getattr(settings, "REST_FRAMEWORK", {}).get("NUM_PROXIES")
    if xff and num_proxies:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            return hops[-min(num_proxies, len(hops))]
    return request.META.get("REMOTE_ADDR", "unknown")


def within_rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    """Increment a fixed-window cache counter and return True if within limit."""
    if cache.add(key, 1, window_seconds):
        return True
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window_seconds)
        return True
    return count <= limit
