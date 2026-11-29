from django.core.cache import cache

from .models import Alert
from .roles import assigned_site_ids, get_role

ALERT_GENERATION = "sitewatch-alert-gen"


def run_together(funcs):
    """Run query callables in order on the request's open connection.

    A fresh Neon connection costs more than another query on the connection
    this request already has, so these stay in one thread.
    """
    return [fn() for fn in funcs]


def bump_alert_counts():
    """Drop cached badge counts after an alert or a person's site access changes."""
    try:
        cache.incr(ALERT_GENERATION)
    except ValueError:
        cache.set(ALERT_GENERATION, 1)


def open_alert_count(user):
    get_role(user)
    key = f"sitewatch-open-alerts:{user.pk}:{cache.get(ALERT_GENERATION, 0)}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    count = (
        Alert.objects.unresolved()
        .filter(equipment__site_id__in=assigned_site_ids(user))
        .count()
    )
    cache.set(key, count, 120)
    return count
