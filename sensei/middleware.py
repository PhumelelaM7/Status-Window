"""Send hunters with an unseen Thoth audience to the audience page."""

from django.shortcuts import redirect
from django.urls import reverse

from .thoth import pending_audience


SKIP_PREFIXES = (
    "/static/",
    "/media/",
    "/admin/",
    "/sensei/thoth/",
    "/sensei/welcome/",
    "/accounts/login/",
    "/accounts/logout/",
    "/accounts/signup/",
    "/sw.js",
    "/manifest.webmanifest",
    "/offline/",
)


class PendingThothAudienceMiddleware:
    """On the next page load, open a pending audience before other screens."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "GET":
            user = getattr(request, "user", None)
            path = request.path or ""
            if (
                user is not None
                and user.is_authenticated
                and not any(path.startswith(prefix) for prefix in SKIP_PREFIXES)
            ):
                audience = pending_audience(user)
                if audience is not None:
                    target = reverse("thoth_audience", args=[audience.id])
                    if path != target:
                        return redirect(target)
        return self.get_response(request)
