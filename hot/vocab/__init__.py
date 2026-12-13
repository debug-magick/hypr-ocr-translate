"""Vocabulary: counts the German words you translate and turns the frequent
ones into Anki cards (English front, German back).

The app calls record() after each translation that settles; the
`hypr-ocr-translate vocab` command calls report(). Nothing else here is used
by the app, so this package can be switched off (`vocab = false`) or moved
out without touching the rest.

Files in ~/.local/share/hypr-ocr-translate/:
  vocab.json  {"counts": {"sicher": 2, ...},  how often each entry was translated
               "carded": ["sicher", ...],      entries that already have a card
               "waiting": [["safe", "sicher"]]} cards Anki has not taken yet
  cards.tsv   every card made, in Anki's import format (File -> Import)
  vocab.lock  lets the app and the vocab command take turns with the files
"""

import fcntl
import json
import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import cast

from .. import config, translators
from . import words
from .anki import TAG, AnkiError, AnkiUnavailable, Card, Deck

__all__ = ["record", "report"]

log = logging.getLogger(__name__)

VOCAB_FILE = config.DATA_DIR / "vocab.json"
CARDS_FILE = config.DATA_DIR / "cards.tsv"
LOCK_FILE = config.DATA_DIR / "vocab.lock"


@dataclass
class _Data:
    counts: dict[str, int] = field(default_factory=dict[str, int])
    carded: list[str] = field(default_factory=list[str])
    waiting: list[Card] = field(default_factory=list[Card])


def record(german: str, english: str) -> str | None:
    """Count one translation. Returns news for the status line, or None.

    May translate once more (the dictionary form of the word) and talk to
    Anki, so call it off the GTK thread.
    """
    cfg, _ = config.load_config()
    if not cfg.vocab:
        return None
    entry = words.parse(german)
    with _locked():
        data = _load()
        card: Card | None = None
        if entry is not None:
            count = data.counts[entry.key] = data.counts.get(entry.key, 0) + 1
            log.info("Vocabulary: %r translated %d times", entry.key, count)
            if count >= cfg.vocab_threshold and entry.key not in data.carded:
                card = _make_card(cfg, entry, english)
                data.carded.append(entry.key)
                data.waiting.append(card)
                _append_to_tsv(cfg, card)
                log.info("Vocabulary: new card %s -> %s", card.front, card.back)
        _save(data)  # the count is safe even if Anki fails below
        if card is None and not data.waiting:
            return None
        sent, problem = _send_waiting(cfg, data)
        _save(data)
    if card is None:
        return f"Added {sent} waiting card(s) to Anki" if sent else None
    if problem is None:
        return f"New Anki card: {card.front} → {card.back}"
    if isinstance(problem, AnkiUnavailable):
        return f"New card {card.front} → {card.back}: it goes to Anki the next time Anki is open"
    return f"New card {card.front} → {card.back} is waiting: {problem}"


def report() -> str:
    """Counts and card status for the `vocab` command; first sends waiting cards."""
    cfg, _ = config.load_config()
    with _locked():
        data = _load()
        sent, problem = _send_waiting(cfg, data) if data.waiting else (0, None)
        _save(data)
    lines: list[str] = []
    if not cfg.vocab:
        lines += ["Vocabulary is off: set vocab = true in "
                  f"{config.display_path(config.CONFIG_FILE)}", ""]
    if data.counts:
        lines.append(f"Translated words (cards at {cfg.vocab_threshold}):")
        ranked = sorted(data.counts.items(), key=lambda item: (-item[1], item[0]))
        width = max(len(key) for key, _ in ranked)
        for key, count in ranked:
            mark = "  card" if key in data.carded else ""
            lines.append(f"  {key:<{width}}  {count:>3}{mark}")
    else:
        lines.append("No words counted yet")
    lines.append("")
    lines.append(f"Cards made: {len(data.carded)} (all in {config.display_path(CARDS_FILE)})")
    if sent:
        lines.append(f"Added {sent} waiting card(s) to the Anki deck {cfg.anki_deck!r}")
    if data.waiting:
        lines.append(f"Waiting for Anki: {len(data.waiting)} ({problem})")
    return "\n".join(lines)


