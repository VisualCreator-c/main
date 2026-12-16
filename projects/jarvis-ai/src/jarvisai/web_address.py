"""HTTP(S) addresses for browser navigation. No URL from here is fetched by Jarvis."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def browser_url(value: str, *, allow_bare: bool = True) -> str:
    """Validate and normalize a URL, retaining its path, query, port and fragment."""
    if (not isinstance(value, str) or not 0 < len(value) <= 2000 or
            any(char.isspace() or ord(char) < 33 or char in "\\\u202d\u202e\u2066\u2067\u2068\u2069" for char in value)):
        return ""
    explicit = bool(_SCHEME.match(value))
    if not explicit and (not allow_bare or value.startswith("/")):
        return ""
    try:
        parts = urlsplit(value if explicit else "https://" + value)
        raw_host = (parts.hostname or "").rstrip(".")
        port = parts.port
        if (parts.scheme not in ("http", "https") or not raw_host
                or parts.username is not None or parts.password is not None or port == 0):
            return ""
        try:
            ip = ipaddress.ip_address(raw_host)
        except ValueError:
            host = raw_host.encode("idna").decode("ascii").casefold()
            if not all(_LABEL.fullmatch(label) for label in host.split(".")):
                return ""
            if not explicit and host != "localhost" and ("." not in host or host.rsplit(".", 1)[-1].isdigit()):
                return ""
        else:
            host = f"[{ip}]" if ip.version == 6 else str(ip)
    except (ValueError, UnicodeError):
        return ""
    return urlunsplit((parts.scheme, host + (f":{port}" if port is not None else ""),
                       parts.path, parts.query, parts.fragment))


def same_site(first: str, second: str) -> bool:
    """Compare browser destinations after common redirects to HTTPS or www."""
    left, right = urlsplit(first), urlsplit(second)
    if (not left.hostname or not right.hostname
            or left.hostname.removeprefix("www.") != right.hostname.removeprefix("www.")):
        return False
    left_port = left.port or (443 if left.scheme == "https" else 80)
    right_port = right.port or (443 if right.scheme == "https" else 80)
    if left.scheme == right.scheme:
        return left_port == right_port
    return left.scheme == "http" and right.scheme == "https" and (left_port, right_port) == (80, 443)


SEARCH_HOME = {
    "google": "https://www.google.com/", "гугл": "https://www.google.com/", "гугле": "https://www.google.com/",
    "yandex": "https://ya.ru/", "яндекс": "https://ya.ru/", "яндексе": "https://ya.ru/",
    "bing": "https://www.bing.com/", "бинге": "https://www.bing.com/",
    "duckduckgo": "https://duckduckgo.com/",
    "brave": "https://search.brave.com/", "brave search": "https://search.brave.com/",
    "qwant": "https://www.qwant.com/", "ecosia": "https://www.ecosia.org/",
    "startpage": "https://www.startpage.com/", "kagi": "https://kagi.com/",
}
