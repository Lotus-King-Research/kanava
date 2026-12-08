"""Lossless book framing and bounded native prose projection (no source normalization)."""

from __future__ import annotations

import html
import posixpath
import re
from urllib.parse import urlsplit

from .completed_markdown import reject

MARKER = re.compile(r"^<!-- pair: ([A-Za-z0-9-]+)(.*?) -->", re.M)
FOOTNOTE = re.compile(r"^\[\^([A-Za-z0-9-]+)\]:[ \t]*(.*)$", re.M)
IMAGE = re.compile(
    r"(?:https?://[^\s<>\]\)`\"']+|(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)\.(?:png|jpg|jpeg|webp)", re.I
)


def need(condition, path, message, code="COMPLETED_MAPPING"):
    if not condition:
        reject(path, message, code)


def frontmatter(text, path):
    match = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    need(match, path, "Missing LF front matter.")
    meta = {}
    for line in match[1].splitlines():
        key, sep, value = line.partition(": ")
        need(sep and key not in meta, path, "Malformed/duplicate front matter.")
        meta[key] = value
    need(meta.get("schema") == "paired-text/2", path, "Unsupported source grammar.")
    return meta, match.end()


def definitions(text, path, start=0):
    matches = list(FOOTNOTE.finditer(text, start))
    result = {}
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        raw = text[match.start() : end].rstrip("\n")
        lines = raw.split("\n")
        need(
            all(not line.strip() or line.startswith("    ") for line in lines[1:]),
            path,
            "Unframed footnote continuation.",
        )
        body = match[2] + (
            "\n" + "\n".join(line[4:] if line.startswith("    ") else line for line in lines[1:])
            if len(lines) > 1
            else ""
        )
        need(match[1] not in result, path, "Duplicate note identity.", "COMPLETED_NOTES")
        result[match[1]] = {
            "path": path,
            "markdown": body,
            "raw": raw,
            "slice_start": match.start(),
            "slice_end": match.start() + len(raw),
        }
    return result


def containers(text, path, adapter, *, source=False):
    meta, body_start = frontmatter(text, path)
    need(meta.get("language") == ("bo" if source else "en"), path, "Wrong language.")
    notes = {}
    boundary = len(text)
    if adapter == "pearls-v1" and "<!-- endnotes -->" in text:
        need(not source and text.count("<!-- endnotes -->") == 1, path, "Invalid endnotes boundary.")
        boundary = text.index("<!-- endnotes -->")
        notes = definitions(text, path, boundary)
    if adapter == "root-v1" and not source:
        boundary = text.index("## Golden-source footnotes and endnotes\n")
        notes = definitions(text, path, boundary)
    matches = list(MARKER.finditer(text, body_start, boundary))
    need(matches, path, "Missing pairs.")
    pairs, cursor = [], body_start
    for i, match in enumerate(matches):
        attrs = {}
        for piece in match[2].split(" | ")[1:]:
            key, sep, value = piece.partition(": ")
            need(sep and key not in attrs, path, "Duplicate/malformed pair attribute.")
            attrs[key] = value
        expected = (
            {"golden", "roles", "part", "format"} if adapter == "root-v1" else {"golden", "role", "format"}
        )
        need(set(attrs) == (expected if source else set()), path, "Wrong pair attributes.")
        wrapper = text[cursor : match.start()] if adapter == "root-v1" else ""
        heading = None
        if adapter == "root-v1":
            end = text.find("\n<!-- /pair -->", match.end(), boundary)
            need(end >= 0 and text[match.end() :].startswith("\n"), path, "Unclosed pair.")
            start = match.end() + 1
            cursor = end + len("\n<!-- /pair -->")
            need(
                not re.search(
                    r"<!--|[^\s]",
                    re.sub(r'<a id="' + match[1].lower() + r'"></a>|^#{1,2} [^\n]+', "", wrapper, flags=re.M),
                ),
                path,
                "Unexpected wrapper content.",
            )
            headings = re.findall(r"^## ([^\n]+)", wrapper, re.M)
            heading = headings[-1] if headings else None
        else:
            need(i or not text[body_start : match.start()].strip(), path, "Unpaired prefix.")
            stop = matches[i + 1].start() if i + 1 < len(matches) else boundary
            raw = text[match.end() : stop]
            if adapter == "pearls-v1":
                trailing = "\n\n" if i + 1 < len(matches) or boundary < len(text) else "\n"
                need(raw.startswith("\n\n") and raw.endswith(trailing), path, "MTP pair framing changed.")
                start, end = match.end() + 2, stop - len(trailing)
            else:
                # BMD's published grammar strips only framing LFs, never spaces.
                start = match.end() + len(raw) - len(raw.lstrip("\n"))
                end = stop - len(raw) + len(raw.rstrip("\n"))
        payload = text[start:end]
        need("<!--" not in payload, path, "Nested container.")
        pairs.append(
            {
                "id": match[1],
                **attrs,
                "markdown": payload,
                "path": path,
                "container_start": start,
                "container_end": end,
                "wrapper": wrapper,
                "heading": heading,
            }
        )
    need(len({p["id"] for p in pairs}) == len(pairs), path, "Duplicate pair IDs.", "COMPLETED_IDS")
    if adapter == "root-v1":
        need(not text[cursor:boundary].strip(), path, "Unpaired trailing content.")
    return meta, pairs, notes


