"""Lexical terms shared by passage ranking and excerpt selection."""

import re
import unicodedata
from collections.abc import Iterator
from itertools import pairwise

# Hiragana, katakana, and Han characters, including half-width katakana and
# supplementary ideographs. Punctuation such as the katakana middle dot
# separates runs.
_CJK_RUN = re.compile(
    "([\u3005\u3041-\u3096\u3099-\u309f\u30a1-\u30fa\u30fc-\u30ff"
    "\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f"
    "\U0001b000-\U0001b16f\U00020000-\U0002ee5f\U0002f800-\U0002fa1f"
    "\U00030000-\U0003347f]+)"
)
_WORD = re.compile(r"[^\W_]+")


def lexical_terms(text: str) -> Iterator[str]:
    """Yield case-folded words and overlapping CJK pairs in source order."""
    for index, part in enumerate(_CJK_RUN.split(unicodedata.normalize("NFC", text))):
        if index % 2:
            if len(part) == 1:
                yield part
            else:
                for first, second in pairwise(part):
                    yield first + second
        else:
            for word in _WORD.finditer(part):
                yield word[0].casefold()
