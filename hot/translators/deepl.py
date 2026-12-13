"""DeepL API (https://developers.deepl.com/docs/api-reference/translate)."""

from .base import TranslationError, post_json

NAME = "DeepL"
FREE_ENDPOINT = "https://api-free.deepl.com/v2/translate"
PRO_ENDPOINT = "https://api.deepl.com/v2/translate"


def endpoint_for(api_key: str) -> str:
    # Free-plan keys end in ":fx" and must use the free host.
    return FREE_ENDPOINT if api_key.endswith(":fx") else PRO_ENDPOINT


def translate(text: str, source: str, target: str, api_key: str,
              english_variant: str = "EN-US", formality: str = "default",
              endpoint: str | None = None) -> str:
    """source/target are "DE" or "EN"."""
    if not api_key:
        raise TranslationError("No DeepL API key. Add deepl_api_key to "
                               "~/.config/hypr-ocr-translate/config.toml")
    target_code = english_variant if target == "EN" else target
    body: dict[str, object] = {"text": [text], "source_lang": source, "target_lang": target_code}
    if formality and formality != "default" and target == "DE":
        body["formality"] = formality

    reply = post_json(endpoint or endpoint_for(api_key), body,
                      {"Authorization": f"DeepL-Auth-Key {api_key}"}, NAME, _describe)
    try:
        return "".join(t["text"] for t in reply["translations"])
    except (KeyError, TypeError) as exc:
        raise TranslationError("DeepL sent an unexpected response") from exc


def _describe(status: int, message: str) -> str:
    known = {
        403: "DeepL rejected the API key. Check deepl_api_key in "
             "~/.config/hypr-ocr-translate/config.toml",
        429: "Too many requests to DeepL. Wait a moment and try again",
        456: "DeepL monthly character quota is used up",
    }
    if status in known:
        return known[status]
    if status >= 500:
        return f"DeepL is having problems (HTTP {status}). Try again later"
    return f"DeepL error (HTTP {status}){': ' + message if message else ''}"
