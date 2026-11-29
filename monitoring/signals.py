from django.contrib.auth.models import User
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from .models import Alert, Profile
from .queries import bump_alert_counts


@receiver(post_save, sender=User)
def ensure_profile(sender, instance, created, **kwargs):
    if created:
        Profile.objects.create(user=instance)


@receiver(post_save, sender=Alert)
@receiver(post_delete, sender=Alert)
@receiver(post_save, sender=Profile)
def refresh_alert_badges(sender, **kwargs):
    bump_alert_counts()


@receiver(m2m_changed, sender=Profile.sites.through)
def refresh_alert_badges_for_site_access(sender, action, **kwargs):
    if action in {"post_add", "post_remove", "post_clear"}:
        bump_alert_counts()
