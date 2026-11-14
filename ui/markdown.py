"""A small Markdown subset, rendered to the HTML that Qt labels understand.

Models reply in Markdown whether or not you ask them to. Without this, a reply
arrives full of literal ** and ``` and reads worse than plain text would.

Deliberately limited to what actually shows up in chat: fenced code, inline
code, bold, italic, headings, bullet and numbered lists, and links. Anything
else is left as text rather than half-rendered.

Fenced code is handed back separately by `segments()`, so the bubble can make
each block a real widget with its own copy button instead of baking it into
one unselectable label.
"""

import re
from html import escape

from ui.theme import FONT_MONO, TYPE

# The font list carries double quotes around family names, and it is going
# inside a double-quoted style attribute. Used as it was, the first quote
# ended the attribute: inline code lost its font, its background and its
# padding, and rendered as ordinary text.
_MONO_ATTR = FONT_MONO.replace('"', "'")

# A fence's first line is a language tag only if it looks like one. The old
# test was "a single word with no spaces", which happily ate a line of real
# code: a block opening with ```main() lost main() altogether.
_LANG_TAG = re.compile(r"^[A-Za-z][A-Za-z0-9+#.-]{0,14}$")


def _strip_language_tag(lines: list[str]) -> list[str]:
    if lines and _LANG_TAG.match(lines[0].strip()):
        return lines[1:]
    return lines


def _language_of(lines: list[str]) -> str:
    if lines and _LANG_TAG.match(lines[0].strip()):
        return lines[0].strip()
    return ""


def _inline(text: str, code_bg: str, link: str) -> str:
    """Inline spans. Input must already be HTML-escaped."""
    # `code` first so its contents aren't treated as emphasis
    text = re.sub(
        r"`([^`]+)`",
        lambda m: (
            f'<code style="font-family:{_MONO_ATTR}; background:{code_bg}; '
            f'padding:1px 4px; border-radius:3px;">{m.group(1)}</code>'
        ),
        text,
    )
    text = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<i>\1</i>", text)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        rf'<a href="\2" style="color:{link};">\1</a>',
        text,
    )
    return text


def _render_prose(chunk: str, code_bg: str, link: str) -> list[str]:
    """Headings, lists and paragraphs for one unfenced chunk."""
    out: list[str] = []
    in_list: str | None = None

    def close_list():
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    for line in chunk.split("\n"):
        stripped = line.strip()

        if not stripped:
            close_list()
            out.append('<div style="height:7px;"></div>')
            continue

        safe = _inline(escape(line), code_bg, link)

        heading = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if heading:
            close_list()
            level = len(heading.group(1))
            size = {1: TYPE["title"] + 4, 2: TYPE["title"] + 2, 3: TYPE["title"]}.get(
                level, TYPE["body"]
            )
            inner = _inline(escape(heading.group(2)), code_bg, link)
            out.append(
                f'<div style="font-size:{size}px; font-weight:700; '
                f'margin:8px 0 3px 0;">{inner}</div>'
            )
            continue

        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        if bullet:
            if in_list != "ul":
                close_list()
                out.append('<ul style="margin:3px 0 3px 18px;">')
                in_list = "ul"
            out.append(f"<li>{_inline(escape(bullet.group(1)), code_bg, link)}</li>")
            continue

        numbered = re.match(r"^(\d+)[.)]\s+(.*)$", stripped)
        if numbered:
            if in_list != "ol":
                close_list()
                out.append('<ol style="margin:3px 0 3px 18px;">')
                in_list = "ol"
            out.append(f"<li>{_inline(escape(numbered.group(2)), code_bg, link)}</li>")
            continue

        close_list()
        out.append(f"<div>{safe}</div>")

    close_list()
    return out


def prose_to_html(raw: str, text_color: str, code_bg: str, link: str) -> str:
    """Render one unfenced chunk for a bubble's text segment."""
    body = "".join(_render_prose(raw.strip("\n"), code_bg, link))
    return f'<div style="color:{text_color};">{body}</div>'


def to_html(raw: str, text_color: str, code_bg: str, border: str, link: str) -> str:
    """Render the whole of `raw`, fenced code included, into one label.

    Still used where a single label is wanted (and by the tests). The chat
    bubble uses `segments()` instead so code blocks become widgets.
    """
    out: list[str] = []
    for i, chunk in enumerate(raw.split("```")):
        if i % 2 == 1:
            lines = _strip_language_tag(chunk.split("\n"))
            body = escape("\n".join(lines).strip("\n"))
            out.append(
                f'<div style="background:{code_bg}; border:1px solid {border}; '
                f'border-radius:8px; margin:7px 0;">'
                f'<pre style="font-family:{_MONO_ATTR}; font-size:{TYPE["small"]}px; '
                f'margin:9px 11px; white-space:pre;">{body}</pre></div>'
            )
            continue
        out.extend(_render_prose(chunk, code_bg, link))
    return f'<div style="color:{text_color};">' + "".join(out) + "</div>"


def segments(raw: str) -> list[tuple[str, str, str]]:
    """Split a reply into ("text"|"code", language, content) pieces.

    An odd number of fences means the model is still mid-block — the last
    piece comes back as code anyway, so a block being typed out looks like a
    block rather than suddenly becoming one when it closes.
    """
    out: list[tuple[str, str, str]] = []
    for i, chunk in enumerate(raw.split("```")):
        if i % 2 == 1:
            lines = chunk.split("\n")
            language = _language_of(lines)
            body = "\n".join(_strip_language_tag(lines)).strip("\n")
            out.append(("code", language, body))
        elif chunk.strip():
            out.append(("text", "", chunk.strip("\n")))
    return out


def measure_lines(raw: str) -> list[tuple[str, bool]]:
    """Every line paired with whether it is code, for width measurement."""
    lines: list[tuple[str, bool]] = []
    for i, chunk in enumerate(raw.split("```")):
        is_code = i % 2 == 1
        parts = chunk.split("\n")
        if is_code:
            parts = _strip_language_tag(parts)
        for line in parts:
            if is_code:
                lines.append((line, True))
            else:
                # Strip markers so "**bold**" doesn't measure wider than it renders
                plain = re.sub(r"[*_`#]+", "", line)
                plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
                lines.append((plain, False))
    return lines
