"""Which German texts are counted, and under which key.

Only a single word or a two-word phrase counts; anything longer is a sentence,
not vocabulary. A single word is reduced to its dictionary form with
simplemma (sicheren -> sicher, Häuser -> Haus) when that is installed, so
every form of a word adds to the same count. Two-word phrases are kept as
written, because reducing each word on its own breaks phrases such as
"guten Morgen".
"""

import logging
import re
from typing import NamedTuple

log = logging.getLogger(__name__)

MAX_WORDS = 2
# Taken off both ends of each word: punctuation that OCR and chat lines bring along.
_EDGE_CHARACTERS = "\"'`.,;:!?()[]{}<>«»‹›„“”‚‘’…–—-*/\\|"
# Letters only, with inner hyphens or apostrophes (E-Mail, geht's). No digits.
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")

_lemmatizer_missing_logged = False


class Entry(NamedTuple):
    key: str  # what is counted: lower case, dictionary form for single words
    german: str  # the German for the card
    seen: str  # the text as translated, without surrounding punctuation


def parse(text: str) -> Entry | None:
    """The entry to count for this German text, or None if it is not vocabulary."""
    words = [w.strip(_EDGE_CHARACTERS) for w in text.split()]
    if not 1 <= len(words) <= MAX_WORDS or not all(_WORD.fullmatch(w) for w in words):
        return None
    seen = " ".join(words)
    german = lemmatize(seen) if len(words) == 1 else seen
    return Entry(key=german.casefold(), german=german, seen=seen)


def lemmatize(word: str) -> str:
    """The dictionary form of a German word; the word itself without simplemma."""
    global _lemmatizer_missing_logged
    try:
        import simplemma  # optional: python-simplemma from the AUR
    except ImportError:
        if not _lemmatizer_missing_logged:
            log.info("simplemma is not installed: word forms are counted separately")
            _lemmatizer_missing_logged = True
        return word
    try:
        lemma = simplemma.lemmatize(word, lang="de") or word
        if lemma == word and word[:1].isupper():
            # Capitalized at the start of a line, simplemma takes an adjective
            # for a noun (Sichere). Use the lower-case form's dictionary form,
            # but only if that merely drops an ending (sichere -> sicher), so
            # real nouns stay (Haus, not hausen; Gemeinde, not gemeinden).
            lower = word.lower()
            lower_lemma = simplemma.lemmatize(lower, lang="de") or lower
            if lower_lemma != lower and lower.startswith(lower_lemma):
                lemma = lower_lemma
        return lemma
    except Exception:  # a third-party library: never let it stop the count
        log.exception("simplemma could not reduce %r", word)
        return word
