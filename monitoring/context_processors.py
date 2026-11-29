from .models import Alert
from .roles import get_role


def monitoring(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"role": "", "open_alert_count": 0}
    return {
        "role": get_role(user),
        "open_alert_count": Alert.objects.filter(acknowledged_at__isnull=True).count(),
    }
