"""Text helpers for TeraTTSv2's required language tags and streaming input."""

from __future__ import annotations

import re

_SENTENCE_END_RE = re.compile(r"[.!?…]+(?:[\"'»”)\]]+)?(?=\s|$)")
_LANGUAGE_TAG_RE = re.compile(r"<(ru|en)>", re.IGNORECASE)
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def ensure_language_tags(text: str, default_lang: str = "ru") -> str:
    """Wrap untagged text in <ru> or <en> segments based on its script.

    Text that already contains a Tera language tag is left untouched.
    Mixed Cyrillic/Latin text is split into contiguous script runs, so an
    English phrase inside a Russian sentence gets its own <en> segment.
    ASCII digits are always assigned to the Russian segment, so Tera expands
    numbers in Russian even in an English context. Punctuation and spaces
    stay with the preceding segment. Text with no letters uses the configured
    fallback language.
    """
    if _LANGUAGE_TAG_RE.search(text):
        return text

    if not text:
        return text

    fallback = default_lang if default_lang in ("ru", "en") else "ru"
    segments: list[tuple[str, str]] = []
    current_lang: str | None = None
    current: list[str] = []
    pending: list[str] = []

    for char in text:
        if _CYRILLIC_RE.match(char) or char.isascii() and char.isdigit():
            lang = "ru"
        elif _LATIN_RE.match(char):
            lang = "en"
        else:
            if current_lang is None:
                pending.append(char)
            else:
                current.append(char)
            continue

        if current_lang is None:
            current_lang = lang
            current = pending + [char]
            pending = []
        elif lang != current_lang:
            segments.append((current_lang, "".join(current)))
            current_lang = lang
            current = [char]
        else:
            current.append(char)

    if current_lang is not None:
        segments.append((current_lang, "".join(current)))
    elif pending:
        segments.append((fallback, "".join(pending)))

    if not segments:
        return text

    return "".join(
        f"<{lang}>{segment}</{lang}>" for lang, segment in segments
    )


def pop_complete_sentences(
    buffer: str,
    *,
    force: bool = False,
    max_chars: int = 300,
) -> tuple[list[str], str]:
    """Split complete sentences off a streaming text buffer."""
    sentences: list[str] = []

    while buffer:
        match = _SENTENCE_END_RE.search(buffer)
        if match is None:
            break
        end = match.end()
        sentence = buffer[:end].strip()
        if sentence:
            sentences.append(sentence)
        buffer = buffer[end:].lstrip()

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


def split_sentences(text: str, *, max_chars: int = 300) -> list[str]:
    sentences, remainder = pop_complete_sentences(
        text, force=True, max_chars=max_chars
    )
    if remainder.strip():
        sentences.append(remainder.strip())
    return sentences
