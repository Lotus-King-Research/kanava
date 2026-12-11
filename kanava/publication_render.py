"""Readable exports from frozen publication documents, with no live library lookups."""

from __future__ import annotations

import base64
import html
import io
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

from .appearance import REGISTRY, current
from .contracts import Mark, PublicationDocument
from .publication_content import (
    component_language,
    components,
    draft_status,
    joins,
    note_label,
    note_numbers,
    note_text,
    notes_by_segment,
    object_identity,
    part_count,
)
from .source_content import image_media

VERSION = "kanava-publication-2"
SOURCE_AT_IMPORT = Path(__file__).read_bytes()
FONT_FAMILIES = {
    "NotoSerifTibetan.ttf": ("Noto Serif Tibetan", "normal", "100 900"),
    "Lora.ttf": ("Lora", "normal", "400 700"),
    "Lora-Italic.ttf": ("Lora", "italic", "400 700"),
    "EBGaramond.ttf": ("EB Garamond", "normal", "400 800"),
    "EBGaramond-Italic.ttf": ("EB Garamond", "italic", "400 800"),
}
# Each kind of text names its face and weight; a publication carries the faces these name.
FONT_ROLES = [
    ("bo-family", "bo-weight"),
    ("target-family", "target-weight"),
    ("phonetic-family", "phonetic-weight"),
    ("heading-family", "heading-weight"),
    ("rubric-family", "rubric-weight"),
]


def marked_html(text, marks, *, escape=html.escape):
    # Sweep exact scalar boundaries. Overlapping marks produce valid nested fragments, never fuzzy matching.
    boundaries = sorted({0, len(text), *(n for m in marks for n in [m.start, m.end])})
    values = []
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        fragment = escape(text[start:end])
        active = sorted(
            (m for m in marks if m.start <= start and m.end >= end), key=lambda m: (m.kind, m.href or "")
        )
        for mark in active:
            tag = {
                "bold": "strong",
                "italic": "em",
                "underline": "u",
                "superscript": "sup",
                "subscript": "sub",
            }.get(mark.kind)
            if tag:
                fragment = f"<{tag}>{fragment}</{tag}>"
            elif (
                mark.kind == "link"
                and mark.href
                and urlsplit(mark.href).scheme.lower() in {"http", "https", "mailto"}
            ):
                fragment = f'<a href="{html.escape(mark.href, quote=True)}" rel="noreferrer">{fragment}</a>'
        values.append(fragment)
    return "".join(values)


@lru_cache(maxsize=32)
def static_font(content, weight):
    font = TTFont(io.BytesIO(content), recalcTimestamp=False)
    if "fvar" in font:
        instantiateVariableFont(font, {"wght": weight}, inplace=True)
    result = io.BytesIO()
    font.save(result)
    return result.getvalue()


# Publish's live preview follows a typography control as it moves: the page sets these same custom properties
# on the document, and each kind of text glides to its new size and spacing. Only what a rule sizes itself
# glides, so text that inherits (a bold run, a list item) keeps step with its line instead of trailing it;
# letter and word spacing are in ems and follow the size frame by frame. The page holds the passage being read
# in place, so the browser's own scroll anchoring stands down.
LIVE = """
html,body{overflow-anchor:none}
article,.unit,.unit>*,.title,.meta,.draft-status,.preview-note,.notes,.notes li,.note-calls,
.source-wrapper-heading,.source-object-identity,.provenance{transition:font-size .18s var(--glide),
line-height .18s var(--glide),font-weight .18s var(--glide),margin .18s var(--glide),
padding .18s var(--glide),max-width .18s var(--glide),color .18s var(--glide)}
html{--glide:cubic-bezier(.22,1,.36,1);transition:background-color .18s var(--glide),color .18s var(--glide)}
@media(prefers-reduced-motion:reduce){html,article,article *{transition:none!important}}
"""


def binding(parameter, value):
    """A registry value as its custom property holds it. The live preview writes the same text
    (publications.ts)."""
    if parameter.type == "number":
        return f"{value}{parameter.unit}"
    # A name, such as a font family, is quoted; a CSS keyword, such as a slant, is not.
    return '"' + value + '"' if parameter.type == "select" and not parameter.keyword else value


