"""Bounded acquisition and extent checks for Golden Edition witnesses."""

from __future__ import annotations

import io
import json
import re
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from pydantic import Field, model_validator

from .contracts import Identity, Model
from .errors import fail
from .golden_collation import SYLLABLE
from .integrity import digest, strict_text

MAX_TEXT = 2_000_000
MAX_PDF = 24 * 1024 * 1024
HOSTS = {
    "purl.bdrc.io",
    "library.bdrc.io",
    "ldspdi.bdrc.io",
    "www.bdrc.io",
    "bodhicitta.tsadra.org",
    "dnz.tsadra.org",
    "rywikitexts.tsadra.org",
    "ndllib.org",
    "buddha-archive.org",
}
WORK_ID = re.compile(r"(?:bdr:)?(WA[A-Z0-9]+)\Z")
RESOURCE = "https://purl.bdrc.io/resource/"
PAGE_LABEL = re.compile(r"༼[༠-༩0-9]+༽")
REDIRECTS = {301, 302, 303, 307, 308}


class WitnessInput(Model):
    witness_id: Identity
    name: str = Field(min_length=1, max_length=240)
    source_url: str = Field(default="", max_length=1500)
    facsimile_url: str = Field(default="", max_length=1500)
    locator: str = Field(default="", max_length=400)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    begins_at: str = Field(default="", max_length=400)
    ends_at: str = Field(default="", max_length=400)
    include: bool = True
    extract: bool = False

    @model_validator(mode="after")
    def source(self):
        for url in (self.source_url, self.facsimile_url):
            if url:
                public_url(url)
        if self.extract and not (self.facsimile_url or self.source_url):
            raise ValueError("PDF extraction needs a facsimile URL.")
        if (
            self.include
            and self.text is None
            and not self.source_url
            and not (self.extract and self.facsimile_url)
        ):
            raise ValueError(
                "An included witness needs Unicode text, an e-text URL, or a facsimile selected for "
                "extraction."
            )
        return self


def public_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname in HOSTS
            and parts.port in {443, None}
            and not (parts.username or parts.password)
        ):
            return url
    except ValueError:
        pass
    fail("WITNESS_URL", "Use an HTTPS source at a supported public archive, or paste its Tibetan Unicode.")


def fetch(url: str, *, limit=MAX_TEXT * 4) -> tuple[bytes, str, str]:
    with httpx.Client(timeout=httpx.Timeout(20.0, connect=6.0), trust_env=False) as client:
        for _ in range(5):
            public_url(url)
            try:
                with client.stream("GET", url, headers={"User-Agent": "Kanava Golden Edition"}) as response:
                    if response.status_code in REDIRECTS and response.headers.get("location"):
                        url = urljoin(url, response.headers["location"])
                        continue
                    if response.status_code == 429:
                        fail(
                            "WITNESS_RATE_LIMIT", "The archive limited requests. Retry this step later.", 429
                        )
                    response.raise_for_status()
                    data = bytearray()
                    for block in response.iter_bytes():
                        data.extend(block)
                        if len(data) > limit:
                            fail("WITNESS_SIZE", "The source exceeds the Golden Edition acquisition limit.")
                    return bytes(data), response.headers.get("content-type", ""), str(response.url)
            except httpx.HTTPError as error:
                fail(
                    "WITNESS_RETRIEVAL",
                    f"The archive could not deliver the source ({type(error).__name__}).",
                    502,
                )
    fail("WITNESS_RETRIEVAL", "The source redirected too many times.", 502)


def pdf_text(raw: bytes) -> tuple[str, list[dict]]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        document = PdfReader(io.BytesIO(raw))
        if document.is_encrypted or len(document.pages) > 400:
            fail("WITNESS_PDF", "Provide a readable PDF with at most 400 pages.")
        pieces, pages, cursor = [], [], 0
        for number, page in enumerate(document.pages, 1):
            content = (page.extract_text() or "").strip()
            if content:
                pieces.append(content)
                pages.append({"page": number, "start": cursor, "end": cursor + len(content)})
                cursor += len(content) + 2
                if cursor > MAX_TEXT:
                    fail("WITNESS_SIZE", "The extracted PDF text exceeds the Golden Edition limit.")
    except (PdfReadError, ValueError, RecursionError):
        fail("WITNESS_PDF", "The PDF text layer could not be read.")
    if not pieces:
        fail("WITNESS_PDF", "Supply a page-checked Unicode transcription for this image-only facsimile.")
    return "\n\n".join(pieces), pages


