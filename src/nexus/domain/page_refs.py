"""Which web addresses the chat may open, and how they are written. Pure rules.

A page is read only from an address the user typed themselves, or one that came back as a
source of a web search made for them. This module finds the addresses in what the user
typed and writes every address the one way, so "the same address" means the same text:
the scheme and host in lower case, no fragment, no default port, an empty path as "/".
Nothing else is changed (the path and the query are kept exactly), so a made-up or
extended address never matches one the user typed.
"""

import re
from collections.abc import Collection, Iterable
from urllib.parse import urlsplit

from nexus.domain.travel_research import safe_url

_ADDRESS = re.compile(r"https?://[^\s<>\"`]+", re.IGNORECASE)
# Punctuation after an address belongs to the sentence ("see https://x.com/a.").
_TRAILING = ".,;:!?'\u2019\u201d\u00bb\u2026"
_CLOSING = {")": "(", "]": "[", "}": "{"}
_DEFAULT_PORT = {"http": 80, "https": 443}
_HANDLE = re.compile(r"p\d{1,6}")
SCHEMES = ("https", "http")


def _trimmed(found: str) -> str:
    """The address without the sentence punctuation after it; a closing bracket stays
    only when the address opens it (a Wikipedia title like ``Foo_(bar)``)."""
    text = found
    while text:
        last = text[-1]
        if last in _TRAILING:
            text = text[:-1]
        elif last in _CLOSING and text.count(last) > text.count(_CLOSING[last]):
            text = text[:-1]
        else:
            break
    return text


def normal(raw: str) -> str | None:
    """The address written the one way, or None when it can't be (no host, a port that
    isn't a number, credentials, an IP address in brackets)."""
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").rstrip(".").lower()
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES or not host or ":" in host or "@" in parts.netloc:
        return None
    shown = host if port in (None, _DEFAULT_PORT[scheme]) else f"{host}:{port}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{scheme}://{shown}{parts.path or '/'}{query}"


def addresses_in(text: str) -> list[str]:
    """The web addresses written in ``text``, each in its normal form, once, in order."""
    found: dict[str, None] = {}
    for match in _ADDRESS.finditer(text):
        address = normal(_trimmed(match.group(0)))
        if address is not None:
            found.setdefault(address)
    return list(found)


def addresses_in_all(texts: Iterable[str]) -> frozenset[str]:
    return frozenset(a for text in texts for a in addresses_in(text))


def handle_of(raw: str) -> str | None:
    """A search source's handle ("p7") as the model wrote it, or None if it isn't one."""
    text = raw.strip().strip("[]()").strip().lower()
    return text if _HANDLE.fullmatch(text) else None


def readable(raw: str, blocked: Collection[str] = ()) -> str | None:
    """The address in its normal form if it is a public web page this app may ask a
    reader to open: http or https on the usual port, a real public host (no IP address,
    ``localhost``, ``.local`` or ``.internal`` name, credentials), and not one of
    ``blocked`` (Nexus's own hosts, and their subdomains)."""
    address = normal(raw)
    if address is None or safe_url(address, schemes=SCHEMES) is None:
        return None
    host = urlsplit(address).hostname or ""
    if any(host == b or host.endswith(f".{b}") for b in blocked):
        return None
    return address
