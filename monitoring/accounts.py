import secrets

from django.conf import settings
from django.contrib.auth.models import User

from .forms import SitewatchPasswordResetForm


def invite_user(*, username, email, first_name, role, sites):
    user = User.objects.create_user(username, email, password=secrets.token_urlsafe(24))
    if first_name:
        user.first_name = first_name
        user.save(update_fields=["first_name"])
    user.profile.role = role
    user.profile.save(update_fields=["role"])
    user.profile.sites.set(sites)
    return user


def send_password_link(request, user):
    if not user.email:
        return False
    form = SitewatchPasswordResetForm({"email": user.email})
    if not form.is_valid():
        return False
    form.save(
        request=request,
        use_https=request.is_secure(),
        from_email=settings.DEFAULT_FROM_EMAIL,
        email_template_name="monitoring/password_reset_email.txt",
        subject_template_name="monitoring/password_reset_subject.txt",
    )
    return True
