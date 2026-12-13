"""AnkiConnect, the Anki add-on that accepts commands over HTTP while Anki runs.

Add-on: https://ankiweb.net/shared/info/2055492159 (code 2055492159).
API: https://git.sr.ht/~foosoft/anki-connect
"""

import json
import urllib.error
import urllib.request
from typing import NamedTuple, cast

API_VERSION = 6
TAG = "hypr-ocr-translate"


class Card(NamedTuple):
    front: str  # English
    back: str  # German


class AnkiError(Exception):
    """Anki refused a request; the message is meant for the user."""


class AnkiUnavailable(AnkiError):
    """Anki is not running, or the AnkiConnect add-on is not installed."""


def invoke(url: str, action: str, timeout: float = 3.0, **params: object) -> object:
    """Run an AnkiConnect action and return its result, unchecked."""
    body = json.dumps({"action": action, "version": API_VERSION, "params": params}).encode()
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data: object = json.load(response)
    except urllib.error.HTTPError as exc:
        raise AnkiError(f"AnkiConnect answered HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise AnkiUnavailable("Anki is not running (or AnkiConnect is not installed)") from exc
    except (OSError, ValueError) as exc:
        raise AnkiError(f"Can't talk to AnkiConnect: {exc}") from exc
    if not isinstance(data, dict):
        raise AnkiError("AnkiConnect sent an unexpected response")
    # JSON object keys are always strings; the values are checked below or by the caller.
    reply = cast(dict[str, object], data)
    if "error" not in reply or "result" not in reply:
        raise AnkiError("AnkiConnect sent an unexpected response")
    if reply["error"] is not None:
        raise AnkiError(f"Anki: {reply['error']}")
    return reply["result"]


class Deck:
    """A deck to add cards to, with the note type the cards are made of."""

    def __init__(self, url: str, deck: str, note_type: str) -> None:
        self.url, self.deck, self.note_type = url, deck, note_type
        invoke(url, "createDeck", deck=deck)  # returns the existing deck if there is one
        fields = invoke(url, "modelFieldNames", modelName=note_type)
        names = [str(name) for name in cast(list[object], fields)] if isinstance(fields, list) else []
        if len(names) < 2:
            raise AnkiError(f"Anki note type {note_type!r} needs at least two fields")
        self.front_field, self.back_field = names[0], names[1]

    def add(self, card: Card) -> None:
        """Add the card. A card with the same front already in the deck counts as added."""
        note: dict[str, object] = {
            "deckName": self.deck,
            "modelName": self.note_type,
            "fields": {self.front_field: card.front, self.back_field: card.back},
            "options": {"allowDuplicate": False, "duplicateScope": "deck"},
            "tags": [TAG],
        }
        try:
            invoke(self.url, "addNote", note=note)
        except AnkiError as exc:
            if isinstance(exc, AnkiUnavailable) or "duplicate" not in str(exc).lower():
                raise