def image_path(link, base, repo):
    """Map a cited image to its original repository blob, including GitHub reader links."""
    link = link.split("#", 1)[0]
    parsed = urlsplit(link)
    if parsed.scheme:
        prefix = f"/Lotus-King-Translation/{repo}/"
        need(
            parsed.netloc in {"github.com", "raw.githubusercontent.com"} and parsed.path.startswith(prefix),
            base,
            "The image has no pinned path in the local repository.",
            "COMPLETED_MISSING",
        )
        rest = parsed.path[len(prefix) :]
        roots = re.search(r"(?:^|/)(evidence/|editions/|diplomatic/|translations/|source/)", rest)
        need(roots, base, "Unknown repository image URL.")
        return rest[roots.start() :].lstrip("/")
    if link.startswith(("diplomatic/", "editions/", "translations/", "source/")):
        return link
    if link.startswith("evidence/"):
        return "diplomatic/" + link if repo == "Dra-Thal-Gyur" else link
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), link))


def image_references(value, base, repo):
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            # A IIIF canvas identifier is provenance; its retained local path is the asset.
            if key not in {"canvas", "source_url"}:
                found.update(image_references(item, base, repo))
    elif isinstance(value, list):
        for item in value:
            found.update(image_references(item, base, repo))
    elif isinstance(value, str):
        for match in IMAGE.finditer(value):
            found.add(image_path(match[0], base, repo))
    return found


def prose(markdown, path, *, note_ids=(), repo="", revision="", note_calls=True):
    """Render the bounded authored syntax into native text/marks and zero-width calls.

    Code spans retain their exact literal value; native notes have no code mark.
    Local documentation links use the pinned source revision; images are attachments.
    """
    # The imported original retains HTML container syntax and all exact slices.
    markdown = re.sub(r'<a id="[^"]+"></a>', "", markdown)
    markdown = re.sub(r"</?(?:details|summary)>", "", markdown)
    markdown = re.sub(r"(?m)^ {0,3}#{1,6} (.+)$", r"**\1**", markdown)
    markdown = re.sub(r"(?m)^\s*> ?", "", markdown)
    markdown = re.sub(r"(?m)^ {0,3}[-+] ", "• ", markdown)
    result = {"text": "", "marks": [], "calls": []}

    def append(value):
        result["text"] += value

    def render(s):
        i = 0
        while i < len(s):
            rest = s[i:]
            foot = re.match(r"\[\^([^\]\n]+)\]", rest)
            link = re.match(r"(!?)\[([^\]\n]*)\]\(([^\n]+?)\)", rest)
            if foot:
                nid = foot[1]
                need(nid in note_ids, path, "Missing note: " + nid, "COMPLETED_NOTES")
                if note_calls:
                    result["calls"].append(
                        {"note_id": nid, "offset": len(result["text"]), "markdown_offset": i}
                    )
                else:
                    append(nid)
                i += len(foot[0])
                continue
            if link:
                image, label, href = link.groups()
                if label in note_ids and note_calls:
                    need(href.split("#")[-1].lower() == label.lower(), path, "Wrong note destination.")
                    result["calls"].append({"note_id": label, "offset": len(result["text"]), "href": href})
                else:
                    start = len(result["text"])
                    render(label)
                    if not image and not re.search(r"\.(png|jpe?g|webp)(?:#.*)?$", href, re.I):
                        scheme = urlsplit(href).scheme
                        need(scheme in {"", "http", "https", "mailto"}, path, "Unsafe link.")
                        if not scheme:
                            target = (
                                posixpath.normpath(posixpath.join(posixpath.dirname(path), href))
                                if not href.startswith("#")
                                else path + href
                            )
                            need(not target.startswith("../"), path, "Link escapes package.")
                            href = (
                                f"https://github.com/Lotus-King-Translation/{repo}/blob/{revision}/{target}"
                            )
                        if len(result["text"]) > start:
                            result["marks"].append(
                                {"start": start, "end": len(result["text"]), "kind": "link", "href": href}
                            )
                i += len(link[0])
                continue
            if rest.startswith("`"):
                delimiter = re.match(r"`+", rest)[0]
                end = s.find(delimiter, i + len(delimiter))
                need(end >= 0, path, "Unclosed code span.")
                append(s[i + len(delimiter) : end])
                i = end + len(delimiter)
                continue
            delimiter = (
                "**"
                if rest.startswith("**")
                else "*"
                if rest.startswith("*")
                else "_"
                if rest.startswith("_") and (i == 0 or not s[i - 1].isalnum())
                else None
            )
            if delimiter:
                end = s.find(delimiter, i + len(delimiter))
                need(end > i + len(delimiter), path, "Unclosed emphasis.")
                start = len(result["text"])
                render(s[i + len(delimiter) : end])
                result["marks"].append(
                    {
                        "start": start,
                        "end": len(result["text"]),
                        "kind": "bold" if delimiter == "**" else "italic",
                        "href": None,
                    }
                )
                i = end + len(delimiter)
                continue
            if rest.startswith("\\") and len(rest) > 1 and rest[1] in r"\`*_{}[]()#+-.!>":
                append(rest[1])
                i += 2
                continue
            entity = re.match(r"&(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);", rest)
            if entity:
                append(html.unescape(entity[0]))
                i += len(entity[0])
                continue
            need(not re.match(r"</?[A-Za-z][^>]*>", rest), path, "Unsupported HTML.")
            append(s[i])
            i += 1

    render(markdown)
    return result
