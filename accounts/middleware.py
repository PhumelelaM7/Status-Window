"""Rate-limit POSTs and keep HTML form pages out of caches."""

from django.shortcuts import render

from sensei.anonymous import client_ip

from .ratelimit import (
    RATE_LIMIT_MESSAGE,
    login_ip_limit,
    login_username_limit,
    login_window_seconds,
    record_hit,
    reset_ip_limit,
    signup_ip_limit,
    support_ip_limit,
    too_many,
    waitlist_ip_limit,
)


LOGIN_PATHS = {"/accounts/login/", "/admin/login/"}
SIGNUP_PATHS = {"/accounts/signup/"}
RESET_PATHS = {"/accounts/password_reset/"}
SUPPORT_PATHS = {"/sensei/support/submit/"}
WAITLIST_PATHS = {"/sensei/waitlist/submit/"}

HTML_NO_STORE = "no-cache, no-store, must-revalidate, private"


def _limited_response(request):
    """Friendly in-theme 429 page."""

    return render(
        request,
        "rate_limited.html",
        {"rate_limit_message": RATE_LIMIT_MESSAGE},
        status=429,
    )


class RateLimitMiddleware:
    """Count POSTs and refuse the ones that cross a window limit."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            blocked = self._check(request)
            if blocked is not None:
                return blocked
        return self.get_response(request)

    def _check(self, request):
        """Return a 429 response when this POST is over the limit."""

        path = request.path or ""
        ip = client_ip(request)

        if path in LOGIN_PATHS:
            username = (request.POST.get("username") or "").strip().lower()
            window = login_window_seconds()
            if too_many("login-ip", ip, login_ip_limit(), window):
                return _limited_response(request)
            if username and too_many(
                "login-user", username, login_username_limit(), window
            ):
                return _limited_response(request)
            record_hit("login-ip", ip)
            if username:
                record_hit("login-user", username)
            return None

        if path in SIGNUP_PATHS:
            if too_many("signup-ip", ip, signup_ip_limit(), 60 * 60):
                return _limited_response(request)
            record_hit("signup-ip", ip)
            return None

        if path in RESET_PATHS:
            if too_many("reset-ip", ip, reset_ip_limit(), 60 * 60):
                return _limited_response(request)
            record_hit("reset-ip", ip)
            return None

        if path in SUPPORT_PATHS:
            if too_many("support-ip", ip, support_ip_limit(), 24 * 60 * 60):
                return _limited_response(request)
            record_hit("support-ip", ip)
            return None

        if path in WAITLIST_PATHS:
            if too_many("waitlist-ip", ip, waitlist_ip_limit(), 24 * 60 * 60):
                return _limited_response(request)
            record_hit("waitlist-ip", ip)
            return None

        return None


class HtmlNoStoreMiddleware:
    """Stop browsers from storing HTML pages that contain CSRF forms.

    Django's LoginView already sends never-cache headers. The custom
    signup view did not, so a cached signup page could keep a stale
    CSRF token after the cookie rotated.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        content_type = response.get("Content-Type", "")
        if content_type.startswith("text/html"):
            response["Cache-Control"] = HTML_NO_STORE
            response["Pragma"] = "no-cache"
            response["Expires"] = "0"
        return response
