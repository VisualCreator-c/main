"""Exact code extraction from a chat message.

Guarantees (tested):
* ``message[block.start:block.end] == block.raw`` for every block;
* ``block.source`` is a verbatim slice of the message: indentation, comments, string literals,
  Unicode, trailing whitespace and line endings (LF / CRLF / CR / mixed) are never changed;
* blocks are returned separately and in order; they are never merged.

No speech normalisation or text clean-up is applied to code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .detectors import detect_language
from .languages import alias_to_language, extension_to_language
from .models import CodeLanguage as L
from .prose import is_codey, is_instruction_header, line_codeness, prose_ratio

_LINE_RX = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")
_OPEN_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})([^\r\n]*?)[ \t]*(?:\r\n|\n|\r)?$")
_ONE_LINE_FENCE = re.compile(r"^ {0,3}(`{3,})([^`\r\n]*?)\1[ \t]*(?:\r\n|\n|\r)?$")
_FILE_TOKEN = re.compile(r"^[\w./\\-]+\.[A-Za-z0-9]{1,6}$")
_FILE_KV = re.compile(r"(?:title|file|filename|name)\s*=\s*[\"']?([^\"'\s]+)[\"']?", re.IGNORECASE)
_FILENAME_LINE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*|__)?(?:(?:file(?:name)?|файл)\s*[:：]?\s*)?[`*_]*([\w./\\-]+\.[A-Za-z0-9]{1,6})[`*_]*\s*:?\s*[`*_]*\s*$",
    re.IGNORECASE)
_INLINE_RX = re.compile(r"(?<!`)`([^`\r\n]{2,300})`(?!`)")
MAX_BLOCKS = 64


@dataclass(frozen=True)
class RawBlock:
    start: int
    end: int
    source: str
    raw: str
    fenced: bool
    terminated: bool = True
    fence_label: str = ""
    filename: str = ""
    inline: bool = False


@dataclass(frozen=True)
class Extraction:
    blocks: tuple[RawBlock, ...]
    prose: str  # the message with code blocks removed (inline spans keep their text), for intent rules


def line_ending_of(source: str) -> str:
    crlf = source.count("\r\n")
    lf = source.count("\n") - crlf
    cr = source.count("\r") - crlf
    kinds = [k for k, v in (("crlf", crlf), ("lf", lf), ("cr", cr)) if v]
    if not kinds:
        return "none"
    return kinds[0] if len(kinds) == 1 else "mixed"


def _split_lines(text: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group(0)) for m in _LINE_RX.finditer(text)]


def _parse_info(info: str) -> tuple[str, str]:
    """Return (label, filename) from a fence info string."""
    info = info.strip()
    if not info:
        return "", ""
    filename = ""
    kv = _FILE_KV.search(info)
    if kv and _FILE_TOKEN.match(kv.group(1)):
        filename = kv.group(1)
    first = info.split(None, 1)[0]
    first = first.strip("{}").lstrip(".")
    if first.lower().startswith("lang=") or first.lower().startswith("language="):
        first = first.split("=", 1)[1].strip("\"'")
    if _FILE_TOKEN.match(first) and (extension_to_language(first) is not None):
        return "", filename or first
    if not filename:
        for token in info.split()[1:]:
            token = token.strip("\"'{},")
            if _FILE_TOKEN.match(token) and extension_to_language(token) is not None:
                filename = token
                break
    return first, filename


def _preceding_filename(lines: list[tuple[int, str]], idx: int) -> str:
    for back in (1, 2):
        j = idx - back
        if j < 0:
            break
        text = lines[j][1].strip()
        if not text:
            continue
        m = _FILENAME_LINE.match(lines[j][1].rstrip("\r\n"))
        if m and extension_to_language(m.group(1)) is not None:
            return m.group(1)
        break
    return ""


def _fenced_blocks(text: str, lines: list[tuple[int, str]]) -> tuple[list[RawBlock], set[int]]:
    blocks: list[RawBlock] = []
    consumed: set[int] = set()
    i = 0
    while i < len(lines) and len(blocks) < MAX_BLOCKS:
        off, line = lines[i]
        one = _ONE_LINE_FENCE.match(line)
        if one and one.group(2).strip():
            content = one.group(2)
            label = ""
            first, _, rest = content.strip().partition(" ")
            if rest and alias_to_language(first) is not None:
                label, content = first, rest
            end = off + len(line.rstrip("\r\n"))
            blocks.append(RawBlock(off, end, content, text[off:end], True, True, label, ""))
            consumed.add(i)
            i += 1
            continue
        m = _OPEN_FENCE.match(line)
        if not m or (m.group(2)[0] == "`" and "`" in m.group(3)):
            i += 1
            continue
        fence = m.group(2)
        label, filename = _parse_info(m.group(3))
        if not filename:
            filename = _preceding_filename(lines, i)
        j, closed = i + 1, False
        while j < len(lines):
            cm = re.match(r"^ {0,3}(" + re.escape(fence[0]) + r"{" + str(len(fence)) + r",})[ \t]*(?:\r\n|\n|\r)?$", lines[j][1])
            if cm:
                closed = True
                break
            j += 1
        content_start = off + len(line)
        if closed:
            content_end = lines[j][0]
            end = lines[j][0] + len(lines[j][1].rstrip("\r\n"))
            last = j
        else:
            content_end = len(text)
            end = len(text)
            last = len(lines) - 1
        blocks.append(RawBlock(off, end, text[content_start:content_end], text[off:end], True, closed, label, filename))
        consumed.update(range(i, last + 1))
        i = last + 1
    return blocks, consumed


def _unfenced_regions(text: str, lines: list[tuple[int, str]], consumed: set[int]) -> list[RawBlock]:
    out: list[RawBlock] = []
    n = len(lines)
    i = 0
    while i < n and len(out) < MAX_BLOCKS:
        if i in consumed or is_codey(lines[i][1]) is not True:
            i += 1
            continue
        a, j, last_code = i, i, i
        while j < n and j not in consumed:
            line = lines[j][1]
            score = line_codeness(line)
            if score is None:  # blank: continue only if code follows
                k = j + 1
                while k < n and k not in consumed and line_codeness(lines[k][1]) is None:
                    k += 1
                nxt = line_codeness(lines[k][1]) if k < n and k not in consumed else None
                indented = k < n and k not in consumed and lines[k][1].startswith((" ", "\t"))
                if nxt is not None and (nxt >= 2.0 or (indented and nxt >= 0.0)):
                    j = k
                    continue
                break
            stripped_indent = line.startswith((" ", "\t"))
            if score >= 2.0 or (stripped_indent and score >= 0.0) or (score >= 1.0 and j > a):
                last_code = j
                j += 1
                continue
            break
        b = last_code
        start = lines[a][0]
        end_line = lines[b]
        end = end_line[0] + len(end_line[1].rstrip("\r\n"))
        raw = text[start:end]
        codey_lines = sum(1 for k in range(a, b + 1) if is_codey(lines[k][1]) is True)
        previous = a - 1
        while previous >= 0 and not lines[previous][1].strip():
            previous -= 1
        introduced = previous >= 0 and is_instruction_header(lines[previous][1])
        threshold = 0.45 if introduced else 0.6
        if prose_ratio(raw) < 0.5 and (codey_lines >= 2 or detect_language(raw).confidence >= threshold):
            out.append(RawBlock(start, end, raw, raw, False))
        i = b + 1
    return out


def _whole_message_block(text: str) -> RawBlock | None:
    """A message that contains no sentences at all and looks like code throughout."""
    stripped = text.strip("\r\n")
    body = stripped.strip()
    if not body:
        return None
    lines = [ln for ln in body.splitlines() if ln.strip()]
    scores = [line_codeness(ln) for ln in lines]
    if any(s is not None and s <= -1.0 for s in scores) or any(is_instruction_header(ln) for ln in lines):
        return None
    codey = sum(1 for s in scores if s is not None and s >= 2.0)
    conf = detect_language(body).confidence
    if conf >= 0.45 or (len(lines) >= 2 and codey * 2 >= len(lines)):
        start = text.find(body)
        return RawBlock(start, start + len(body), body, body, False)
    return None


def _inline_spans(text: str, taken: list[tuple[int, int]]) -> list[RawBlock]:
    out: list[RawBlock] = []
    for m in _INLINE_RX.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        code = m.group(1)
        if not re.search(r"[()=<>{}\[\]:;.$+*/\\-]", code) or " " not in code and "(" not in code and "=" not in code:
            continue
        if detect_language(code).confidence >= 0.5:
            out.append(RawBlock(m.start(), m.end(), code, m.group(0), False, True, "", "", True))
    return out[:MAX_BLOCKS]


def extract(text: str) -> Extraction:
    """Find every code block in ``text`` (fenced first, then unfenced regions, then inline spans)."""
    lines = _split_lines(text)
    blocks, consumed = _fenced_blocks(text, lines)
    unfenced = _unfenced_regions(text, lines, consumed)
    if not blocks and not unfenced:
        whole = _whole_message_block(text)
        if whole is not None:
            unfenced = [whole]
    blocks = sorted(blocks + unfenced, key=lambda b: b.start)[:MAX_BLOCKS]
    if not blocks:
        blocks = _inline_spans(text, [])
    parts: list[str] = []
    pos = 0
    for b in blocks:
        parts.append(text[pos:b.start])
        parts.append(b.source if b.inline else " ")
        pos = b.end
    parts.append(text[pos:])
    return Extraction(tuple(blocks), "".join(parts))
