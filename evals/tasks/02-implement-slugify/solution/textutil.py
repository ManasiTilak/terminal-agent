import re
import unicodedata


def slugify(text: str) -> str:
    """Turn ``text`` into a URL slug.

    Rules, applied in this order:
    1. Accented Latin letters are reduced to their base letter ("é" -> "e").
       Any other non-ASCII character is dropped.
    2. The result is lower-cased.
    3. Every run of characters that are not a-z or 0-9 becomes a single "-".
    4. Leading and trailing "-" are removed.

    If nothing is left, return "untitled".

    >>> slugify("Hello, World!")
    'hello-world'
    """
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug or "untitled"


def word_count(text: str) -> int:
    return len(text.split())
