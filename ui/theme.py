"""Design tokens and the Qt stylesheet built from them.

One source of truth for colour, spacing, radius and type. Widgets never hold
raw hex — they read from the active Palette so the dark theme stays in sync.

The brand colours are the logo's own: a pink that runs to coral. They are used
at full strength for the emblem, the glow and anything decorative. Neither is
dark enough to carry small white text (3.3:1 and 2.7:1), so filled controls in
the light theme use a deepened pair - same hues, AA contrast.

Contrast: every foreground/background pair used for text meets WCAG AA
(4.5:1). That used to be a claim in this comment and nothing else, and three
pairs quietly failed it. `tests/test_theme.py` now checks every one.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    name: str

    bg: str            # window background
    surface: str       # cards, assistant bubbles, composer
    surface_alt: str   # sidebar, subtle fills
    border: str
    border_strong: str

    primary: str       # brand pink — buttons, accents
    primary_hover: str
    primary_press: str
    primary_soft: str  # gradient partner / tints
    primary_tint: str  # a wash of the brand colour that text can sit on
    on_primary: str

    accent_a: str      # filled controls: gradient start
    accent_b: str      # filled controls: gradient end

    text: str
    text_muted: str
    text_faint: str

    user_bubble_a: str  # gradient start
    user_bubble_b: str  # gradient end
    on_user_bubble: str

    focus: str
    danger: str
    success: str

    shadow_alpha: int


LIGHT = Palette(
    name="light",
    bg="#FFF7F9",
    surface="#FFFFFF",
    surface_alt="#FDEFF4",
    border="#F4DCE5",
    border_strong="#EBC3D3",
    primary="#C2185B",        # the logo's pink, deepened: 5.9:1 on white
    primary_hover="#A8144F",
    primary_press="#8E1043",
    primary_soft="#F48FB1",
    primary_tint="#FBE3EC",
    on_primary="#FFFFFF",
    accent_a="#D81B60",       # 5.0:1 under white text
    accent_b="#CF3A4B",       # 4.8:1 under white text
    text="#2B1720",           # 14.8:1 on white
    text_muted="#6B5560",     # 5.9:1 on white
    text_faint="#7A6570",     # 4.8:1 on the sidebar fill; was 3.4:1
    user_bubble_a="#D81B60",  # was #E0518A, 3.7:1 under white text
    user_bubble_b="#B3164F",
    on_user_bubble="#FFFFFF",
    focus="#C2185B",
    danger="#C0362C",
    success="#2E7D52",
    shadow_alpha=28,
)

DARK = Palette(
    name="dark",
    bg="#171016",
    surface="#221822",
    surface_alt="#1D141C",
    border="#3A2B36",
    border_strong="#4C3A46",
    primary="#FF9CC2",        # 8.4:1 on #221822
    primary_hover="#FFB3D0",
    primary_press="#E880A8",
    primary_soft="#8E3A61",
    primary_tint="#3A2030",
    on_primary="#2B1720",
    accent_a="#F5508E",       # the logo colours themselves: on a dark
    accent_b="#FF7178",       # ground they carry dark text at 5.2:1 and 6.3:1
    text="#F6E9EF",
    text_muted="#BCA5B2",
    text_faint="#A08A97",     # 5.4:1 on a bubble; was 4.2:1
    user_bubble_a="#B3164F",
    user_bubble_b="#7F0F38",
    on_user_bubble="#FFFFFF",
    focus="#FF9CC2",
    danger="#FF8A80",
    success="#7BD1A4",
    shadow_alpha=90,
)

PALETTES = {"light": LIGHT, "dark": DARK}

# The logo's gradient, top to bottom. Identical in both themes: it is the
# brand, not a UI colour, so it does not adapt.
BRAND_A = "#F5508E"
BRAND_B = "#FF7178"
# What the logo sits on when it needs a ground of its own (the app icon).
BRAND_GROUND = "#FFFFFF"


def luminance(colour: str) -> float:
    """WCAG relative luminance of a #RRGGBB colour."""
    colour = colour.lstrip("#")
    channels = (int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4))
    r, g, b = (
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        for c in channels
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio between two colours, 1.0 to 21.0."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def gradient(a: str, b: str) -> str:
    """A diagonal two-stop gradient, in the form a Qt stylesheet takes."""
    return f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {a}, stop:1 {b})"

# 4px base scale
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "2xl": 32}
RADIUS = {"sm": 8, "md": 12, "lg": 18, "xl": 24, "pill": 999}

# Serif display for the wordmark, humanist sans for everything else.
# Falls back through installed families so it looks right without downloads.
FONT_DISPLAY = '"Playfair Display", Georgia, "Times New Roman", serif'
FONT_BODY = '"Inter", "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif'
FONT_MONO = '"Cascadia Code", "JetBrains Mono", Consolas, monospace'

TYPE = {
    "display": 26,
    "title": 15,
    "body": 14,
    "small": 12,
    "tiny": 11,
}

# Motion - short and purposeful, inside the 150-250ms band. Anything
# slower than this reads as the app lagging rather than as polish.
DURATION = {"fast": 120, "base": 180, "slow": 240}

