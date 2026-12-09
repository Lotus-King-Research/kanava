"""Bounded Lotsawa acquisition and a versioned, inspectable extraction boundary."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .contracts import Diagnostic
from .errors import fail
from .integrity import digest, is_separator, strict_text

MAX_IMPORT_BYTES = 32 * 1024 * 1024
EXTRACTOR_PROFILE = {
    "schema_version": 1,
    "name": "lotsawa-mdfile-v1",
    "selector": "#content .MDFile",
    "encoding": "strict-utf8",
    "block_separator": "\n\n",
    "br_separator": "\n",
    "inline_whitespace": "preserve",
    "notes": "separate; visible reference markers retained",
}


@dataclass
class Imported:
    text: str
    raw: bytes
    kind: str
    supplied_url: str | None = None
    final_url: str | None = None
    content_type: str = "text/plain; charset=utf-8"
    title: str = ""
    author: str = ""
    extraction: dict = field(default_factory=dict)
    notes: list[dict] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)


def pasted(text: str, kind: str = "paste") -> Imported:
    text = strict_text(text)
    if is_separator(text):
        fail("SOURCE_EMPTY", "The source contains no text to translate.")
    raw = text.encode()
    if len(raw) > MAX_IMPORT_BYTES:
        fail("IMPORT_TOO_LARGE", "The source exceeds the 32 MiB local import limit.")
    return Imported(
        text=text,
        raw=raw,
        kind=kind,
        extraction={"schema_version": 1, "kind": "identity", "source_sha256": digest(raw)},
    )


def lotsawa_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname in {"www.lotsawahouse.org", "lotsawahouse.org"}
            and parsed.port in {None, 443}
            and not parsed.username
            and not parsed.password
            and parsed.path.startswith("/bo/")
            and not parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        fail("IMPORT_URL_INVALID", "Use an HTTPS Tibetan-text URL from Lotsawa House (/bo/…).")
    return url


def extract_lotsawa(
    raw: bytes, supplied_url: str, final_url: str, content_type: str = "text/html; charset=utf-8"
) -> Imported:
    lotsawa_url(supplied_url)
    lotsawa_url(final_url)
    html = strict_text(raw)
    soup = BeautifulSoup(html, "html.parser")
    roots = soup.select(EXTRACTOR_PROFILE["selector"])
    if len(roots) != 1:
        fail(
            "IMPORT_EXTRACTION_AMBIGUOUS",
            "The Tibetan body could not be uniquely identified; paste the source instead.",
        )
    root = roots[0]
    notes = []
    for node in list(root.select('.footnotes, [role="doc-endnotes"], .footnote')):
        notes.append({"marker": node.get("id", ""), "text": node.get_text(), "html": str(node)})
        node.decompose()
    for node in root.select("script, style, nav, .backlinks, .footnote-backref"):
        node.decompose()

    def inline(node):
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return str(node)
        if isinstance(node, Tag):
            if node.name == "br":
                return "\n"
            return "".join(inline(child) for child in node.children)
        return ""

    blocks, texts, cursor = [], [], 0
    for node in root.children:
        if isinstance(node, NavigableString) and not str(node).strip():
            continue  # Formatting whitespace outside block elements is defined by this extractor.
        text = inline(node)
        if not text:
            continue
        if texts:
            cursor += 2
        blocks.append(
            {
                "index": len(blocks),
                "tag": getattr(node, "name", None),
                "source_start": cursor,
                "source_end": cursor + len(text),
                "text_sha256": digest(text),
                "html": str(node),
            }
        )
        texts.append(text)
        cursor += len(text)
    text = "\n\n".join(texts)
    if is_separator(text) or not any('\u0f00' <= c <= '\u0fff' for c in text):
        fail("SOURCE_EMPTY", "The selected page contains no identifiable Tibetan source.")
    title = soup.select_one("#content > h1")
    author = soup.select_one(".rightcol .caption")
    return Imported(
        text=text,
        raw=raw,
        kind="lotsawa",
        supplied_url=supplied_url,
        final_url=final_url,
        content_type=content_type,
        title=title.get_text() if title else "",
        author=author.get_text() if author else "",
        extraction={
            "schema_version": 1,
            "selector": EXTRACTOR_PROFILE["selector"],
            "blocks": blocks,
            "source_sha256": digest(text),
        },
        notes=notes,
    )


def fetch_lotsawa(url: str, client: httpx.Client | None = None) -> Imported:
    supplied = lotsawa_url(url)
    owned = client is None
    client = client or httpx.Client(
        timeout=httpx.Timeout(30, connect=10),
        follow_redirects=False,
        headers={"User-Agent": "Kanava/0.1 local text importer"},
    )
    try:
        for _ in range(6):
            lotsawa_url(url)
            with client.stream("GET", url, follow_redirects=False) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        fail("IMPORT_FAILED", "The source returned a redirect without a destination.")
                    url = lotsawa_url(urljoin(url, location))
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                if "text/html" not in content_type.lower():
                    fail("IMPORT_FAILED", "The source URL did not return an HTML page.")
                pieces, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_IMPORT_BYTES:
                        fail("IMPORT_TOO_LARGE", "The source page exceeds the 32 MiB import limit.")
                    pieces.append(chunk)
                return extract_lotsawa(b"".join(pieces), supplied, str(response.url), content_type)
        fail("IMPORT_FAILED", "The source redirected too many times.")
    except httpx.HTTPError as exc:
        fail("IMPORT_RETRIEVAL_FAILED", f"Lotsawa House retrieval failed: {type(exc).__name__}.", 502)
    finally:
        if owned:
            client.close()
