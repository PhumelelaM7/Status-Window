"""Proof-image checks for goal completion reports.

Validation reads file content (magic bytes), not the filename or
the browser-supplied Content-Type. Only JPEG, PNG, and WebP under
3 MB are accepted.
"""

JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PROOF_BYTES = 3 * 1024 * 1024

CONTENT_TYPES = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
EXTENSIONS = {
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
}


class ProofImageError(ValueError):
    """Raised when an uploaded proof file is not a safe image."""


def sniff_image_kind(header):
    """Return jpeg, png, or webp from the first bytes, or None."""

    data = header or b""
    if data.startswith(JPEG_MAGIC):
        return "jpeg"
    if data.startswith(PNG_MAGIC):
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def validate_proof_image(uploaded):
    """Accept a JPEG/PNG/WebP upload, or raise ProofImageError.

    Reads the size and the file header. The original name is ignored
    so renaming a text file to .jpg cannot sneak through.
    """

    if uploaded is None:
        return None

    size = getattr(uploaded, "size", None)
    if size is None:
        uploaded.seek(0, 2)
        size = uploaded.tell()
        uploaded.seek(0)
    if size > MAX_PROOF_BYTES:
        raise ProofImageError("Proof image must be 3 MB or smaller.")
    if size <= 0:
        raise ProofImageError("Proof image is empty.")

    header = uploaded.read(16)
    uploaded.seek(0)
    kind = sniff_image_kind(header)
    if kind is None:
        raise ProofImageError(
            "Proof image must be a JPEG, PNG, or WebP file."
        )
    uploaded.content_type = CONTENT_TYPES[kind]
    uploaded.proof_kind = kind
    uploaded.proof_extension = EXTENSIONS[kind]
    return kind


def proof_url_domain(url):
    """Return the hostname of a proof URL, or empty string."""

    from urllib.parse import urlparse

    text = (url or "").strip()
    if not text:
        return ""
    host = urlparse(text).hostname or ""
    return host.lower()
