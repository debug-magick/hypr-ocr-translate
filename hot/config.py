"""Paths, user settings (config.toml) and remembered UI state (state.json)."""

import json
import logging
import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import TypedDict, cast

APP_NAME = "hypr-ocr-translate"

_home = Path.home()
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or _home / ".config") / APP_NAME
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or _home / ".local/state") / APP_NAME
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or _home / ".local/share") / APP_NAME
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")

CONFIG_FILE = CONFIG_DIR / "config.toml"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / f"{APP_NAME}.log"
SOCKET_PATH = RUNTIME_DIR / f"{APP_NAME}.sock"
LOCK_PATH = RUNTIME_DIR / f"{APP_NAME}.lock"

log = logging.getLogger(APP_NAME)

CONFIG_TEMPLATE = """\
# Hypr OCR Translate settings.
# Translation and OCR settings apply on the next translation.
# Window settings (font_size, buttons, button_style) apply after a restart:
# hypr-ocr-translate quit

# Which service translates: "deepl" or "google". Applies on the next translation.
translator = "deepl"

# DeepL API key from https://www.deepl.com/your-account/keys
# Free-plan keys end in ":fx". The DEEPL_AUTH_KEY environment variable overrides this.
deepl_api_key = ""

# Google Cloud Translation API key: in a Google Cloud project, enable the
# "Cloud Translation API", then APIs & Services -> Credentials -> Create API key.
# The GOOGLE_TRANSLATE_API_KEY environment variable overrides this.
google_api_key = ""

# DeepL only: English variant used when translating German -> English: "EN-US" or "EN-GB"
english_variant = "EN-US"

# DeepL only: tone when translating English -> German:
#   "default", "prefer_less" (informal "du"), "prefer_more" (formal "Sie")
german_formality = "default"

# Starting width in pixels (after that, the size you give the window is kept)
# and text size in points
width = 480
font_size = 14

# Buttons in the top row, left to right, from "select", "copy" and "hide".
# The language switch and the Theme menu are always there; Esc, Super+Shift+Y and
# Super+Q hide the window even without a "hide" button.
buttons = ["select", "copy", "hide"]

# How those buttons look: "text", "icon" or "icon+text"
button_style = "icon"

# OCR: how much to enlarge the selected area before reading it (1-4).
# Game text is small, so 3 usually reads best.
ocr_scale = 3

# Tesseract page layout mode: 6 = one block of text, 4 = a column of lines,
# 3 = automatic (several columns)
ocr_psm = 6

# Folder with tesseract language files; empty = system default (/usr/share/tessdata)
tessdata_dir = ""

# Vocabulary: count the German words and two-word phrases you translate
# (longer text is not counted). When one has been translated vocab_threshold
# times, it becomes an Anki card: English on the front, German on the back.
# Cards go straight into anki_deck through the AnkiConnect add-on while Anki
# is running; otherwise they wait and are added the next time.
# Counts and cards: ~/.local/share/hypr-ocr-translate/
vocab = false
vocab_threshold = 3
anki_deck = "German"
# Note type for the cards; its first field is the front, its second the back
anki_note_type = "Basic"
anki_connect_url = "http://127.0.0.1:8765"
"""


@dataclass
class Config:
    translator: str = "deepl"
    deepl_api_key: str = ""
    google_api_key: str = ""
    english_variant: str = "EN-US"
    german_formality: str = "default"
    width: int = 480
    font_size: int = 14
    ocr_scale: int = 3
    ocr_psm: int = 6
    tessdata_dir: str = ""
    buttons: list[str] = field(default_factory=lambda: list(BUTTON_NAMES))
    button_style: str = "icon"
    vocab: bool = False
    vocab_threshold: int = 3
    anki_deck: str = "German"
    anki_note_type: str = "Basic"
    anki_connect_url: str = "http://127.0.0.1:8765"


class State(TypedDict):
    """What save_state writes to state.json."""
    x: int | None  # monitor-local window position; None = centre it
    y: int | None
    width: int
    height: int
    input_height: int  # input caption and box, down to the divider
    direction: str
    theme: str | None


SERVICES = ("deepl", "google")
BUTTON_NAMES = ("select", "copy", "hide")
BUTTON_STYLES = ("text", "icon", "icon+text")


def display_path(path: Path) -> str:
    """~/.config/... instead of /home/name/.config/..."""
    try:
        return "~/" + str(path.relative_to(_home))
    except ValueError:
        return str(path)


def ensure_config_file() -> None:
    if not CONFIG_FILE.exists():
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(CONFIG_TEMPLATE)
        CONFIG_FILE.chmod(0o600)  # it will hold an API key


def load_config() -> tuple[Config, str | None]:
    """Return the settings and an error message if the file could not be used."""
    ensure_config_file()
    cfg = Config()
    errors: list[str] = []
    data: dict[str, object]
    try:
        data = tomllib.loads(CONFIG_FILE.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        data = {}
        errors.append(f"Config file has an error, using defaults: {exc}")

    for f in fields(Config):
        if f.name in data:
            value = data[f.name]
            if isinstance(value, type(getattr(cfg, f.name))):
                setattr(cfg, f.name, value)
            else:
                errors.append(f"Config: '{f.name}' has the wrong type, using the default")

    cfg.deepl_api_key = (os.environ.get("DEEPL_AUTH_KEY") or cfg.deepl_api_key).strip()
    cfg.google_api_key = (os.environ.get("GOOGLE_TRANSLATE_API_KEY") or cfg.google_api_key).strip()
    cfg.translator = cfg.translator.strip().lower()
    if cfg.translator not in SERVICES:
        errors.append(f"Config: translator must be {' or '.join(repr(s) for s in SERVICES)}; "
                      "using \"deepl\"")
        cfg.translator = "deepl"
    if cfg.english_variant.upper() not in ("EN-US", "EN-GB"):
        cfg.english_variant = "EN-US"
    cfg.english_variant = cfg.english_variant.upper()
    cfg.width = max(320, min(cfg.width, 1600))
    cfg.font_size = max(8, min(cfg.font_size, 32))
    cfg.ocr_scale = max(1, min(cfg.ocr_scale, 4))
    cfg.vocab_threshold = max(1, cfg.vocab_threshold)
    cfg.anki_deck = cfg.anki_deck.strip() or "German"
    cfg.anki_note_type = cfg.anki_note_type.strip() or "Basic"

    names = [str(b).strip().lower() for b in cfg.buttons]
    unknown = [b for b in names if b not in BUTTON_NAMES]
    if unknown:
        errors.append(f"Config: unknown button {', '.join(repr(b) for b in unknown)}; "
                      f"use {', '.join(repr(b) for b in BUTTON_NAMES)}")
    cfg.buttons = list(dict.fromkeys(b for b in names if b in BUTTON_NAMES))  # no repeats
    cfg.button_style = cfg.button_style.strip().lower().replace(" ", "")
    if cfg.button_style not in BUTTON_STYLES:
        errors.append(f"Config: button_style must be {', '.join(repr(b) for b in BUTTON_STYLES)}")
        cfg.button_style = "icon"
    return cfg, "; ".join(errors) or None


def load_state() -> dict[str, object]:
    """The saved state as it is in the file: check each value before using it,
    since the file may be from an older version or edited by hand."""
    try:
        state = json.loads(STATE_FILE.read_text())
        # JSON object keys are always strings; values are checked by the caller.
        return cast(dict[str, object], state) if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: State) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(STATE_FILE)
    except OSError:
        log.exception("Could not save state")