# One side-panel width, used by the layout and by the slide animation.
SIDEBAR_WIDTH = 272


def translucent(colour: str, alpha: float) -> str:
    """A hex colour as rgba, so the lit background shows through it.

    The panels are kept close to opaque. The glow underneath is only a few
    percent alpha, so letting a little through tints the chrome without
    moving any text/background pair far enough to matter for contrast.
    """
    colour = colour.lstrip("#")
    r, g, b = (int(colour[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


# How much of the lit background each panel lets through.
PANEL_ALPHA = 0.82


def stylesheet(p: Palette) -> str:
    """Full application stylesheet for the given palette."""
    return f"""
/* ── base ─────────────────────────────────────────────────────────── */
QWidget {{
    background: transparent;
    color: {p.text};
    font-family: {FONT_BODY};
    font-size: {TYPE['body']}px;
}}
QMainWindow, QWidget#root {{ background: {p.bg}; }}

QToolTip {{
    background: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['sm']}px;
    padding: 6px 9px;
}}

/* ── header ───────────────────────────────────────────────────────── */
QWidget#header {{
    background: {translucent(p.surface, PANEL_ALPHA)};
    border-bottom: 1px solid {p.border};
}}
QLabel#tagline {{
    color: {p.text_faint};
    font-size: {TYPE['tiny']}px;
    letter-spacing: 0.4px;
}}
QLabel#version {{
    color: {p.text_faint};
    font-size: {TYPE['tiny']}px;
}}

/* ── status pill ──────────────────────────────────────────────────── */
QPushButton#statusPill {{
    background: {p.surface_alt};
    color: {p.text_muted};
    border: 1px solid {p.border};
    border-radius: {RADIUS['md']}px;
    padding: 5px 13px;
    font-size: {TYPE['tiny']}px;
    font-weight: 600;
}}
/* White on the soft pink this used to be was 2.2:1. The tint carries the
   brand colour as text instead, at 4.8:1. */
QPushButton#statusPill[state="thinking"] {{
    background: {p.primary_tint};
    color: {p.primary};
    border-color: {p.primary_soft};
}}
QPushButton#statusPill[state="offline"] {{
    background: {p.surface_alt};
    color: {p.danger};
    border-color: {p.danger};
}}
QPushButton#statusPill[state="offline"]:hover {{
    background: {p.surface};
}}

/* ── sidebar ──────────────────────────────────────────────────────── */
QWidget#sidebar {{
    background: {translucent(p.surface_alt, PANEL_ALPHA)};
    border-right: 1px solid {p.border};
}}
QLabel#sidebarHeading {{
    color: {p.text_muted};
    font-size: {TYPE['tiny']}px;
    font-weight: 700;
    letter-spacing: 1.1px;
}}
QLabel#emptyHint {{
    color: {p.text_faint};
    font-size: {TYPE['small']}px;
    font-style: italic;
}}

/* which brain answered — quiet, but always there */
QLabel#attribution {{
    color: {p.text_faint};
    font-size: {TYPE['tiny']}px;
    font-family: {FONT_MONO};
}}

/* per-message actions: present, but never competing with the message */
QPushButton#msgAction {{
    background: transparent;
    color: {p.text_faint};
    border: none;
    padding: 1px 6px;
    font-size: {TYPE['tiny']}px;
}}
QPushButton#msgAction:hover {{
    color: {p.primary};
    text-decoration: underline;
}}

QPushButton#newChat {{
    background: {gradient(p.accent_a, p.accent_b)};
    color: {p.on_primary};
    border: none;
    border-radius: {RADIUS['sm']}px;
    font-weight: 700;
    font-size: {TYPE['small']}px;
    text-align: center;
}}
QPushButton#newChat:hover {{ background: {gradient(p.accent_b, p.accent_a)}; }}
QPushButton#newChat:pressed {{ background: {p.accent_a}; }}

QPushButton#scrollDown {{
    background: {p.surface};
    color: {p.primary};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['pill']}px;
    font-size: {TYPE['small']}px;
    padding: 6px 14px;
}}
QPushButton#scrollDown:hover {{ border-color: {p.primary}; }}
QWidget#listCard {{
    background: {p.surface};
    border: 1px solid {p.border};
    border-radius: {RADIUS['md']}px;
}}

/* A delete that has been pressed once and is waiting to be confirmed. */
QPushButton#confirm {{
    background: {p.danger};
    color: {p.surface};
    border: none;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: {TYPE['tiny']}px;
    font-weight: 700;
}}

/* ── chat scroll area ─────────────────────────────────────────────── */
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}

QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 4px 2px 4px 0;
}}
QScrollBar::handle:vertical {{
    background: {p.border_strong};
    border-radius: 5px;
    min-height: 36px;
}}
QScrollBar::handle:vertical:hover {{ background: {p.primary_soft}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
/* The sidebar's own bar is narrower: it is there to be found, not noticed. */
QScrollArea#sidebarScroll QScrollBar:vertical {{ width: 7px; margin: 4px 1px 4px 0; }}

/* ── composer ─────────────────────────────────────────────────────── */
QWidget#composerBar {{
    background: {translucent(p.surface, PANEL_ALPHA)};
    border-top: 1px solid {p.border};
}}
QTextEdit#composer {{
    background: {p.surface};
    color: {p.text};
    border: 1.5px solid {p.border_strong};
    border-radius: {RADIUS['lg']}px;
    padding: 11px 14px;
    font-size: {TYPE['body']}px;
    selection-background-color: {p.primary_soft};
    selection-color: {p.text};
}}
QTextEdit#composer:focus {{
    border-color: {p.primary};
}}

/* ── buttons ──────────────────────────────────────────────────────── */
QPushButton#send {{
    background: {gradient(p.accent_a, p.accent_b)};
    color: {p.on_primary};
    border: none;
    border-radius: {RADIUS['lg']}px;
    padding: 0 20px;
    font-weight: 700;
    font-size: {TYPE['body']}px;
}}
QPushButton#send:hover {{ background: {gradient(p.accent_b, p.accent_a)}; }}
QPushButton#send:pressed {{ background: {p.accent_a}; }}
QPushButton#send:disabled {{
    background: {p.border_strong};
    color: {p.text_faint};
}}

QPushButton#ghost {{
    background: transparent;
    color: {p.text_muted};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['sm']}px;
    padding: 6px 12px;
    font-size: {TYPE['small']}px;
}}
QPushButton#ghost:hover {{
    background: {p.surface};
    color: {p.primary};
    border-color: {p.primary};
}}
QPushButton#ghost:pressed {{ background: {p.surface_alt}; }}

QPushButton#iconBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS['sm']}px;
    padding: 6px;
}}
QPushButton#iconBtn:hover {{
    background: {p.surface_alt};
    border-color: {p.border};
}}

/* Keyboard focus must always be visible — never remove this. */
QPushButton:focus, QComboBox:focus {{
    border: 2px solid {p.focus};
}}
/* A click also focuses, and a mouse user does not need a ring left behind
   on the pill they just pressed. Keyboard focus still shows on everything
   else. */
QPushButton#statusPill:focus {{ border: 1px solid {p.border_strong}; }}

/* ── combo (model picker) ─────────────────────────────────────────── */
QComboBox {{
    background: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['sm']}px;
    padding: 5px 10px;
    font-size: {TYPE['small']}px;
    min-width: 128px;
}}
QComboBox:hover {{ border-color: {p.primary}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['sm']}px;
    selection-background-color: {p.primary_soft};
    selection-color: {p.text};
    outline: none;
}}
/* ── sidebar search ───────────────────────────────────────────────── */
QLineEdit#searchBox {{
    background: {p.surface};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: {RADIUS['sm']}px;
    padding: 6px 9px;
    font-size: {TYPE['small']}px;
    selection-background-color: {p.primary_soft};
    selection-color: {p.text};
}}
QLineEdit#searchBox:focus {{ border-color: {p.primary}; }}

/* ── code blocks ──────────────────────────────────────────────────── */
QWidget#codeBlock {{
    background: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: {RADIUS['sm']}px;
}}
QLabel#codeLang {{
    color: {p.text_faint};
    font-family: {FONT_MONO};
    font-size: {TYPE['tiny']}px;
    letter-spacing: 0.6px;
}}
QLabel#codeBody {{
    color: {p.text};
    font-family: {FONT_MONO};
    font-size: {TYPE['small']}px;
    background: transparent;
}}
QPushButton#codeCopy {{
    background: transparent;
    color: {p.text_muted};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: {TYPE['tiny']}px;
}}
QPushButton#codeCopy:hover {{
    color: {p.primary};
    border-color: {p.primary};
}}

/* ── stop button, shown only while a reply is streaming ───────────── */
QPushButton#stop {{
    background: {p.surface};
    color: {p.danger};
    border: 1.5px solid {p.danger};
    border-radius: {RADIUS['lg']}px;
    padding: 0 16px;
    font-weight: 700;
    font-size: {TYPE['small']}px;
}}
QPushButton#stop:hover {{ background: {p.surface_alt}; }}

/* ── first run ────────────────────────────────────────────────────── */
QLabel#firstRunTitle {{
    font-family: {FONT_DISPLAY};
    font-size: 30px;
    font-weight: 600;
    color: {p.text};
}}
QLabel#firstRunBlurb {{
    color: {p.text_muted};
    font-size: {TYPE['body']}px;
}}
QLabel#timestamp {{
    color: {p.text_faint};
    font-size: {TYPE['tiny']}px;
}}
/* ── files Betto wrote ────────────────────────────────────────────── */
QLabel#fileName {{
    color: {p.text};
    font-family: {FONT_MONO};
    font-size: {TYPE['small']}px;
    font-weight: 700;
}}
QLabel#fileMeta {{
    color: {p.text_faint};
    font-size: {TYPE['tiny']}px;
}}
QPushButton#fileAction {{
    background: transparent;
    color: {p.primary};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 4px 11px;
    font-size: {TYPE['tiny']}px;
    font-weight: 700;
}}
QPushButton#fileAction:hover {{
    border-color: {p.primary};
    background: {p.surface_alt};
}}
"""
