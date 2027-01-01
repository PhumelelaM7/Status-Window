"""Safe rendering of Mitoshi replies.

Model text is escaped first. Only allowlisted Markdown links become
anchors. The template never injects model HTML through innerHTML.
"""

import re

from django import template
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from sensei.guardrails import normalize_allowed_links, normalize_link_url
from sensei.knowledge import load_allowed_links


register = template.Library()
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")


def _allowed_urls():
    urls = set()
    for item in normalize_allowed_links(load_allowed_links().get("links") or []):
        urls.add(normalize_link_url(item["url"]))
        urls.add(item["url"])
    # reverse() keeps the filter honest if a named route ever moves.
    for name in (
        "sensei_welcome",
        "signup",
        "login",
        "sensei_support",
        "sensei_waitlist",
        "sensei_hud",
        "today_schedule",
        "goal_list",
        "proof_archive",
        "profile",
        "thoth_hall",
        "sensei_onboarding",
    ):
        try:
            urls.add(normalize_link_url(reverse(name)))
        except Exception:
            continue
    return urls


@register.filter(name="chat_speaker")
def chat_speaker(role):
    """Show MITOSHI for model turns. Keep USER and SYSTEM as stored."""

    value = str(role or "").strip().lower()
    if value == "assistant":
        return "MITOSHI"
    return value.upper()


@register.filter(name="render_mitoshi_reply")
def render_mitoshi_reply(value):
    """Escape reply text and turn allowlisted Markdown links into anchors."""

    text = str(value or "")
    allowed = _allowed_urls()
    parts = []
    last = 0
    for match in _MD_LINK_RE.finditer(text):
        parts.append(escape(text[last:match.start()]))
        label = match.group(1)
        url = match.group(2)
        if url.startswith("/") and (
            normalize_link_url(url) in allowed or url in allowed
        ):
            parts.append(format_html('<a href="{}">{}</a>', url, label))
        else:
            parts.append(escape(label))
        last = match.end()
    parts.append(escape(text[last:]))
    return mark_safe("".join(str(part) for part in parts))
