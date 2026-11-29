from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import User


class SitewatchBackend(ModelBackend):
    """Load the user and role in one query.

    Every page used to fetch the profile on its own, which was another
    round trip to Neon after the user row.
    """

    def get_user(self, user_id):
        try:
            user = User.objects.select_related("profile").get(pk=user_id)
        except User.DoesNotExist:
            return None
        return user if self.user_can_authenticate(user) else None
