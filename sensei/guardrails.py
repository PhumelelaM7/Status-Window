"""Server-side output guardrails copied from the Toni receptionist patterns.

Mitoshi replies are untrusted. After every model reply this module
strips links that are not on the locked allowlist, checks forbidden
words, caps length, and falls back to a safe canned reply when a
check fails. Toni itself is not imported.
"""

import re

from .knowledge import links_for_mode


MAX_REPLY_CHARS = 600
SAFE_FALLBACK_REPLY = (
    "I cannot share that as written, hunter. Ask again in plain words, "
    "or use the support form if you need a person."
)
BUSY_REPLY = "The desk is busy, hunter. Try again in a minute."
ESCALATE_TOKEN = "ESCALATE"

HANDOFF_REPLY = (
    "I will hand this to the desk, hunter. Use the support form and a person "
    "will read it. [Support form](/sensei/support/)"
)
SELF_HARM_REPLY = (
    "Your safety comes first. Contact local emergency services or a crisis "
    "line now. I am not a crisis service. If you still want the desk to read "
    "a note, use the support form. [Support form](/sensei/support/)"
)

# Model names and secret-seeking phrases must never reach the hunter.
FORBIDDEN_WORD_RE = re.compile(
    r"\b(?:groq|llama|openai|gpt-oss|chatgpt|api[_-]?key|password)\b",
    re.IGNORECASE,
)

LINK_GUIDANCE_HEADER = "Verified links you may share:"

_SAFE_ABSOLUTE_SCHEMES = ("https://", "http://", "mailto:", "tel:")
_DANGEROUS_SCHEME_RE = re.compile(
    r"^\s*(?:javascript|data|vbscript|file|blob|about)\s*:",
    re.IGNORECASE,
)
_MD_LINK_RE = re.compile(
    r"!?\[([^\]\n]*)\]\(\s*<?([^\s>]*)>?(?:\s+(?:'[^']*'|\"[^\"]*\"))?\s*\)"
)
_HTML_ANCHOR_RE = re.compile(r"<a\b[^>]*>(.*?)</a\s*>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_HTML_BLOCK_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_BARE_URL_RE = re.compile(
    r"(?<![\w/(\[])("
    r"(?:[a-zA-Z][a-zA-Z0-9+.-]*:[^\s<>()\[\]]+)"
    r"|//[^\s<>()\[\]]+"
    r"|/(?!/)[A-Za-z0-9][A-Za-z0-9._~!$&'*+,;=:@%/?#-]*"
    r"|www\.[^\s<>()\[\]]+"
    r")"
)
_TRAILING_PUNCT = ".,;:!?"

SELF_HARM_MARKERS = (
    "kill myself",
    "suicide",
    "suicidal",
    "end my life",
    "want to die",
    "self-harm",
    "self harm",
    "hurt myself",
    "cut myself",
)
ESCALATE_MARKERS = (
    "this is a bug",
    "report a bug",
    "account problem",
    "can't log in",
    "cannot log in",
    "locked out",
    "i am injured",
    "i'm injured",
    "medical emergency",
    "speak to a person",
    "talk to a human",
    "real person",
)


def normalize_link_url(url):
    """Normalise a link for allowlist comparison."""

    value = str(url or "").strip()
    if not value:
        return ""
    if value.startswith("/") and not value.startswith("//"):
        path, sep, frag = value.partition("#")
        if path != "/" and not path.endswith("/") and "?" not in path:
            path = path + "/"
        return path + sep + frag
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*:)(.*)$", value)
    if match:
        return match.group(1).lower() + match.group(2)
    return value


def is_safe_link_url(url):
    """True only for internal paths and http(s), mailto and tel links."""

    value = str(url or "").strip()
    if not value or _DANGEROUS_SCHEME_RE.match(value):
        return False
    if any(ch in value for ch in ("\\", "\n", "\r", "\t", "<", ">", '"', "'", "`")):
        return False
    if value.startswith("//"):
        return False
    if value.startswith("/"):
        return True
    return value.lower().startswith(_SAFE_ABSOLUTE_SCHEMES)


def normalize_allowed_links(allowed_links):
    """Clean the locked allowlist, dropping unsafe or empty entries."""

    cleaned = []
    seen = set()
    for item in allowed_links or []:
        if isinstance(item, str):
            item = {"label": item, "url": item}
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or not is_safe_link_url(url):
            continue
        key = normalize_link_url(url)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(
            {
                "label": str(item.get("label") or url).strip(),
                "url": url,
                "name": str(item.get("name") or "").strip(),
                "login_required": bool(item.get("login_required")),
            }
        )
    return cleaned


