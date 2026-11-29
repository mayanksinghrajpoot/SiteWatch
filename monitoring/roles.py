from functools import wraps

from django.http import HttpResponseForbidden
from django.contrib.auth.decorators import login_required

from .models import Profile, Site


def get_role(user):
    if not getattr(user, "is_authenticated", False):
        return ""
    try:
        return user.profile.role
    except Profile.DoesNotExist:
        profile = Profile.objects.create(user=user)
        return profile.role


def assigned_site_ids(user):
    if get_role(user) == Profile.ROLE_ADMIN:
        return Site.objects.values("pk")
    return user.profile.sites.values("pk")


def require_roles(*roles):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if get_role(request.user) not in roles:
                return HttpResponseForbidden(
                    "Your role cannot open this page. Ask an admin if you need access."
                )
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
