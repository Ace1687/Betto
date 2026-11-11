"""A small Markdown subset, rendered to the HTML that Qt labels understand.

Models reply in Markdown whether or not you ask them to. Without this, a reply
arrives full of literal ** and ``` and reads worse than plain text would.

Deliberately limited to what actually shows up in chat: fenced code, inline
code, bold, italic, headings, bullet and numbered lists, and links. Anything
else is left as text rather than half-rendered.
"""

import re
from html import escape

from ui.theme import FONT_MONO, TYPE


# A fence's first line is a language tag only if it looks like one. The old
# test was "a single word with no spaces", which happily ate a line of real
# code: a block opening with ```main() lost main() altogether.
_LANG_TAG = re.compile(r"^[A-Za-z][A-Za-z0-9+#.-]{0,14}$")


def _strip_language_tag(lines: list[str]) -> list[str]:
    if lines and _LANG_TAG.match(lines[0].strip()):
        return lines[1:]
    return lines


def _inline(text: str, code_bg: str, link: str) -> str:
    """Inline spans. Input must already be HTML-escaped."""
    # `code` first so its contents aren't treated as emphasis
    text = re.sub(
        r"`([^`]+)`",
        lambda m: (
            f'<code style="font-family:{FONT_MONO}; background:{code_bg}; '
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


def to_html(raw: str, text_color: str, code_bg: str, border: str, link: str) -> str:
    """Render `raw` Markdown to HTML for a QLabel."""
    out: list[str] = []
    in_list: str | None = None

    def close_list():
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    # Split on fenced blocks; odd indices are code.
    for i, chunk in enumerate(raw.split("```")):
        if i % 2 == 1:
            close_list()
            lines = _strip_language_tag(chunk.split("\n"))
            body = escape("\n".join(lines).strip("\n"))
            out.append(
                f'<div style="background:{code_bg}; border:1px solid {border}; '
                f'border-radius:8px; margin:7px 0;">'
                f'<pre style="font-family:{FONT_MONO}; font-size:{TYPE["small"]}px; '
                f'margin:9px 11px; white-space:pre;">{body}</pre></div>'
            )
            continue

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
    return f'<div style="color:{text_color};">' + "".join(out) + "</div>"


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