def stylesheet(style, fonts, document=None, *, workbench_fonts=False, for_pdf=False, live=False):
    values = current(style["values"])
    if for_pdf and document and document.print_friendly_pdf:
        values.update(background="#ffffff", foreground="#000000")
    css = []
    families = {values[font] for font, _ in FONT_ROLES} | {"Noto Serif Tibetan"}
    if live and workbench_fonts:
        # Served faces cost nothing until text uses them, so a change of face in the live preview needs no new
        # page.
        families = {family for family, _, _ in FONT_FAMILIES.values()}
    for name, (family, italic, weight_range) in FONT_FAMILIES.items():
        if family not in families:
            continue
        # Chromium's native variable-font renderer is shared by previews, HTML
        # and PDF. Retain the exact pinned font bytes instead of instantiating
        # every weight in Python on the latency-sensitive preview path.
        # Word still receives static, weight-aliased faces through docx_fonts.
        if workbench_fonts:
            src = f'url("/fonts/{name}") format("truetype")'
            if name == 'NotoSerifTibetan.ttf':
                src = 'url("/fonts/NotoSerifTibetan.woff2") format("woff2"), ' + src
        else:
            src = (
                f'url(data:font/ttf;base64,{base64.b64encode(fonts[name]).decode("ascii")}) '
                'format("truetype")'
            )
        css.append(
            f'@font-face{{font-family:"{family}";font-style:{italic};font-weight:{weight_range};src:{src};font-display:block}}'
        )
    css.append(":root{" + ";".join(f"{p.css}:{binding(p, values[p.key])}" for p in REGISTRY) + "}")
    # A publication is set as the Reader sets the text (frontend/src/styles/tokens.css and workbench.css):
    # the same rhythm from the same controls, on the same 4 px grid, and the same type. The rhythm stays in
    # CSS, so Publish's live preview follows a control as it moves.
    # Each control moves the text all the way down; a space stops only where a Tibetan line meets another
    # line, at how far its letters reach past it (publication_content.reach): above a passage's
    # Tibetan, below it, and before a passage that follows one ending in Tibetan (data-layout).
    css.append(
        ":root{--bo-rise:round(up,max(0px,(1.14 - var(--bo-leading) / 2) * var(--bo-size)),1px);"
        "--bo-fall:round(up,max(0px,(0.906 - var(--bo-leading) / 2) * var(--bo-size)),1px);"
        "--reader-floor:0px;"
        "--reader-inner:round(var(--pair-spacing),4px);"
        "--reader-apart:round(var(--segment-spacing) * var(--paragraph-rhythm) * 5,4px);"
        "--reader-line:round(var(--segment-spacing) * var(--verse-rhythm) * 4,4px);"
        "--reader-line-single:round(var(--segment-spacing) * var(--verse-rhythm),4px);"
        "--rhythm-heading-before:round(var(--heading-before),4px);"
        "--rhythm-heading-after:round(var(--heading-after),4px)}"
        "article[data-layout$=_source]{--reader-floor:var(--bo-fall)}"
        "article[data-layout=source]{--reader-floor:calc(var(--bo-rise) + var(--bo-fall))}"
    )
    css.append(
        "\n"
        "*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}"
        "html{background:var(--background);color:var(--foreground)}\n"
        "body{margin:0;font-family:var(--target-family),\"Noto Serif Tibetan\",serif;font-"
        "weight:var(--target-weight);font-size:var(--target-size);line-height:var(--target-leading)}\n"
        "a{color:inherit;text-decoration:underline}a:focus-visible{outline:var(--focus-ring) solid "
        "currentColor;outline-offset:3px}\n"
        "article{max-width:var(--reader-measure);margin:0 auto;padding:var(--margin-top) var(--margin-right) "
        "var(--margin-bottom) var(--margin-left)}\n"
        ".title{font-family:var(--heading-family),\"Noto Serif Tibetan\",serif;font-weight:var(--heading-"
        "weight);font-size:round(var(--target-size) * var(--heading-scale) * var(--h1-ratio),1px);line-"
        "height:var(--heading-leading);margin:0 0 var(--rhythm-heading-after);overflow-wrap:anywhere}\n"
        # The opening lines lead on into the text as a heading does into its passage.
        ".meta,.draft-status,.preview-note{font-size:var(--note-size);margin:0 0 var(--rhythm-heading-after);"
        "white-space:pre-wrap}\n"
        ".draft-status{border:1px solid currentColor;padding:max(var(--reader-inner),4px)}\n"
        # A passage's texts sit close and passages stand apart, by how each passage meets the one before
        # it (data-join, as the Reader sets it): the lines of a stanza closer, a heading with its own space
        # before it and the passage after it. Only the space above a passage is set, so no two spaces merge
        # or add up unseen, and a page break takes it away.
        ".unit{--unit-before:max(var(--reader-apart),var(--reader-floor));margin:var(--unit-before) 0 0;"
        "break-inside:avoid;page-break-inside:avoid;overflow-wrap:anywhere}\n"
        ".unit[data-join=first]{--unit-before:0px}\n"
        ".unit[data-join=lead]{--unit-before:var(--rhythm-heading-after)}\n"
        ".unit[data-join=line]{--unit-before:max(var(--reader-line),var(--reader-floor))}\n"
        "article[data-parts=\"1\"]>.unit[data-join=line]{--unit-before:max(var(--reader-line-single),"
        "var(--reader-floor))}\n"
        ".unit[data-join=heading]{--unit-before:var(--rhythm-heading-before)}\n"
        ".unit[data-join=heading][data-after=heading]{--unit-before:calc(var(--rhythm-heading-after) + "
        "var(--rhythm-heading-before))}\n"
        ".unit>*{margin:0}.unit>*+*{margin-top:var(--reader-inner)}\n"
        # A passage's Tibetan keeps its marks clear of the line above it, and what follows it keeps clear of
        # its stacks, by how far its letters reach past its line at its own size and line spacing (the
        # headings' sizes are set below).
        ".unit{--tibetan-size:var(--bo-size);--tibetan-leading:var(--bo-leading);"
        "--tibetan-rise:round(up,max(0px,(1.14 - var(--tibetan-leading) / 2) * var(--tibetan-size)),1px);"
        "--tibetan-fall:round(up,max(0px,(0.906 - var(--tibetan-leading) / 2) * var(--tibetan-size)),1px)}"
        ".unit[data-format^=h]{--tibetan-leading:var(--heading-bo-leading)}"
        ".unit[data-format=rubric]{--tibetan-size:round(var(--bo-size) * var(--rubric-scale),1px)}\n"
        ".unit>*+.source{margin-top:max(var(--reader-inner),var(--tibetan-rise))}"
        ".unit>.source+*{margin-top:max(var(--reader-inner),var(--tibetan-fall))}\n"
        ".unit p,.unit h1,.unit h2,.unit h3,.unit h4,.unit h5{white-space:pre-wrap;hyphens:none;orphans:2;"
        "widows:2}\n"
        ".unit .source{font-family:var(--bo-family),serif;font-weight:var(--bo-weight);font-size:var(--bo-"
        "size);line-height:var(--bo-leading);letter-spacing:var(--bo-tracking);font-synthesis:none}\n"
        ".unit .target{font-family:var(--target-family),\"Noto Serif Tibetan\",serif;font-"
        "weight:var(--target-weight);font-size:var(--target-size);line-height:var(--target-leading);letter-"
        "spacing:var(--target-tracking);word-spacing:var(--target-word-spacing)}\n"
        ".unit .phonetic{font-family:var(--phonetic-family),\"Noto Serif Tibetan\",serif;font-"
        "weight:var(--phonetic-weight);font-size:var(--phonetic-size);line-height:var(--phonetic-leading);"
        "color:color-mix(in srgb,var(--foreground) calc(var(--phonetic-emphasis) * 100%),"
        "var(--background))}\n"
        ".source-object-identity{font-size:var(--note-size)}.source-wrapper-heading{font-"
        "family:var(--heading-family);font-weight:var(--heading-weight);font-size:round(var(--target-size) * "
        "var(--heading-scale) * var(--h2-ratio),1px);line-height:var(--heading-leading);margin:var(--rhythm-"
        "heading-before) 0 var(--rhythm-heading-after)}\n"
        ".source-facsimile{margin:0}.source-facsimile img{max-width:100%;height:auto}\n"
        ".unit[data-format^=h]{break-after:avoid-page}\n"
        ".unit[data-format^=h] .target{font-family:var(--heading-family),\"Noto Serif Tibetan\",serif;font-"
        "weight:var(--heading-weight);line-height:var(--heading-leading);letter-spacing:var(--heading-"
        "tracking)}\n"
        ".unit[data-format^=h] .source{font-weight:var(--heading-weight);line-height:var(--heading-bo-"
        "leading)}\n"
        ".unit[data-format=citation]{padding-inline-start:8px;border-inline-start:1px solid currentColor}\n"
        ".unit[data-format=colophon] .target{font-style:italic}\n"
        ".unit[data-format=rubric] .target{font-family:var(--rubric-family),\"Noto Serif Tibetan\",serif;"
        "font-style:var(--rubric-style);font-weight:var(--rubric-weight);"
        "font-size:round(var(--target-size) * var(--rubric-scale),1px);font-synthesis:none}\n"
        ".unit[data-format=rubric] .source{font-size:round(var(--bo-size) * var(--rubric-scale),1px)}\n"
        ".unit[data-format=rubric] .source,.unit[data-format=rubric] .target{color:color-mix(in srgb,"
        "var(--foreground) calc(var(--rubric-emphasis) * 100%),var(--background))}\n"
        ".note-calls{font-size:var(--note-size)}.notes{font-size:var(--note-size);line-height:var(--research-"
        "leading);margin-top:var(--rhythm-heading-before)}\n"
        ".notes li{margin-bottom:var(--entry-spacing);white-space:pre-wrap;overflow-wrap:anywhere}\n"
        ".provenance{font-size:var(--note-size);margin-top:var(--rhythm-heading-before);overflow-wrap:anywhere}"
        ".provenance pre{white-space:pre-wrap}\n"
        "@media print{article{max-width:none;padding:0}.unit{break-inside:avoid-page}"
        ".provenance{display:none}a{text-decoration:none}}\n"
        "@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important}}\n"
    )
    # Headings in whole pixels on each side's own size, as the Reader sets them.
    for rank in range(1, 6):
        css.append(
            f".unit[data-format=h{rank}]"
            + "{--tibetan-size:round(var(--bo-size) * var(--heading-scale) * var(--h"
            + str(rank)
            + "-ratio),1px)}"
        )
        for role, size in [("target", "target-size"), ("source", "bo-size")]:
            css.append(
                f".unit[data-format=h{rank}] .{role}"
                + "{font-size:round(var(--"
                + size
                + ") * var(--heading-scale) * var(--h"
                + str(rank)
                + "-ratio),1px)}"
            )
    if live:
        css.append(LIVE)
    # Physical page settings use the same validated registry values; renderers can use these numeric fields
    # directly.
    css.append(
        "@page{size:"
        + str(values["paper-width"])
        + "mm "
        + str(values["paper-height"])
        + "mm;margin:"
        + " ".join(
            str(values[k]) + "mm" for k in ["margin-top", "margin-right", "margin-bottom", "margin-left"]
        )
        + "}"
    )
    if document:

        def content(value):
            return '"' + "".join(f"\\{ord(c):x} " if c in '"\\<>\r\n' else c for c in value) + '"'

        def label(choice):
            return (
                document.title
                if choice == "title"
                else (document.edition_name or document.source_name)
                if choice == "edition"
                else ""
            )

        header = label(values["running-header"])
        footer = label(values["running-footer"])
        base = (
            "font-family:"
            + content(values["target-family"])
            + ',"Noto Serif Tibetan",serif;font-size:'
            + str(values["note-size"])
            + "px;line-height:1.2;color:"
            + values["foreground"]
            + ";"
        )
        css.append(
            "@page{background:"
            + values["background"]
            + ";@top-center{content:"
            + (content(header) if header else "none")
            + ";"
            + base
            + "}}"
        )
        footer_content = content(footer) if footer else "none"
        if values["page-numbers"] == "center":
            footer_content = (content(footer + " · ") + " " if footer else "") + "counter(page)"
        css.append("@page{@bottom-center{content:" + footer_content + ";" + base + "}}")
        if values["page-numbers"] == "outside":
            css += [
                "@page :left{@bottom-left{content:counter(page);" + base + "}}",
                "@page :right{@bottom-right{content:counter(page);" + base + "}}",
            ]
    return "\n".join(css)