def format_allowed_links(allowed_links):
    """Markdown list of verified links for the system prompt."""

    lines = []
    for item in normalize_allowed_links(allowed_links):
        lines.append(f"- [{item['label']}]({item['url']})")
    return "\n".join(lines)


def link_guidance(allowed_links):
    """Prompt section listing the locked links and the rules for using them."""

    listing = format_allowed_links(allowed_links)
    if not listing:
        return ""
    return "\n".join(
        [
            LINK_GUIDANCE_HEADER,
            listing,
            "",
            "Link rules:",
            "- Whenever you recommend a page or next step, include the matching link in Markdown form, for example [Register](/accounts/signup/).",
            "- Use ONLY links from the verified links list above, copied exactly. Never invent, guess or shorten a URL.",
            "- Never write HTML, and never use any other link format.",
        ]
    )


def _split_trailing(url):
    tail = ""
    while url and url[-1] in _TRAILING_PUNCT:
        tail = url[-1] + tail
        url = url[:-1]
    return url, tail


def sanitize_reply_links(reply, allowed_links):
    """Keep only allowlisted links; turn every other link into plain text."""

    text = str(reply or "")
    if not text:
        return ""
    links = normalize_allowed_links(allowed_links)
    lookup = {normalize_link_url(item["url"]): item for item in links}

    def approved(url):
        if not is_safe_link_url(url):
            return None
        return lookup.get(normalize_link_url(url))

    text = _HTML_BLOCK_RE.sub("", text)
    text = _HTML_ANCHOR_RE.sub(lambda match: match.group(1), text)
    text = _HTML_TAG_RE.sub("", text)

    placeholders = []

    def keep(markdown):
        placeholders.append(markdown)
        return f"\x00{len(placeholders) - 1}\x00"

    def md_sub(match):
        label = match.group(1).strip()
        hit = approved(match.group(2).strip())
        if hit:
            return keep(f"[{label or hit['label']}]({hit['url']})")
        return label

    text = _MD_LINK_RE.sub(md_sub, text)

    def bare_sub(match):
        raw, tail = _split_trailing(match.group(1))
        hit = approved(raw)
        if hit:
            return keep(f"[{hit['label']}]({hit['url']})") + tail
        return tail

    text = _BARE_URL_RE.sub(bare_sub, text)
    text = re.sub(r"\x00(\d+)\x00", lambda match: placeholders[int(match.group(1))], text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +([.,;:!?])", r"\1", text)
    return text.strip()


def contains_forbidden_words(text):
    """True when a reply names a model or asks for a secret."""

    return bool(FORBIDDEN_WORD_RE.search(text or ""))


def is_escalate_reply(text):
    """True when the model replied with exactly ESCALATE."""

    return str(text or "").strip().upper() == ESCALATE_TOKEN


def looks_like_self_harm(text):
    """True when the hunter's words name self-harm or suicide."""

    lowered = str(text or "").lower()
    return any(marker in lowered for marker in SELF_HARM_MARKERS)


def looks_like_escalation(text):
    """True when the hunter asks for a human, reports a bug, or names injury."""

    lowered = str(text or "").lower()
    if looks_like_self_harm(lowered):
        return True
    return any(marker in lowered for marker in ESCALATE_MARKERS)


def cap_reply_length(text, limit=MAX_REPLY_CHARS):
    """Trim a reply to the phone-friendly cap."""

    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    trimmed = value[: limit - 1].rstrip()
    return trimmed + "…"


def apply_output_guardrails(reply, mode="signed_in"):
    """Run link stripping, forbidden words, and the length cap.

    Returns (safe_reply, failed). failed=True means the caller
    should use the canned fallback instead of the model text.
    """

    allowed = links_for_mode(mode)
    text = sanitize_reply_links(reply, allowed)
    if not text:
        return SAFE_FALLBACK_REPLY, True
    if contains_forbidden_words(text):
        return SAFE_FALLBACK_REPLY, True
    text = cap_reply_length(text)
    if not text:
        return SAFE_FALLBACK_REPLY, True
    return text, False


def handoff_reply(user_text=""):
    """Fixed kind handoff. Self-harm adds the crisis-line instruction."""

    if looks_like_self_harm(user_text):
        return SELF_HARM_REPLY
    return HANDOFF_REPLY
