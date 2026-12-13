"""Translation services. Which one is used comes from `translator` in config.toml.

To add a service: write a module with translate(text, source, target, ...)
that raises TranslationError, add it to SERVICES in config.py, and add a
branch below.
"""

from ..config import Config
from . import deepl, google
from .base import TranslationError

__all__ = ["TranslationError", "translate", "display_name", "missing_key_message"]


def display_name(service: str) -> str:
    return google.NAME if service == "google" else deepl.NAME


def missing_key_message(cfg: Config) -> str | None:
    """A hint if the chosen service has no API key yet."""
    if cfg.translator == "google" and not cfg.google_api_key:
        return "Add your Google API key (google_api_key) to ~/.config/hypr-ocr-translate/config.toml"
    if cfg.translator == "deepl" and not cfg.deepl_api_key:
        return "Add your DeepL API key to ~/.config/hypr-ocr-translate/config.toml"
    return None


def translate(cfg: Config, text: str, source: str, target: str) -> str:
    """Translate with the service chosen in the config. source/target: "DE" or "EN"."""
    if cfg.translator == "google":
        return google.translate(text, source, target, cfg.google_api_key)
    return deepl.translate(text, source, target, cfg.deepl_api_key,
                           cfg.english_variant, cfg.german_formality)
