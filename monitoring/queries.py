from .models import Alert
from .roles import assigned_site_ids, get_role


def run_together(funcs):
    """Run query callables in order on the request's open connection.

    A fresh Neon connection costs more than another query on the connection
    this request already has, so these stay in one thread.
    """
    return [fn() for fn in funcs]


def open_alert_count(user):
    get_role(user)
    return (
        Alert.objects.unresolved()
        .filter(equipment__site_id__in=assigned_site_ids(user))
        .count()
    )
