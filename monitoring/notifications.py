import json
import logging

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db.models import Q

from .models import Profile, PushSubscription

logger = logging.getLogger(__name__)


def notify_critical_alert(alert):
    site = alert.equipment.site
    recipients = list(
        User.objects.filter(
            Q(profile__role=Profile.ROLE_ADMIN)
            | Q(profile__role=Profile.ROLE_SUPERVISOR, profile__sites=site)
        )
        .exclude(email="")
        .order_by("email")
        .values_list("email", flat=True)
        .distinct()
    )
    if recipients:
        send_mail(
            subject=f"Critical alert · {alert.equipment.code}",
            message=(
                f"{alert.message}\n\n"
                "A critical check failed. Open Sitewatch to acknowledge it and assign a fix."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipients,
            fail_silently=True,
        )
        logger.info("event=critical_email equipment=%s recipients=%s", alert.equipment.code, len(recipients))
    _send_web_push(alert)


def _send_web_push(alert):
    private_key = getattr(settings, "VAPID_PRIVATE_KEY", "")
    if not private_key or not getattr(settings, "VAPID_PUBLIC_KEY", ""):
        return
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        logger.warning("event=push_skipped reason=pywebpush_missing")
        return
    payload = json.dumps(
        {
            "title": f"Critical · {alert.equipment.code}",
            "body": alert.message,
            "url": f"/alerts/{alert.pk}/",
        }
    )
    subscriptions = PushSubscription.objects.filter(
        Q(user__profile__role=Profile.ROLE_ADMIN)
        | Q(user__profile__role=Profile.ROLE_SUPERVISOR, user__profile__sites=alert.equipment.site)
    )
    for subscription in subscriptions:
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=private_key,
                vapid_claims={"sub": settings.VAPID_CONTACT},
            )
        except WebPushException:
            logger.warning("event=push_failed subscription=%s", subscription.pk)
            subscription.delete()
        except Exception:
            logger.exception("event=push_failed subscription=%s", subscription.pk)