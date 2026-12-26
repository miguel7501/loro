"""Colours, after the Neovim theme Shades of Purple. Each colour has one job on every screen."""

from rich.text import Text
from textual.theme import Theme

BACKGROUND = "#2D2B55"
DARK = "#1E1E3F"
TEXT = "#E1EFFF"
MUTED = "#A599E9"
YELLOW = "#FAD000"
ORANGE = "#FF9D00"
GREEN = "#A5FF90"
CYAN = "#9EFFFF"
PINK = "#FF628C"
LILAC = "#FB94FF"  # a card that is not saved yet; PINK means trouble or recording
SELECTED = "#4B478F"

SPANISH = f"bold {YELLOW}"
EXAMPLE = GREEN
RIGHT = f"bold {GREEN}"
WRONG = f"bold {PINK}"
HEADING = f"bold {ORANGE}"

THEME = Theme(
    name="loro",
    dark=True,
    primary=MUTED,
    secondary=ORANGE,
    accent=YELLOW,
    foreground=TEXT,
    background=BACKGROUND,
    surface=DARK,
    panel=DARK,
    success=GREEN,
    warning=ORANGE,
    error=PINK,
    variables={
        "border": YELLOW,
        "border-blurred": MUTED,
        "footer-background": DARK,
        "footer-foreground": MUTED,
        "footer-key-foreground": ORANGE,
        "footer-description-foreground": MUTED,
        "block-cursor-background": SELECTED,
        "block-cursor-foreground": YELLOW,
        "block-cursor-blurred-background": SELECTED,
        "block-cursor-blurred-foreground": YELLOW,
        "input-selection-background": f"{MUTED} 40%",
        "text-muted": MUTED,
    },
)

CSS = f"""
Header {{ background: {DARK}; color: {ORANGE}; }}
#card {{
    background: {DARK};
    border: round {MUTED};
    border-title-color: {ORANGE};
    border-title-style: bold;
    border-subtitle-color: {MUTED};
    padding: 1 3;
    height: auto;
    max-width: 100%;
    max-height: 100%;
    overflow-y: auto;
}}
#card > #status {{ color: {CYAN}; dock: bottom; background: {DARK}; }}
#card > #status.good {{ color: {GREEN}; }}
#card > #status.bad {{ color: {PINK}; }}
Tab {{ color: {MUTED}; }}
Tab.-active {{ color: {YELLOW}; text-style: bold; }}
Underline > .underline--bar {{ color: {YELLOW}; background: {SELECTED}; }}
Input, Input:focus {{ background: {BACKGROUND}; color: {TEXT}; }}
"""


def lines(*parts: tuple[str, str]) -> Text:
    """(text, style) pairs, one per line. Pairs without text are left out."""
    return Text("\n").join(Text(text, style=style) for text, style in parts if text)
