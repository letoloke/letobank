"""Diacritic-insensitive text folding shared by every search box."""

from __future__ import annotations

import unicodedata

# NFKD handles the usual accents and tildes. These letters do not decompose,
# so map them explicitly to keep searches predictable across Latin alphabets.
_TRANSLITERATIONS = str.maketrans(
    {
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "ß": "ss",
        "ø": "o",
        "Ø": "O",
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "ð": "d",
        "Ð": "D",
        "þ": "th",
        "Þ": "Th",
        "ħ": "h",
        "Ħ": "H",
        "ı": "i",
        "ŧ": "t",
        "Ŧ": "T",
    }
)


def fold_search(text: str) -> str:
    """Lowercase ``text`` and strip accents, tildes and other diacritics.

    ``Café`` and ``cafe`` both become ``cafe``; ``Straße`` and ``strasse``
    both become ``strasse``. Scripts without diacritics are unchanged.
    """
    if not text:
        return ""
    decomposed = unicodedata.normalize(
        "NFKD", text.translate(_TRANSLITERATIONS)
    )
    without_marks = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    return without_marks.casefold()
