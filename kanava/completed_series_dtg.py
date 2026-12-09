"""DTG's generated relationship paragraphs are annotations, never translated prose."""

import json
import re

from .completed_series_markdown import need, prose
from .integrity import digest, strict_text

REVIEW_PATH = "translations/2026-10-01-golden-aligned/REVIEW.md"
REVIEW_HREF = "../" + REVIEW_PATH + "#"
LEGACY_HREF = "../translations/2026-10-01-golden-aligned/LEGACY-NOTES.md#"
LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")
SCAFFOLD = re.compile(r"\n\n(Earlier notes|Review note): ([^\n]+)")
ANCHOR = re.compile(r'^<a id="([A-Za-z0-9-]+)"></a>\n', re.M)
FENCED_JSON = re.compile(r"(?m)^```json\n(.*?)\n```\n?", re.S)
COMMENT = re.compile(r"<!--[^<>]*-->")


def review_id(anchor):
    return "DTG-REVIEW-" + anchor


def split_relationships(container):
    markdown = container["markdown"]
    matches = list(SCAFFOLD.finditer(markdown))
    if not matches:
        return markdown, []
    cursor = matches[0].start()
    relationships = []
    for match in matches:
        need(match.start() == cursor, container["id"], "Unexpected text appears between the DTG note links.")
        links = list(LINK.finditer(match[2]))
        residue = LINK.sub("", match[2])
        need(
            links and re.fullmatch(r"[ ,.]*", residue),
            container["id"],
            "The DTG note links use an unrecognized format.",
        )
        for link in links:
            label, href = link.groups()
            prefix = LEGACY_HREF if match[1] == "Earlier notes" else REVIEW_HREF
            need(
                href.startswith(prefix),
                container["id"],
                "The link points outside its original note document.",
            )
            anchor = href[len(prefix) :]
            if match[1] == "Earlier notes":
                need(
                    label.lower() == anchor,
                    container["id"],
                    "The earlier note link does not match its anchor.",
                )
                ident = label
            else:
                need(re.fullmatch(r"[a-z0-9-]+", anchor), container["id"], "Invalid review section anchor.")
                ident = review_id(anchor)
            start = container["container_start"] + match.start(2) + link.start()
            relationships.append(
                {
                    "note_id": ident,
                    "href": href,
                    "label": label,
                    "anchor": anchor,
                    "kind": "earlier-note" if match[1] == "Earlier notes" else "review-section",
                    "path": container["path"],
                    "slice_start": start,
                    "slice_end": start + len(link[0]),
                    "markdown": link[0],
                }
            )
        cursor = match.end()
    need(cursor == len(markdown), container["id"], "Translated text appears after the DTG note links.")
    return markdown[: matches[0].start()], relationships


def target_projection(container, note_ids, spec):
    markdown, relationships = split_relationships(container)
    native = prose(
        markdown, container["path"], note_ids=note_ids, repo=spec["repo"], revision=spec["revision"]
    )
    for relationship in relationships:
        need(
            relationship["note_id"] in note_ids,
            container["id"],
            "A linked note is missing.",
            "COMPLETED_NOTES",
        )
        native["calls"].append({**relationship, "offset": len(native["text"])})
    return native


def review_annotations(files, source, target, field_prose):
    document = strict_text(files[REVIEW_PATH])
    anchors = list(ANCHOR.finditer(document))
    sections = {}
    for index, match in enumerate(anchors):
        need(match[1] not in sections, REVIEW_PATH, "Duplicate review section anchor.")
        stop = anchors[index + 1].start() if index + 1 < len(anchors) else len(document)
        sections[match[1]] = {
            "path": REVIEW_PATH,
            "anchor": match[1],
            "markdown": document[match.start() : stop],
            "slice_start": match.start(),
            "slice_end": stop,
            "document_sha256": digest(files[REVIEW_PATH]),
        }
    sites = {}
    for pair in target:
        for relation in split_relationships(pair)[1]:
            if relation["kind"] == "review-section":
                sites.setdefault(relation["anchor"], []).append({"pair_id": pair["id"], **relation})
    need(
        sum(map(len, sites.values())) == 21 and len(sites) == 15,
        REVIEW_PATH,
        "Current review-link inventory changed.",
    )
    notes = []
    source_members = {p["id"]: p["golden"].split() for p in source}
    for anchor, calls in sites.items():
        need(anchor in sections, REVIEW_PATH, "Linked review section is missing.", "COMPLETED_NOTES")
        original = {**sections[anchor], "call_sites": calls}
        embedded = []

        def readable_record(match, embedded=embedded, original=original):
            record = json.loads(match[1])
            embedded.append(
                {
                    "markdown": match[0],
                    "record": record,
                    "slice_start": original["slice_start"] + match.start(),
                    "slice_end": original["slice_start"] + match.end(),
                }
            )
            return field_prose(record) + "\n"

        # Keep authored machine evidence as readable fields, with its original fence/slice retained.
        markdown = FENCED_JSON.sub(readable_record, original["markdown"])
        original["embedded_json"] = embedded
        markdown = COMMENT.sub("", markdown)
        pairs = list(dict.fromkeys(c["pair_id"] for c in calls))
        notes.append(
            {
                "id": review_id(anchor),
                "pairs": pairs,
                "golden_objects": list(dict.fromkeys(g for p in pairs for g in source_members[p])),
                "category": "current-review-section",
                "original": original,
                "_markdown": markdown,
                "_path": REVIEW_PATH,
            }
        )
    return notes
