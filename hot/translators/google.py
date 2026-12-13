"""Google Cloud Translation API, Basic edition (v2).

https://cloud.google.com/translate/docs/reference/rest/v2/translate
Needs an API key from a Google Cloud project with the Cloud Translation API
enabled (which in turn needs billing set up; there is a free monthly allowance).
"""

from .base import TranslationError, post_json

NAME = "Google"
ENDPOINT = "https://translation.googleapis.com/language/translate/v2"


def translate(text: str, source: str, target: str, api_key: str,
              endpoint: str | None = None) -> str:
    """source/target are "DE" or "EN"."""
    if not api_key:
        raise TranslationError("No Google API key. Add google_api_key to "
                               "~/.config/hypr-ocr-translate/config.toml")
    body: dict[str, object] = {
        "q": [text],
        "source": source.lower(),
        "target": target.lower(),
        "format": "text",  # plain text back, not HTML with &quot; and friends
    }
    # The key goes in a header rather than the URL, so it never shows up in logs.
    reply = post_json(endpoint or ENDPOINT, body, {"X-Goog-Api-Key": api_key}, NAME, _describe)
    try:
        return "".join(t["translatedText"] for t in reply["data"]["translations"])
    except (KeyError, TypeError) as exc:
        raise TranslationError("Google sent an unexpected response") from exc


def _describe(status: int, message: str) -> str:
    lowered = message.lower()
    if status == 400 and "api key" in lowered:
        return ("Google rejected the API key. Check google_api_key in "
                "~/.config/hypr-ocr-translate/config.toml")
    if status == 403:
        # Usually "Cloud Translation API has not been used in project ... or it
        # is disabled" or a billing problem; Google's own words say which.
        return f"Google refused the request: {message[:200] or 'forbidden'}"
    if status == 429:
        return "Too many requests to Google, or the quota is used up. Try again later"
    if status >= 500:
        return f"Google is having problems (HTTP {status}). Try again later"
    return f"Google error (HTTP {status}){': ' + message[:200] if message else ''}"
