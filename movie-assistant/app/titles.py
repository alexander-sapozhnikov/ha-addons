from __future__ import annotations

import re
from typing import Optional

_STOPWORDS = {
    "и", "в", "во", "на", "с", "со", "к", "ко", "по", "о", "об", "от", "до", "из",
    "за", "для", "а", "но", "или", "же", "ли", "the", "a", "an", "of", "and",
    "or", "in", "on", "at", "to", "for", "with", "part", "фильм", "кино", "сериал",
    "сезон", "серию", "серия", "серии", "найди", "мне", "пожалуйста",
}

_ORDINAL_WORDS = {
    "первый": 1, "первая": 1, "первое": 1, "первые": 1, "первую": 1, "первого": 1, "первой": 1, "первом": 1,
    "второй": 2, "вторая": 2, "второе": 2, "вторые": 2, "вторую": 2, "второго": 2, "второй2": 2,
    "третий": 3, "третья": 3, "третье": 3, "третьи": 3, "третью": 3, "третьего": 3, "третьей": 3,
    "четвёртый": 4, "четвертый": 4, "четвёртая": 4, "четвертая": 4, "четвёртое": 4, "четвертое": 4,
    "четвёртую": 4, "четвертую": 4, "четвёртого": 4, "четвертого": 4, "четвёртой": 4, "четвертой": 4,
    "пятый": 5, "пятая": 5, "пятое": 5, "пятые": 5, "пятую": 5, "пятого": 5, "пятой": 5,
    "шестой": 6, "шестая": 6, "шестое": 6, "шестую": 6, "шестого": 6, "шестой2": 6,
    "седьмой": 7, "седьмая": 7, "седьмое": 7, "седьмую": 7, "седьмого": 7,
    "восьмой": 8, "восьмая": 8, "восьмое": 8, "восьмую": 8, "восьмого": 8,
    "девятый": 9, "девятая": 9, "девятое": 9, "девятую": 9, "девятого": 9,
    "десятый": 10, "десятая": 10, "десятое": 10, "десятую": 10, "десятого": 10,
    "одиннадцатый": 11, "двенадцатый": 12, "тринадцатый": 13, "четырнадцатый": 14,
    "пятнадцатый": 15, "шестнадцатый": 16, "семнадцатый": 17, "восемнадцатый": 18,
    "девятнадцатый": 19, "двадцатый": 20,
}
_ROMAN = {
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7,
    "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12,
}
_PART_MARKERS = {"часть", "фильм", "глава", "part", "film", "chapter"}


def normalize_text(text: str) -> str:
    text = (text or "").lower().replace("ё", "е")
    return re.sub(r"[^a-zа-я0-9]+", " ", text).strip()


def tokens(text: str) -> list[str]:
    out = []
    for t in normalize_text(text).split():
        if t in _STOPWORDS:
            continue
        if len(t) <= 1:
            continue
        out.append(t)
    return out


def _raw_tokens(text: str) -> list[str]:
    return normalize_text(text).split()


def _token_number(token: str) -> Optional[int]:
    if token.isdigit():
        n = int(token)
        if 1 <= n <= 20:
            return n
        return None
    if token in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[token]
    if token in _ROMAN:
        return _ROMAN[token]
    return None


def parse_title_part(text: str) -> tuple[list[str], Optional[int]]:
    """Split a title into base tokens and an optional franchise part number.

    Examples:
      "Один дома" -> (["один", "дома"], None)
      "Один дома 3" -> (["один", "дома"], 3)
      "Гарри Поттер пятая часть" -> (["гарри", "поттер"], 5)
      "Гарри Поттер и Дары смерти: Часть 2" -> (["гарри","поттер","дары","смерти"], 2)
    """
    raw = _raw_tokens(text)
    # Keep stopwords out of the base, but keep ordinal/marker tokens for detection.
    skip = _STOPWORDS
    cleaned: list[tuple[int, str]] = []
    for idx, tok in enumerate(raw):
        if tok in skip and tok not in _PART_MARKERS and tok not in _ORDINAL_WORDS:
            continue
        if len(tok) <= 1 and not tok.isdigit() and tok not in _ROMAN:
            continue
        cleaned.append((idx, tok))
    for pos, (_, tok) in enumerate(cleaned):
        num = _token_number(tok)
        if num is None:
            continue
        # A 4-digit token is a year, not a part number.
        if tok.isdigit() and len(tok) >= 4:
            continue
        # Prefer an explicit marker ("часть 2") or a trailing/standalone number.
        prev_tok = cleaned[pos - 1][1] if pos > 0 else ""
        next_tok = cleaned[pos + 1][1] if pos + 1 < len(cleaned) else ""
        has_marker = prev_tok in _PART_MARKERS or next_tok in _PART_MARKERS
        standalone = pos >= 1 and (pos == len(cleaned) - 1 or next_tok in _PART_MARKERS or prev_tok in _PART_MARKERS)
        # In titles like "Один дома 2: Затерянный..." the number is followed by words.
        if has_marker or standalone or (tok.isdigit()):
            marker_pos = pos
            if prev_tok in _PART_MARKERS:
                marker_pos = pos - 1
            base_raw = [t for _, t in cleaned[:marker_pos]]
            base_tokens = [t for t in base_raw if t not in skip and t not in _PART_MARKERS and _token_number(t) is None]
            return base_tokens, num
    base_tokens = [t for _, t in cleaned if t not in skip and t not in _PART_MARKERS and _token_number(t) is None]
    return base_tokens, None


def has_unresolved_ordinal(text: str) -> bool:
    _, part = parse_title_part(text)
    if part is not None:
        return True
    low = (text or "").lower()
    return bool(re.search(r"(?i)(часть|фильм|глава|part)\s*(номер\s*)?\d{1,2}\b|\b\d{1,2}\s*(часть|фильм)\b", low))
