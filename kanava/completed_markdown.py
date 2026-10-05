"""Deliberately bounded Markdown extraction; unsupported syntax fails closed."""

import re
from urllib.parse import urlsplit

from .contracts import Diagnostic
from .errors import KanavaError


def reject(path, message, code="COMPLETED_UNSUPPORTED"):
    raise KanavaError(code, message, diagnostics=[Diagnostic(code=code, path=path, message=message)])


def paired(text, path, *, source):
    front = re.match(r"\A---\n(.*?)\n---\n\n", text, re.S)
    if not front:
        reject(path, "Expected LF paired-text/2 front matter; wrappers are unsupported.")
    meta = {}
    for line in front[1].splitlines():
        key, sep, value = line.partition(": ")
        if not sep or key in meta:
            reject(path, "Invalid or duplicate front-matter field.")
        meta[key] = value
    required = (
        {"schema", "text-id", "language", "edition"}
        if source
        else {"schema", "text-id", "language", "source-edition", "translation-edition"}
    )
    if any(not meta.get(key) for key in required):
        reject(path, "Missing required edition or work identity.", "COMPLETED_IDENTITY")
    if meta.get("schema") != "paired-text/2" or meta.get("language") != ("bo" if source else "en"):
        reject(path, "Only paired-text/2 Tibetan to English is supported.")
    matches = list(re.finditer(r"^<!-- pair: (.*?) -->\n", text, re.M))
    if not matches or text[front.end() : matches[0].start()]:
        reject(path, "Content outside pair containers is unsupported (including DTG wrappers).")
    result = []
    for i, match in enumerate(matches):
        attrs = {}
        for part in ("pair: " + match[1]).split(" | "):
            key, sep, value = part.partition(": ")
            if not sep or key in attrs:
                reject(path, "Invalid or duplicate pair attribute.")
            attrs[key] = value
        if set(attrs) - ({"pair", "golden", "role", "format", "supplement"} if source else {"pair"}):
            reject(path, "Unknown pair attributes are unsupported.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", attrs["pair"]):
            reject(path, "Invalid stable pair ID.")
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        container = text[match.end() : end]
        # paired-text/2 separates containers by blank lines, not payload whitespace.
        payload = container.strip("\n")
        if not payload or "<!--" in payload or "\r" in payload:
            reject(path, "Empty, nested, or non-LF pair container.")
        result.append(
            {
                "id": attrs.pop("pair"),
                **attrs,
                "markdown": payload,
                "container_start": match.end(),
                "container_end": end,
            }
        )
    ids = [p["id"] for p in result]
    if len(ids) != len(set(ids)):
        reject(path, "Duplicate pair IDs.", "COMPLETED_IDS")
    return meta, result


def inline(markdown, path, note_ids=(), note_document=""):
    """Literal lines, emphasis, web links and stable note calls; no implicit rewrite."""
    if (
        re.search(r"(?m)^(?:#{1,6} |>|[-+] |\d+\. |```|~~~|\[\^\w+\]:)", markdown)
        or "<" in markdown
        or "![" in markdown
        or re.search(r"&(?:[A-Za-z]+|#(?:\d+|x[0-9A-Fa-f]+));", markdown)
    ):
        reject(path, "Block Markdown, HTML, images and footnote definitions need an explicit adapter.")
    text, marks, calls = "", [], []
    i = 0
    while i < len(markdown):
        rest = markdown[i:]
        if rest.startswith("_") and (i == 0 or not markdown[i - 1].isalnum()):
            reject(path, "Underscore emphasis requires an explicit adapter; use supported asterisk marks.")
        link = re.match(r"\[([^\]\n]+)\]\(([^)\n]+)\)", rest)
        foot = re.match(r"\[\^([^\]\n]+)\]", rest)
        if link or foot:
            label = link[1] if link else foot[1]
            if link and ("(" in link[2] or any(c in label for c in "*`[")):
                reject(path, "Nested link markup and parenthesized destinations are unsupported.")
            if label in note_ids:
                if link and link[2] != note_document + "#" + label.lower():
                    reject(path, "A note call points to an unexpected document.")
                calls.append({"note_id": label, "offset": len(text)})
            elif foot:
                reject(path, "Missing note definition.", "COMPLETED_NOTES")
            else:
                if urlsplit(link[2]).scheme not in {"http", "https", "mailto"}:
                    reject(path, "Unmapped local links are unsupported.")
                start = len(text)
                text += label
                marks.append({"start": start, "end": len(text), "kind": "link", "href": link[2]})
            i += len((link or foot)[0])
            continue
        if rest.startswith("**") or rest.startswith("*"):
            delimiter = "**" if rest.startswith("**") else "*"
            end = markdown.find(delimiter, i + len(delimiter))
            if end < 0:
                reject(path, "Unclosed emphasis.")
            value = markdown[i + len(delimiter) : end]
            if not value or "*" in value or "[" in value or "`" in value:
                reject(path, "Nested emphasis is unsupported.")
            start = len(text)
            text += value
            marks.append(
                {
                    "start": start,
                    "end": len(text),
                    "kind": "bold" if delimiter == "**" else "italic",
                    "href": None,
                }
            )
            i = end + len(delimiter)
            continue
        if rest.startswith(("[^", "`", "\\", "~~")):
            reject(path, "Unsupported Markdown syntax.")
        text += markdown[i]
        i += 1
    # Keep all payload whitespace. Note calls have zero width; their preceding spaces/newlines remain.
    return {"text": text, "marks": marks, "calls": calls}