def acquire(witness: WitnessInput) -> tuple[bytes, str, str, str, list]:
    if witness.extract:
        raw, _, url = fetch(witness.facsimile_url or witness.source_url, limit=MAX_PDF)
        if not raw.startswith(b"%PDF-"):
            fail("WITNESS_PDF", "Choose a PDF facsimile for text-layer extraction.")
        text, pages = pdf_text(raw)
        return raw, "application/pdf", url, text, pages
    if witness.text is not None:
        text = strict_text(witness.text)
        return text.encode(), "text/plain; charset=utf-8", witness.source_url, text, []
    raw, media, url = fetch(witness.source_url)
    if raw.startswith(b"%PDF-"):
        fail("WITNESS_PDF", "Select Unicode extraction to use this PDF as a text witness.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        fail("WITNESS_UNICODE", "The source does not decode as UTF-8.")
    if "html" in media:
        soup = BeautifulSoup(text, "html.parser")
        blocks = soup.select("section.tei-div p.tei-p") or soup.select(".mw-parser-output")
        if not blocks:
            fail(
                "WITNESS_HTML",
                "This page has no supported text container. Paste the Tibetan text from the source.",
            )
        text = "\n\n".join(block.get_text(" ", strip=True) for block in blocks)
    return raw, media or "text/plain", url, text, []


def verify_text(text: str, witness: WitnessInput, pages: list) -> tuple[str, dict]:
    text = strict_text(text)
    start, end = 0, len(text)
    for marker, boundary in ((witness.begins_at, "opening"), (witness.ends_at, "closing")):
        if not marker:
            continue
        position = text.find(marker, start)
        if position < 0 or text.find(marker, position + 1) >= 0:
            fail("WITNESS_EXTENT", f"{witness.name} needs a unique exact {boundary} reading.")
        if boundary == "opening":
            start = position
        else:
            end = position + len(marker)
    selected = text[start:end]
    if (
        not SYLLABLE.search(selected)
        or "\ufffd" in selected
        or any(0xE000 <= ord(c) <= 0xF8FF for c in selected)
    ):
        fail("WITNESS_UNICODE", f"{witness.name} needs a clean Tibetan Unicode transcription.")
    if len(selected) > MAX_TEXT:
        fail("WITNESS_SIZE", f"{witness.name} exceeds the Golden Edition text limit.")
    locators = [
        {"start": max(0, p["start"] - start), "locator": f"PDF page {p['page']}"}
        for p in pages
        if p["end"] > start and p["start"] < end
    ]
    labels = list(PAGE_LABEL.finditer(selected))
    locators.extend(
        {
            "start": match.start(),
            "locator": "p. " + match[0][1:-1].translate(str.maketrans("༠༡༢༣༤༥༦༧༨༩", "0123456789")),
        }
        for match in labels
    )
    # Retain exact source bytes. Only explicit page labels are excluded from the working text.
    for index, locator in enumerate(locators):
        locator["start"] -= sum(len(m[0]) for m in labels if m.start() < locators[index]["start"])
    selected = PAGE_LABEL.sub("", selected)
    return selected, {
        "source_sha256": digest(selected),
        "start": start,
        "end": end,
        "locators": sorted(locators, key=lambda x: x["start"]),
    }


def _resources(resource_id):
    raw, _, _ = fetch(RESOURCE + resource_id + ".jsonld")
    doc = json.loads(raw)
    nodes = doc.get("@graph", [doc])
    return {node.get("@id", "").removeprefix("bdr:"): node for node in nodes}


def _linked(value):
    return [
        item["@id"].removeprefix("bdr:")
        for item in (value if isinstance(value, list) else [value])
        if isinstance(item, dict) and re.fullmatch(r"bdr:[A-Z0-9_]+", item.get("@id", ""))
    ]


def _literal(value):
    if isinstance(value, list):
        return _literal(value[0]) if value else ""
    return value.get("@value", "") if isinstance(value, dict) else value or ""


def _scan_volumes(scan_id):
    raw, _, _ = fetch("https://ldspdi.bdrc.io/query/graph/IIIFPres_imageInstanceGraph?R_RES=bdr:" + scan_id)
    nodes = json.loads(raw)["@graph"]
    return {
        str(node["volumeNumber"]): node["id"].removeprefix("bdr:")
        for node in nodes
        if re.fullmatch(r"bdr:I[A-Z0-9]+", node.get("id", "")) and "volumeNumber" in node
    }


def discover(work: str) -> list[WitnessInput]:
    """Resolve BDRC work instances and the e-text corresponding to each scoped scan."""
    match = WORK_ID.fullmatch(work.strip())
    if not match:
        fail("WITNESS_WORK", "Enter a BDRC work ID beginning with WA, or supply identified witnesses.")
    work_id = match[1]
    authority = _resources(work_id).get(work_id, {})
    instances = _linked(authority.get("workHasInstance"))[:12]
    if not instances:
        fail("WITNESS_WORK", "No version records were found for this BDRC work.")
    results, scan_cache = [], {}
    for instance in instances:
        if not instance.startswith("MW"):
            continue
        nodes = _resources(instance)
        record = nodes.get(instance, {})
        locations = _linked(record.get("contentLocation"))
        location = nodes.get(locations[0], {}) if locations else {}
        scans = _linked(location.get("contentLocationInstance"))
        source_url = ""
        if scans and (ordinal := _literal(location.get("contentLocationVolume"))):
            scan = scans[0]
            if scan not in scan_cache:
                scan_cache[scan] = _scan_volumes(scan)
            group = scan_cache[scan].get(str(ordinal))
            if group:
                source_url = RESOURCE + f"UT{instance}_{group}.txt"
        label = _literal(record.get("skos:prefLabel"))
        if source_url or scans:
            results.append(
                WitnessInput(
                    witness_id=instance,
                    name=f"{instance} · {label}".rstrip(" ·")[:240],
                    source_url=source_url,
                    facsimile_url="https://library.bdrc.io/show/bdr:" + instance,
                    locator=_literal(record.get("contentLocationStatement"))[:400],
                    include=bool(source_url),
                )
            )
    return results