def image_html(ref, alt, assets):
    raw = (assets or {}).get(ref)
    media = image_media(raw) if raw else None
    if not media:
        return ""
    return (
        '<figure class="source-facsimile"><img src="data:'
        + media
        + ';base64,'
        + base64.b64encode(raw).decode('ascii')
        + '" alt="'
        + html.escape(alt, quote=True)
        + '"></figure>'
    )


def render_html(
    document: PublicationDocument,
    style,
    fonts,
    assets=None,
    *,
    workbench_fonts=False,
    numbers=None,
    for_pdf=False,
    scope=None,
    live=False,
    before=None,
):
    escape = html.escape
    font_sources = "&#39;self&#39;" if workbench_fonts else "data:"
    parts = [
        '<!doctype html><html lang="'
        + escape(document.target_language or "bo", quote=True)
        + '"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; '
        f'style-src &#39;unsafe-inline&#39;; font-src {font_sources}; img-src data:; '
        'base-uri &#39;none&#39;; form-action &#39;none&#39;">',
        "<title>"
        + escape(document.title)
        + "</title><style>"
        + stylesheet(style, fonts, document, workbench_fonts=workbench_fonts, for_pdf=for_pdf, live=live)
        + f'</style></head><body><article data-parts="{part_count(document.layout)}" '
        + f'data-layout="{document.layout}">',
    ]
    if scope is not None:
        parts.append(
            '<p class="preview-note">This preview uses the publication colors. '
            'Print-friendly PDF uses white pages with dark text.</p>'
        )
    if document.include_metadata:
        parts.extend(
            [
                '<h1 class="title">' + escape(document.title) + "</h1>",
                '<p class="meta">'
                + escape(
                    " · ".join(v for v in [document.author, document.edition_name, document.source_name] if v)
                )
                + "</p>",
            ]
        )
    if document.mode == "draft":
        parts.append(
            '<p class="draft-status">Draft publication · ' + escape(draft_status(document, scope)) + "</p>"
        )
    if numbers is None:
        numbers = note_numbers(document)
    attached = notes_by_segment(document, numbers)
    # A preview page's first passage meets the passage before the page.
    flow = joins(([before] if before else []) + document.units)[1 if before else 0 :]
    previous = before
    for unit, join in zip(document.units, flow, strict=True):
        if unit.source_content and unit.source_content.heading:
            parts.append(
                '<h2 class="source-wrapper-heading">' + escape(unit.source_content.heading) + '</h2>'
            )
            # The heading above it is its own; the passage leads on from it.
            join = "lead"
        after = (
            ' data-after="heading"'
            if join == "heading" and previous is not None and previous.formatting.startswith("h")
            else ""
        )
        parts.append(
            f'<section class="unit" id="unit-{unit.segment_id}" data-segment="{unit.segment_id}" '
            f'data-type="{unit.type}" data-format="{unit.formatting}" data-join="{join}"{after}>'
        )
        previous = unit
        if unit.source_content:
            parts.append(
                '<p class="source-object-identity">' + escape(object_identity(unit.source_content)) + '</p>'
            )
        for index, (role, text) in enumerate(components(document, unit)):
            tag = unit.formatting if unit.formatting.startswith("h") and index == 0 else "p"
            language = component_language(document, role)
            content = (
                marked_html(text, unit.target_marks)
                if role == "target" and unit.target_text
                else escape(text)
            )
            parts.append(f'<{tag} class="{role}" lang="{escape(language, quote=True)}">{content}</{tag}>')
            if role == 'source' and unit.source_content and unit.source_content.kind in {'image', 'graphic'}:
                parts.extend(image_html(a.sha256, a.alt, assets) for a in unit.source_content.assets)
        notes = attached.get(unit.segment_id, [])
        if notes:
            parts.append(
                '<p class="note-calls">Notes: '
                + ", ".join(f'<a href="#note-{number}">{number}</a>' for number, _ in notes)
                + "</p>"
            )
        parts.append("</section>")
    if document.annotations:
        parts.append('<section class="notes"><h2>Notes</h2><ol>')
        for annotation in document.annotations:
            number = numbers[annotation.annotation_id]
            status = " · unresolved anchor" if annotation.anchor_status == "unresolved" else ""
            parts.append(
                f'<li id="note-{number}" value="{number}">'
                f'<strong>{escape(note_label(annotation, numbers) + status)}</strong>\n'
                + marked_html(
                    note_text(annotation),
                    [Mark.model_validate(m) for m in annotation.data.get("body_marks", [])],
                )
                + ''.join(
                    image_html(a['bytes_ref'], a['path'], assets) for a in annotation.data.get('assets', [])
                )
                + "</li>"
            )
        parts.append("</ol></section>")
    parts.append(
        '<details class="provenance"><summary>Edition record and font licenses</summary><p>'
        + escape(document.document_id + " · " + document.created_at)
        + "</p>"
    )
    for font in document.fonts:
        if font.filename.endswith(".txt"):
            parts.append("<pre>" + escape(fonts[font.filename].decode("utf-8")) + "</pre>")
    parts.append("</details></article></body></html>")
    return "".join(parts).encode("utf-8")


