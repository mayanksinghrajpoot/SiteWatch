from .queries import open_alert_count
from .roles import get_role


def monitoring(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"role": "", "open_alert_count": 0}
    count = getattr(user, "_open_alert_count", None)
    if count is None:
        count = open_alert_count(user)
    return {"role": get_role(user), "open_alert_count": count}
