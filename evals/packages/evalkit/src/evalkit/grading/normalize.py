"""Answer normalisation.

Normalisation is deliberately *conservative*: it removes presentation noise
(case, whitespace, Unicode width, surrounding quotes, a trailing full stop,
thousands separators) but never guesses. An answer containing two different
numbers is ambiguous and does not parse — a grader must not pick the one that
happens to be right.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

_WS = re.compile(r"\s+")
_QUOTES = "\"'`“”‘’"
# A number with optional sign, thousands separators and decimals. Units and
# currency symbols around it are tolerated; other digits are not.
_NUMBER = re.compile(r"(?<![\w.])[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w.])")
_LIST_SPLIT = re.compile(r"[\n;,]+")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")


def normalize_text(value: Any) -> str:
    """Canonical comparison form of a short textual answer."""
    text = unicodedata.normalize("NFKC", str(value)).strip()
    text = text.strip(_QUOTES).strip()
    text = _WS.sub(" ", text).casefold()
    if text.endswith(".") and not text.endswith(".."):
        text = text[:-1].rstrip()
    return text


def parse_number(value: Any) -> float | None:
    """Parse a single numeric answer; ``None`` if absent or ambiguous."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = unicodedata.normalize("NFKC", str(value))
    matches = {m.group(0).replace(",", "").replace("−", "-") for m in _NUMBER.finditer(text)}
    if len(matches) != 1:
        return None
    return float(matches.pop())


def parse_string_list(value: Any) -> list[str] | None:
    """Parse a list answer from a JSON array or a delimited/bulleted string."""
    if isinstance(value, list | tuple | set | frozenset):
        return [str(v) for v in value]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        return [str(v) for v in parsed] if isinstance(parsed, list) else None
    items = [_BULLET.sub("", part).strip() for part in _LIST_SPLIT.split(text)]
    return [i for i in items if i]