def markdown_text(text):
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", html.escape(text, quote=False))


def render_text(document, markdown=False):
    escape = markdown_text if markdown else lambda value: value
    parts = []
    if document.include_metadata:
        parts.append(("# " if markdown else "") + escape(document.title))
        if document.author:
            parts.append(escape(document.author))
    if document.mode == "draft":
        parts.append("DRAFT PUBLICATION — " + draft_status(document))
    attached = notes_by_segment(document)
    for unit in document.units:
        group = []
        unit_components = components(document, unit)
        if unit.source_content:
            if unit.source_content.heading:
                group.append(('## ' if markdown else '') + escape(unit.source_content.heading))
            group.append(escape(object_identity(unit.source_content)))
            if unit.source_content.kind in {'image', 'graphic'} and any(
                role == 'source' for role, _ in unit_components
            ):
                group.extend(
                    escape(f"Image: {a.alt} ({a.path}; SHA-256 {a.sha256})")
                    for a in unit.source_content.assets
                )
        for index, (_, text) in enumerate(unit_components):
            prefix = (
                "#" * (int(unit.formatting[1]) + int(document.include_metadata)) + " "
                if markdown and index == 0 and unit.formatting.startswith("h")
                else ""
            )
            group.append(prefix + escape(text))
        notes = [str(i) for i, _ in attached.get(unit.segment_id, [])]
        if notes:
            group.append("Notes: " + ", ".join(notes))
        parts.append(("  \n" if markdown else "\n").join(group))
    if document.annotations:
        parts.append("## Notes" if markdown else "Notes")
        numbers = note_numbers(document)
        for index, annotation in enumerate(document.annotations, 1):
            status = " (unresolved anchor)" if annotation.anchor_status == "unresolved" else ""
            parts.append(
                f"{index}. " + escape(note_label(annotation, numbers) + status + "\n" + note_text(annotation))
            )
    return ("\n\n".join(parts) + "\n").encode("utf-8")


