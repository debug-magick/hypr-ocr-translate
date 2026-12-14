"""Themes are GTK CSS files.

Built-in ones live next to this file in themes/. Files in
~/.config/hypr-ocr-translate/themes/ are added to the list, and one with the
same file name as a built-in theme replaces it. A comment like
/* name: WoW Gold */ on the first lines gives the name shown in the menu.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from .config import CONFIG_DIR

BUILTIN_DIR = Path(__file__).with_name("themes")
USER_DIR = CONFIG_DIR / "themes"
DEFAULT_THEME = "wow-gold"

_NAME = re.compile(r"/\*\s*name:\s*(.+?)\s*\*/")

USER_README = f"""\
Hypr OCR Translate: your own themes

Every .css file in this folder appears in the window's Theme menu.
The easiest start is a copy of a built-in theme:

    cp {BUILTIN_DIR}/wow-gold.css my-theme.css

then change the first line to   /* name: My Theme */   and edit the colours.
A file named like a built-in theme (e.g. wow-gold.css) replaces it.
Pick the theme again in the menu to reload it after editing.

Parts of the window you can style (GTK CSS):
  window.hypr-ocr-translate         the window background
  .st-body                          the area inside it (padding, frame, font-family)
  .st-header                        the top row (language switch, Theme, buttons)
  .st-body button                   buttons; .st-accent is the language switch
  .st-body button.st-icon           the icon buttons (Select, Copy); icons use the text colour
  .st-caption                       the GERMAN / ENGLISH labels
  .st-source, .st-target            the boxes around the two texts
  paned.st-split > separator        the divider between them (dragged to resize)
  .st-source textview               text colour of the top box (same for .st-target);
                                    set color on textview, not on textview text
  .st-status, .st-status.st-error   the line at the bottom
  .st-body popover > contents       the Theme menu; its items are button.st-menu-item,
                                    the chosen one also has .st-current
Text size comes from font_size in ../config.toml, not from themes.
"""


@dataclass(frozen=True)
class Theme:
    id: str  # file name without .css
    name: str  # shown in the menu
    path: Path


def _read_theme(path: Path) -> Theme:
    try:
        head = path.read_text(errors="replace")[:400]
    except OSError:
        head = ""
    match = _NAME.search(head)
    name = match.group(1) if match else path.stem.replace("-", " ").replace("_", " ").title()
    return Theme(path.stem, name, path)


def available() -> list[Theme]:
    """All themes, built-in first, then the user's, each group by name."""
    found: dict[str, Theme] = {}
    for folder in (BUILTIN_DIR, USER_DIR):
        if folder.is_dir():
            for path in sorted(folder.glob("*.css")):
                found[path.stem] = _read_theme(path)
    builtin = sorted((t for t in found.values() if t.path.parent == BUILTIN_DIR), key=lambda t: t.name)
    custom = sorted((t for t in found.values() if t.path.parent != BUILTIN_DIR), key=lambda t: t.name)
    return builtin + custom


def find(theme_id: str | None) -> Theme:
    """The theme with this id, else the default one."""
    themes = {t.id: t for t in available()}
    return themes.get(theme_id or "") or themes.get(DEFAULT_THEME) or next(iter(themes.values()))
