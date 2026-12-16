"""Observed public web destinations. Search results can never execute instructions."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

_PROVIDER = "https://html.duckduckgo.com/html/"
_PROVIDER_HOSTS = {"duckduckgo.com", "html.duckduckgo.com", "www.duckduckgo.com"}
_MAX_BYTES = 1_500_000
RESULT_LIMIT = 8


@dataclass(frozen=True)
class WebResult:
    title: str
    url: str

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").removeprefix("www.")


def public_destination(url: str) -> str:
    """Validate the browser destination without fetching it or following its redirects."""
    if any(ord(char) < 33 or char in "\\\u202e\u202d\u2066\u2067\u2068\u2069" for char in url) or len(url) > 2000:
        return ""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").casefold().rstrip(".")
        port = parts.port
        host = host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return ""
    if (parts.scheme not in {"http", "https"} or not host or parts.username is not None
            or parts.password is not None or port not in {None, 80, 443}):
        return ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if (not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host)
                or host.rsplit(".", 1)[-1].isdigit()
                or host.rsplit(".", 1)[-1] in {"localhost", "local", "internal", "test", "invalid", "example"}):
            return ""
    else:
        return ""
    return url


class ResultsPage(HTMLParser):
    """Read organic result headings in provider order, skipping sponsored rows."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[WebResult] = []
        self._url = ""
        self._title: list[str] = []
        self._seen: set[str] = set()

    def handle_starttag(self, tag, attrs) -> None:
        if tag != "a" or len(self.results) >= RESULT_LIMIT:
            return
        attr = dict(attrs)
        classes = set((attr.get("class") or "").split())
        if "result__a" not in classes or "result__a--ad" in classes:
            return
        href = attr.get("href") or ""
        try:
            target = urlsplit(urljoin(_PROVIDER, href))
            if target.hostname in _PROVIDER_HOSTS:
                href = parse_qs(target.query).get("uddg", [""])[0] if target.path.rstrip("/") == "/l" else ""
            url = public_destination(href)
        except ValueError:
            return
        if url and url not in self._seen and (urlsplit(url).hostname not in _PROVIDER_HOSTS):
            self._url, self._title = url, []

    def handle_data(self, data: str) -> None:
        if self._url:
            self._title.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or not self._url:
            return
        text = " ".join("".join(self._title).split())[:160]
        if text:
            self._seen.add(self._url)
            self.results.append(WebResult(text, self._url))
        self._url, self._title = "", []


def search_public_web(query: str) -> list[WebResult]:
    request = Request(_PROVIDER, data=urlencode({"q": query, "kp": "1"}).encode(),
                      headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
    with urlopen(request, timeout=6) as response:
        if urlsplit(response.geturl()).hostname not in _PROVIDER_HOSTS:
            raise OSError("search provider redirected away from its domain")
        page = response.read(_MAX_BYTES + 1)
    if len(page) > _MAX_BYTES:
        raise OSError("search response too large")
    parser = ResultsPage()
    parser.feed(page.decode("utf-8", errors="replace"))
    if not parser.results and b"no-results" not in page:
        raise OSError("search provider supplied no readable results")
    return parser.results


def choose_site(name: str, results: list[WebResult]) -> WebResult | None:
    def key(value: str) -> str:
        return "".join(re.findall(r"[^\W_]+", value.casefold().replace("ё", "е")))

    wanted = key(name)
    if not wanted:
        return None
    choices: dict[str, WebResult] = {}
    for item in results:
        parsed = urlsplit(item.url)
        stem = item.host.split(".")[0]
        try:
            stem = stem.encode("ascii").decode("idna")
        except UnicodeError:
            continue
        label = re.split(r"\s+[|—–-]\s+", item.title, maxsplit=1)[0]
        homepage = parsed.path.rstrip("/") in {"", "/ru", "/en", "/index.html"}
        if homepage and (key(stem) == wanted or key(label) == wanted):
            choices.setdefault(item.host, item)
    return next(iter(choices.values())) if len(choices) == 1 else None