@lru_cache(maxsize=32)
def docx_face(content, weight, alias, bold, italic):
    font = TTFont(io.BytesIO(static_font(content, weight)), recalcTimestamp=False)
    style = "Bold Italic" if bold and italic else "Bold" if bold else "Italic" if italic else "Regular"
    names = {
        1: alias,
        2: style,
        4: alias + " " + style,
        6: re.sub("[^A-Za-z0-9]", "", alias + style),
        16: alias,
        17: style,
    }
    for record in font["name"].names:
        if record.nameID in names:
            record.string = names[record.nameID].encode(record.getEncoding(), errors="replace")
    font["head"].macStyle = (1 if bold else 0) | (2 if italic else 0)
    font["OS/2"].fsSelection = (
        (font["OS/2"].fsSelection & ~(1 | 32 | 64))
        | (1 if italic else 0)
        | (32 if bold else 0)
        | (64 if not bold and not italic else 0)
    )
    result = io.BytesIO()
    font.save(result)
    return result.getvalue()


def docx_fonts(style, fonts):
    values = current(style["values"])
    requested = {(values[family], values[weight]) for family, weight in FONT_ROLES}
    requested |= {("Noto Serif Tibetan", values[weight]) for _, weight in FONT_ROLES}
    result = {}
    for family, weight in sorted(requested):
        alias = f"Kanava {family} W{weight:g}"
        faces = {}
        for filename, (font_family, slant, _) in FONT_FAMILIES.items():
            if font_family != family:
                continue
            for bold in [False, True]:
                italic = slant == "italic"
                label = (
                    "boldItalic" if bold and italic else "bold" if bold else "italic" if italic else "regular"
                )
                faces[label] = docx_face(fonts[filename], 700 if bold else weight, alias, bold, italic)
        result[alias] = {"family": family, "weight": weight, "faces": faces}
    return result
