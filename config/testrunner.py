"""Test runner that blocks real network calls.

Individual tests may still patch ``sensei.client.urllib.request.urlopen``
or ``sensei.client.call_groq``. Any unmocked Groq HTTP attempt fails
instead of leaving the machine.
"""

from unittest.mock import patch

from django.test.runner import DiscoverRunner


def _blocked_urlopen(*args, **kwargs):
    """Refuse outbound HTTP while the test suite is running."""

    raise RuntimeError("Network access is disabled during tests.")


class NoNetworkDiscoverRunner(DiscoverRunner):
    """Start a process-wide urlopen guard before any test runs."""

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._urlopen_patcher = patch(
            "urllib.request.urlopen",
            side_effect=_blocked_urlopen,
        )
        self._urlopen_patcher.start()

    def teardown_test_environment(self, **kwargs):
        patcher = getattr(self, "_urlopen_patcher", None)
        if patcher is not None:
            patcher.stop()
        super().teardown_test_environment(**kwargs)
