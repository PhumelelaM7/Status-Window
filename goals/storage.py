"""Private filesystem storage for goal proof images.

Proof files live under PRIVATE_MEDIA_ROOT, which is never mapped as
a public static directory. Templates must use the login-required
proof view instead of FileField.url.
"""

import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateProofStorage(FileSystemStorage):
    """Store proofs on disk with no public URL.

    Location is read from settings on every access so tests can
    override PRIVATE_MEDIA_ROOT.
    """

    def __init__(self, location=None, base_url=None, **kwargs):
        super().__init__(location=location, base_url=None, **kwargs)

    @property
    def base_location(self):
        """Directory that holds private proof files."""

        return str(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        """Absolute private media directory."""

        return os.path.abspath(self.base_location)

    def url(self, name):
        """Proof files are not publicly served."""

        raise ValueError("Goal proof files are private and have no public URL.")


def private_proof_storage():
    """Callable used by FileField so migrations stay stable."""

    return PrivateProofStorage()
