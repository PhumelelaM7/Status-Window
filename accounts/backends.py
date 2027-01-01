"""Authenticate with a username or a case-insensitive email."""

from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.models import User

from .emails import email_key, users_with_email


class UsernameOrEmailBackend(ModelBackend):
    """Accept the hunter name or the account email in the login form."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        """Return the matching active user, or None.

        Username is tried first so a hunter whose name looks like an
        email still logs in with that name. Email lookup is
        case-insensitive. If two accounts share an email, refuse
        rather than guessing.
        """

        ident = (username or kwargs.get(User.USERNAME_FIELD) or "").strip()
        if not ident or password is None:
            return None

        user = self._user_by_username(ident)
        if user is None:
            user = self._user_by_email(ident)
        if user is None:
            # Run the hasher once so a missing user costs similar time.
            User().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None

    def _user_by_username(self, ident):
        """Exact username match, then a case-insensitive fallback."""

        try:
            return User.objects.get(username=ident)
        except User.DoesNotExist:
            pass
        matches = list(User.objects.filter(username__iexact=ident)[:2])
        if len(matches) == 1:
            return matches[0]
        return None

    def _user_by_email(self, ident):
        """Email match. Ambiguous duplicates do not authenticate."""

        if "@" not in ident and not email_key(ident):
            return None
        matches = list(users_with_email(ident)[:2])
        if len(matches) == 1:
            return matches[0]
        return None