# ------------------------------------------------------------------- cards

def _make_card(cfg: config.Config, entry: words.Entry, english: str) -> Card:
    """English front, German back. When the word was translated in another form
    (sicheren), the card has its dictionary form (sicher), translated afresh."""
    if entry.german.casefold() == entry.seen.casefold():
        return Card(_one_line(english), entry.german)
    try:
        front = translators.translate(cfg, entry.german, "DE", "EN")
        return Card(_one_line(front), entry.german)
    except translators.TranslationError as exc:
        log.warning("Could not translate %r for its card, using %r: %s",
                    entry.german, entry.seen, exc)
        return Card(_one_line(english), entry.seen)


def _one_line(text: str) -> str:
    """No tabs or line breaks (they would break the TSV), no full stop at the end."""
    return " ".join(text.split()).rstrip(".!")


def _send_waiting(cfg: config.Config, data: _Data) -> tuple[int, AnkiError | None]:
    """Give waiting cards to Anki, oldest first. Returns how many it took, and
    why the rest (if any) are still waiting."""
    sent = 0
    try:
        deck = Deck(cfg.anki_connect_url, cfg.anki_deck, cfg.anki_note_type)
        while data.waiting:
            deck.add(data.waiting[0])
            data.waiting.pop(0)
            sent += 1
    except AnkiUnavailable as exc:
        log.info("Cards wait for Anki: %s", exc)
        return sent, exc
    except AnkiError as exc:
        log.warning("Cards wait for Anki: %s", exc)
        return sent, exc
    if sent:
        log.info("Added %d card(s) to the Anki deck %r", sent, cfg.anki_deck)
    return sent, None


# ------------------------------------------------------------------- files

@contextmanager
def _locked() -> Generator[None]:
    """One reader-writer at a time, across the app's threads and the vocab command."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOCK_FILE, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _load() -> _Data:
    """The saved data, skipping anything malformed (the file may be edited by hand)."""
    try:
        raw = json.loads(VOCAB_FILE.read_text())
    except FileNotFoundError:
        return _Data()
    except (OSError, ValueError):
        log.exception("Could not read %s, starting a new one", VOCAB_FILE)
        VOCAB_FILE.replace(VOCAB_FILE.with_suffix(".broken.json"))  # keep it for the user
        return _Data()
    data = _Data()
    if not isinstance(raw, dict):
        return data
    raw = cast(dict[str, object], raw)
    counts, carded, waiting = raw.get("counts"), raw.get("carded"), raw.get("waiting")
    if isinstance(counts, dict):
        for key, count in cast(dict[str, object], counts).items():
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                data.counts[key.casefold()] = data.counts.get(key.casefold(), 0) + count
    if isinstance(carded, list):
        data.carded = [k.casefold() for k in cast(list[object], carded) if isinstance(k, str)]
    if isinstance(waiting, list):
        for item in cast(list[object], waiting):
            if isinstance(item, list) and len(item) == 2:  # pyright: ignore[reportUnknownArgumentType]
                front, back = cast(list[object], item)
                if isinstance(front, str) and isinstance(back, str):
                    data.waiting.append(Card(front, back))
    return data


def _save(data: _Data) -> None:
    payload: dict[str, object] = {
        "counts": data.counts, "carded": data.carded,
        "waiting": [[card.front, card.back] for card in data.waiting]}
    try:
        tmp = VOCAB_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        tmp.replace(VOCAB_FILE)
    except OSError:
        log.exception("Could not save %s", VOCAB_FILE)


def _append_to_tsv(cfg: config.Config, card: Card) -> None:
    """Keep every card in a file Anki can import, in case the deck is lost."""
    try:
        new = not CARDS_FILE.exists()
        with open(CARDS_FILE, "a", encoding="utf-8") as tsv:
            if new:  # Anki reads these headers and preselects the import options
                tsv.write(f"#separator:tab\n#html:false\n#notetype:{cfg.anki_note_type}\n"
                          f"#deck:{cfg.anki_deck}\n#tags:{TAG}\n")
            tsv.write(f"{card.front}\t{card.back}\n")
    except OSError:
        log.exception("Could not write %s", CARDS_FILE)
