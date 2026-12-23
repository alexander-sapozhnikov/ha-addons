"""Russian text preparation for Supertonic.

Order matters:
    1. ru-normalizr expands numbers, dates, times, units and abbreviations
       into grammatically inflected Russian words.
    2. The accent dictionary adds stress marks and restores ё.

The dictionary lookup is deliberately limited to Cyrillic word tokens, so
Latin words and product names are left as-is.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from ru_normalizr import NormalizeOptions, normalize as normalize_numbers

from sacc import SaccDictionary

_LOGGER = logging.getLogger(__name__)

# The dictionary writes stress as combining acute U+0301 after the vowel.
_ACUTE = "\u0301"
_CYRILLIC_WORD_RE = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)*")

# Keep the normalizer's defaults (Latinization is already off), but make the
# important "leave my text alone otherwise" switches explicit.
_NORMALIZE_OPTIONS = NormalizeOptions(
    enable_latinization=False,
    enable_caps_normalization=False,
    enable_first_word_decap=False,
    remove_links=False,
    enable_url_normalization=False,
)

# Sentence punctuation followed by whitespace, or by the end of the current
# chunk (a thought may end at a tool-call boundary). Decimal commas/dots like
# 23,5 / 23.5 are protected explicitly below.
_SENTENCE_END_RE = re.compile(r"[.!?…]+(?:[\"'»”)\]]+)?(?=\s|$)")

# Common Russian and English abbreviations. A period after these is not a
# sentence boundary. This list is intentionally conservative.
_ABBREVIATIONS = {
    "т.е.", "т.п.", "т.д.", "т.к.", "т.н.", "т.о.", "т.ч.", "и т.д.",
    "и т.п.", "г.", "гг.", "ул.", "пр.", "пер.", "д.", "кв.", "корп.",
    "стр.", "рис.", "см.", "им.", "проф.", "доц.", "акад.", "напр.",
    "ок.", "руб.", "коп.", "тыс.", "млн.", "млрд.", "п.", "пп.", "в.",
    "вв.", "н.э.", "и.о.", "зав.", "зам.", "нач.", "отд.", "обл.",
    "гор.", "пос.", "дер.", "с.", "ст.", "ж.д.", "жд.", "мин.",
    "сек.", "ч.", "ед.", "экз.", "Mr.", "Mrs.", "Ms.", "Dr.", "e.g.",
    "i.e.", "etc.", "vs.",
}
_INITIAL_RE = re.compile(r"(?:^|[\s\"'«(])([A-Za-zА-Яа-яЁё])\.$")


def pop_complete_sentences(
    buffer: str, *, force: bool = False, max_chars: int = 300
) -> tuple[list[str], str]:
    """Split complete sentences off a streaming buffer.

    A split uses sentence punctuation followed by whitespace or the current
    chunk boundary, so a thought that ends before a tool call can be voiced
    immediately. Dots in decimal numbers are protected. The final sentence is
    emitted at SynthesizeStop or when the buffer grows beyond max_chars.
    """
    sentences: list[str] = []

    while buffer:
        split = _find_sentence_split(buffer)
        if split is None:
            break
        end, next_start = split
        sentence = buffer[:end].strip()
        if sentence:
            sentences.append(sentence)
        buffer = buffer[next_start:].lstrip()

    if force:
        remainder = buffer.strip()
        if remainder:
            sentences.append(remainder)
        buffer = ""

    elif len(buffer) > max_chars:
        cut = buffer.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        remainder = buffer[:cut].strip()
        if remainder:
            sentences.append(remainder)
        buffer = buffer[cut:].lstrip()

    return sentences, buffer


def _find_sentence_split(buffer: str) -> tuple[int, int] | None:
    search_from = 0
    while True:
        match = _SENTENCE_END_RE.search(buffer, search_from)
        if match is None:
            return None

        end = match.end()
        candidate = buffer[:end].strip()
        if _is_abbreviation_or_initial(candidate):
            search_from = end
            continue

        # A dot at the very end of the current chunk may be a decimal point
        # ("23" + "."), with the fractional digit arriving in the next chunk.
        # Do not cut a number in half; the follow-up chunk or Stop will finish it.
        if end == len(buffer) and match.group(0) == "." and match.start() > 0:
            if buffer[match.start() - 1].isdigit():
                search_from = end
                continue

        next_start = end
        while next_start < len(buffer) and buffer[next_start].isspace():
            next_start += 1
        return end, next_start


def _is_abbreviation_or_initial(candidate: str) -> bool:
    text = candidate.rstrip(" \t\r\n\"'»”)]")
    lower = text.lower()
    for abbr in _ABBREVIATIONS:
        abbr_lower = abbr.lower()
        if not lower.endswith(abbr_lower):
            continue
        # "текст." ends with "т.", but that is not the abbreviation "т.".
        # Only accept it when the abbreviation is a standalone token.
        before = len(text) - len(abbr_lower)
        if before == 0 or not (
            text[before - 1].isalnum() or text[before - 1] in "-"
        ):
            return True
    return bool(_INITIAL_RE.search(text))


class RussianTextNormalizer:
    """Number/date expansion + Russian stress/ё dictionary."""

    def __init__(self, dict_path: str | Path, enable_stress: bool = True) -> None:
        self.enable_stress = enable_stress
        self.dictionary = SaccDictionary(dict_path) if enable_stress else None
        if self.enable_stress:
            _LOGGER.info(
                "Loaded Russian accent dictionary: %s entries from %s",
                len(self.dictionary),
                Path(dict_path).name,
            )
        else:
            _LOGGER.info("Russian stress dictionary disabled by configuration")

    def prepare(self, text: str, language: str) -> str:
        text = text.strip()
        if not text or not language.lower().startswith("ru"):
            return text

        try:
            text = normalize_numbers(text, _NORMALIZE_OPTIONS)
        except Exception:  # pragma: no cover - defensive, keep old text
            _LOGGER.exception("ru-normalizr failed; sending text without number expansion")

        if not self.enable_stress:
            return text

        # Remove previously supplied stress marks before looking words up;
        # otherwise a mark would split the Cyrillic token in our regex.
        text = text.replace(_ACUTE, "")
        return _CYRILLIC_WORD_RE.sub(self._stress_match, text)

    def _stress_match(self, match: re.Match[str]) -> str:
        original = match.group(0)
        if "-" in original:
            parts = original.split("-")
            stressed_parts = [self._stress_word(part) for part in parts]
            return "-".join(stressed_parts)
        return self._stress_word(original)

    def _stress_word(self, word: str) -> str:
        stressed = self.dictionary.lookup(word)
        if stressed is None:
            return word
        return _restore_case(word, stressed)


def _restore_case(original: str, stressed: str) -> str:
    if original.isupper():
        return stressed.upper()
    if original[:1].isupper():
        return stressed[:1].upper() + stressed[1:]
    return stressed
