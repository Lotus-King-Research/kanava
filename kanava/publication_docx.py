"""Editable Word publication with embedded font instances and native paragraph/run structure."""

from __future__ import annotations

import hashlib
import io
import json
import math
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from lxml import etree

from .appearance import current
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
    reach,
    rhythm,
    space_before,
    within,
)

SOURCE_AT_IMPORT = Path(__file__).read_bytes()
TEMPLATE_AT_IMPORT = (Path(docx.__file__).parent / "templates/default.docx").read_bytes()
MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class UnrepresentableText(ValueError):
    pass


def selected_text(publication):
    return {
        "schema_version": 1,
        "document_id": publication.document_id,
        "layout": publication.layout,
        "units": [
            {"segment_id": unit.segment_id, "components": dict(components(publication, unit))}
            for unit in publication.units
        ],
        "notes": [note_text(note) for note in publication.annotations],
    }


def preserve_text(document, publication):
    # Word represents line endings as break elements. Retain exact selected text for lossless extraction.
    payload = etree.Element("{urn:kanava:publication:text:1}text")
    payload.text = json.dumps(selected_text(publication), ensure_ascii=True, separators=(",", ":"))
    part = Part(
        PackURI("/customXml/kanava-publication-text.xml"),
        "application/xml",
        etree.tostring(payload, encoding="UTF-8", xml_declaration=True),
    )
    document.part.relate_to(part, RT.CUSTOM_XML)


def element(tag, **attributes):
    value = OxmlElement("w:" + tag)
    for key, item in attributes.items():
        value.set(qn("w:" + key), str(item))
    return value


def blended(foreground, background, intensity):
    def channels(color):
        return [int(color[index : index + 2], 16) for index in [1, 3, 5]]

    return "".join(
        f"{round(a * intensity + b * (1 - intensity)):02X}"
        for a, b in zip(channels(foreground), channels(background), strict=True)
    )


def embed_fonts(document, families):
    table = document.part.part_related_by(RT.FONT_TABLE)
    xml = etree.fromstring(table.blob)
    for child in list(xml):
        xml.remove(child)
    for alias, family in families.items():
        font = element("font", name=alias)
        font.extend([element("family", val="roman"), element("pitch", val="variable")])
        for label, content in family["faces"].items():
            # WordprocessingML XORs the first 32 bytes with the reversed UUID bytes, repeated twice.
            key = uuid.UUID(hashlib.sha256(content).hexdigest()[:32])
            mask = key.bytes[::-1]
            encoded = bytearray(content)
            for i in range(32):
                encoded[i] ^= mask[i % 16]
            part = Part(
                PackURI(f"/word/fonts/{key.hex}.odttf"),
                "application/vnd.openxmlformats-officedocument.obfuscatedFont",
                bytes(encoded),
            )
            relation = table.relate_to(part, RT.FONT)
            tag = element(
                "embed" + label[0].upper() + label[1:], fontKey="{" + str(key).upper() + "}", subsetted="0"
            )
            tag.set(qn("r:id"), relation)
            font.append(tag)
        xml.append(font)
    table._blob = etree.tostring(xml, xml_declaration=True, encoding="UTF-8", standalone=True)
    document.settings.element.append(element("embedTrueTypeFonts"))
    document.settings.element.append(element("saveSubsetFonts", val="0"))


class Writer:
    def __init__(self, publication, values, fonts, assets=None):
        self.assets = assets or {}
        self.source, self.v, self.fonts = publication, values, fonts
        self.document = docx.Document(io.BytesIO(TEMPLATE_AT_IMPORT))
        self.next_bookmark = 1
        self.document.core_properties.title = publication.title[:255]
        self.document.core_properties.author = publication.author[:255]
        self.document.core_properties.subject = (
            f"{publication.mode.capitalize()} · {publication.edition_name or publication.source_name}"
        )[:255]
        self.document.core_properties.identifier = publication.document_id
        self.document.core_properties.comments = ""
        section = self.document.sections[0]
        section.page_width, section.page_height = Mm(values["paper-width"]), Mm(values["paper-height"])
        for side in ["top", "bottom", "left", "right"]:
            setattr(section, side + "_margin", Mm(values["margin-" + side]))
        section.header_distance = Mm(values["margin-top"] / 3)
        section.footer_distance = Mm(values["margin-bottom"] / 3)
        background = element("background", color=values["background"][1:])
        self.document.element.insert(0, background)
        self.document.settings.element.append(element("displayBackgroundShape"))
        self.document.settings.element.append(element("updateFields", val="true"))
        # Both bundled and installed python-docx templates must yield the same visible style.
        for name in ["Normal", "Title", "Header", "Footer", *[f"Heading {rank}" for rank in range(1, 6)]]:
            style = self.document.styles[name]
            for child in list(style.element):
                if child.tag in {qn("w:pPr"), qn("w:rPr"), qn("w:link")}:
                    style.element.remove(child)
            if name.startswith("Heading"):
                style.element.get_or_add_pPr().append(element("outlineLvl", val=int(name[-1]) - 1))
        normal = self.document.styles["Normal"]
        normal.font.name = self.alias(values["target-family"], values["target-weight"])
        normal.font.size = Pt(values["target-size"] * 0.75)
        normal.font.color.rgb = RGBColor.from_string(values["foreground"][1:])
        normal.paragraph_format.line_spacing = Pt(values["target-size"] * 0.75 * values["target-leading"])
        normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        normal.paragraph_format.space_after = Pt(0)
        for name in ["Title", *[f"Heading {rank}" for rank in range(1, 6)]]:
            style = self.document.styles[name]
            style.font.color.rgb = RGBColor.from_string(values["foreground"][1:])
            style.font.name = self.alias(values["heading-family"], values["heading-weight"])
            style.paragraph_format.page_break_before = False
            style.paragraph_format.keep_with_next = True
        embed_fonts(self.document, fonts)
        self.margins(section)

    @staticmethod
    def alias(family, weight):
        return f"Kanava {family} W{weight:g}"

    def metrics(self, role, formatting="body"):
        v = self.v
        prefix = "bo" if role == "source" else "phonetic" if role == "phonetic" else "target"
        size, weight, family, leading = (
            v[prefix + key] for key in ["-size", "-weight", "-family", "-leading"]
        )
        tracking = v.get(prefix + "-tracking", 0)
        # Headings and rubrics in whole pixels, as the Reader sets them.
        if formatting.startswith("h") and role != "phonetic":
            size = math.floor(size * v["heading-scale"] * v[formatting + "-ratio"] + 0.5)
            weight = v["heading-weight"]
            if role != "source":
                family, leading, tracking = v["heading-family"], v["heading-leading"], v["heading-tracking"]
            else:
                leading = v["heading-bo-leading"]
        # A rubric is small letters in both scripts; its face and weight are the translation's.
        rubric = formatting == "rubric" and role in {"source", "target"}
        if rubric:
            size = math.floor(size * v["rubric-scale"] + 0.5)
            if role == "target":
                family, weight = v["rubric-family"], v["rubric-weight"]
        if role == "note":
            size, leading = v["note-size"], v["research-leading"]
        color = (
            blended(v["foreground"], v["background"], v["phonetic-emphasis"])
            if role == "phonetic"
            else blended(v["foreground"], v["background"], v["rubric-emphasis"])
            if rubric
            else v["foreground"][1:]
        )
        return dict(size=size, weight=weight, family=family, leading=leading, tracking=tracking, color=color)

    def run(
        self,
        paragraph,
        text,
        role,
        metrics,
        bold=False,
        italic=False,
        href=None,
        underline=False,
        superscript=False,
        subscript=False,
    ):
        # Keep Tibetan stacks in contiguous runs; font choice never splits a stack or changes its text.
        chunks = []
        for character in text.replace("\r\n", "\n").replace("\r", "\n"):
            tibetan = "\u0f00" <= character <= "\u0fff"
            spacing = character == " " and role == "target" and self.v["target-word-spacing"] != 0
            key = (tibetan, spacing)
            if chunks and chunks[-1][0] == key:
                chunks[-1][1] += character
            else:
                chunks.append([key, character])
        language = component_language(self.source, role)
        for (tibetan, spacing), chunk in chunks:
            run = paragraph.add_run(chunk)
            family = "Noto Serif Tibetan" if tibetan else metrics["family"]
            run.font.name = self.alias(family, metrics["weight"])
            rpr = run._r.get_or_add_rPr()
            for script in ["ascii", "hAnsi", "eastAsia", "cs"]:
                rpr.rFonts.set(qn("w:" + script), run.font.name)
            run.font.size = Pt(metrics["size"] * 0.75)
            run.font.color.rgb = RGBColor.from_string(metrics["color"])
            run.bold, run.italic = bold, italic and not tibetan
            run.font.underline = underline
            if superscript:
                run.font.superscript = True
            elif subscript:
                run.font.subscript = True
            rpr.insert_element_before(
                element("szCs", val=int(rpr.sz.val.pt * 2)), "w:highlight", "w:u", "w:vertAlign", "w:lang"
            )
            rpr.get_or_add_bCs().val = bold
            rpr.get_or_add_iCs().val = italic and not tibetan
            tracking = metrics["tracking"] + (self.v["target-word-spacing"] if spacing else 0)
            if tracking:
                rpr.insert_element_before(
                    element("spacing", val=round(tracking * metrics["size"] * 0.75 * 20)),
                    "w:sz",
                    "w:szCs",
                    "w:u",
                    "w:vertAlign",
                    "w:lang",
                )
            rpr.append(element("lang", val="bo" if tibetan else language))
            if href and urlsplit(href).scheme.lower() in {"http", "https", "mailto"}:
                link = OxmlElement("w:hyperlink")
                link.set(qn("r:id"), paragraph.part.relate_to(href, RT.HYPERLINK, is_external=True))
                run.underline = True
                link.append(run._r)
                paragraph._p.append(link)

    def paragraph(self, text, role="target", formatting="body", marks=(), *, style=None):
        p = self.document.add_paragraph(style=style)
        m = self.metrics(role, formatting)
        p.paragraph_format.line_spacing = Pt(m["size"] * 0.75 * m["leading"])
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        p.paragraph_format.widow_control = True
        p.paragraph_format.keep_together = True
        p._p.get_or_add_pPr().insert_element_before(
            element("suppressAutoHyphens"), "w:spacing", "w:ind", "w:jc", "w:outlineLvl"
        )
        slanted = formatting == "colophon" or (
            formatting == "rubric" and role == "target" and self.v["rubric-style"] == "italic"
        )
        points = sorted({0, len(text), *(n for mark in marks for n in [mark.start, mark.end])})
        for start, end in zip(points, points[1:], strict=False):
            active = [mark for mark in marks if mark.start <= start and mark.end >= end]
            self.run(
                p,
                text[start:end],
                role,
                m,
                bold=any(mark.kind == "bold" for mark in active),
                italic=slanted or any(mark.kind == "italic" for mark in active),
                href=next((mark.href for mark in active if mark.kind == "link"), None),
                underline=any(mark.kind == "underline" for mark in active),
                superscript=any(mark.kind == "superscript" for mark in active),
                subscript=any(mark.kind == "subscript" for mark in active),
            )
        return p

    def bookmark(self, paragraph, name):
        marker = self.next_bookmark
        self.next_bookmark += 1
        paragraph._p.insert(
            1 if paragraph._p.pPr is not None else 0, element("bookmarkStart", id=marker, name=name)
        )
        paragraph._p.append(element("bookmarkEnd", id=marker))

    def label(self, choice):
        return (
            self.source.title
            if choice == "title"
            else (self.source.edition_name or self.source.source_name)
            if choice == "edition"
            else ""
        )

    def page_field(self, paragraph):
        field = element("fldSimple", instr="PAGE")
        self.run(paragraph, "1", "note", self.metrics("note"))
        field.append(paragraph._p[-1])
        paragraph._p.append(field)

    def margins(self, section):
        self.document.settings.odd_and_even_pages_header_footer = self.v["page-numbers"] == "outside"
        m = self.metrics("note")
        for region in [section.header, section.even_page_header]:
            p = region.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.line_spacing = 1.2
            self.run(p, self.label(self.v["running-header"]), "note", m)
        width = section.page_width - section.left_margin - section.right_margin
        for even, region in [(False, section.footer), (True, section.even_page_footer)]:
            p = region.paragraphs[0]
            p.paragraph_format.line_spacing = 1.2
            label = self.label(self.v["running-footer"])
            if self.v["page-numbers"] == "outside":
                p.paragraph_format.tab_stops.add_tab_stop(int(width / 2), WD_TAB_ALIGNMENT.CENTER)
                p.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
                if even:
                    self.page_field(p)
                self.run(p, "\t" + label + "\t", "note", m)
                if not even:
                    self.page_field(p)
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                self.run(
                    p, label + (" · " if label and self.v["page-numbers"] == "center" else ""), "note", m
                )
                if self.v["page-numbers"] == "center":
                    self.page_field(p)

    def render(self):
        v, publication = self.v, self.source
        # The Reader's spacing (publication_content.rhythm), as the PDF has it. Word adds the space after one
        # paragraph to the space before the next, so each gap is set once: above a passage, and within it.
        space = rhythm(v, publication.layout)
        header = []
        if publication.include_metadata:
            title = self.paragraph(publication.title, "target", "h1", style="Title")
            title.paragraph_format.space_after = Pt(space["heading-after"] * 0.75)
            header.append(
                self.paragraph(
                    " · ".join(
                        value
                        for value in [publication.author, publication.edition_name, publication.source_name]
                        if value
                    ),
                    "note",
                )
            )
        if publication.mode == "draft":
            header.append(self.paragraph(f"Draft publication · {draft_status(publication)}", "note"))
        # The opening lines lead on into the text as a heading does into its passage; the first passage's own
        # space above it may be the larger.
        for p in header[:-1]:
            p.paragraph_format.space_after = Pt(space["heading-after"] * 0.75)
        carry = space["heading-after"] if header else 0
        attached = notes_by_segment(publication)
        previous = None
        for unit, join in zip(publication.units, joins(publication.units), strict=True):
            lines, roles = [], []
            if unit.source_content:
                if unit.source_content.heading:
                    heading = self.paragraph(unit.source_content.heading, 'target', 'h2', style='Heading 2')
                    heading.paragraph_format.space_before = Pt(max(carry, space["heading-before"]) * 0.75)
                    carry, join = 0, "lead"
                lines.append(self.paragraph(object_identity(unit.source_content), 'note'))
                roles.append('note')
            for index, (role, text) in enumerate(components(publication, unit)):
                style = (
                    "Heading " + unit.formatting[1]
                    if unit.formatting.startswith("h") and index == 0
                    else None
                )
                p = self.paragraph(
                    text, role, unit.formatting, unit.target_marks if role == "target" else (), style=style
                )
                lines.append(p)
                roles.append(role)
                if (
                    role == 'source'
                    and unit.source_content
                    and unit.source_content.kind in {'image', 'graphic'}
                ):
                    for asset in unit.source_content.assets:
                        image = self.image(asset.sha256, asset.alt)
                        if image is not None:
                            lines.append(image)
                            roles.append('image')
                if index == 0:
                    self.bookmark(p, f"unit_{unit.segment_id}")
                if unit.formatting == "citation":
                    p.paragraph_format.left_indent = Pt(8 * 0.75)
                    borders = element("pBdr")
                    borders.append(
                        element("left", val="single", sz="6", space="6", color=v["foreground"][1:])
                    )
                    p._p.get_or_add_pPr().insert_element_before(
                        borders, "w:tabs", "w:suppressAutoHyphens", "w:spacing", "w:ind", "w:jc"
                    )
            notes = attached.get(unit.segment_id, [])
            if notes:
                p = self.paragraph("Notes: ", "note")
                for index, (number, _) in enumerate(notes):
                    if index:
                        self.run(p, ", ", "note", self.metrics("note"))
                    link = element("hyperlink", anchor=f"note_{number}")
                    self.run(p, str(number), "note", self.metrics("note"), underline=True)
                    link.append(p._p[-1])
                    p._p.append(link)
                lines.append(p)
                roles.append('note')
            before = space_before(join, previous is not None and previous.formatting.startswith("h"), space)
            # A passage's Tibetan, at its own size and line spacing, sets how far it reaches past its line.
            tibetan = self.metrics("source", unit.formatting)
            local = {**space, **reach(tibetan["size"], tibetan["leading"])}
            for index, p in enumerate(lines):
                p.paragraph_format.keep_with_next = index < len(lines) - 1 or unit.formatting.startswith("h")
                p.paragraph_format.space_before = Pt((max(carry, before) if index == 0 else 0) * 0.75)
                p.paragraph_format.space_after = Pt(
                    (within(local, roles[index], roles[index + 1]) if index < len(lines) - 1 else 0) * 0.75
                )
            carry, previous = 0, unit
        if publication.annotations:
            notes_heading = self.paragraph("Notes", "target", "h2", style="Heading 2")
            notes_heading.paragraph_format.space_before = Pt(space["heading-before"] * 0.75)
            numbers = note_numbers(publication)
            for index, annotation in enumerate(publication.annotations, 1):
                status = " · unresolved anchor" if annotation.anchor_status == "unresolved" else ""
                p = self.paragraph(
                    f"{index}. {note_label(annotation, numbers)}{status}\n" + note_text(annotation),
                    "note",
                )
                p.paragraph_format.space_after = Pt(v["entry-spacing"] * 0.75)
                self.bookmark(p, f"note_{index}")
                for asset in annotation.data.get('assets', []):
                    self.image(asset['bytes_ref'], asset['path'])
        preserve_text(self.document, publication)
        stream = io.BytesIO()
        self.document.save(stream)
        return stream.getvalue()

    def image(self, ref, alt):
        raw = self.assets.get(ref)
        if raw is None:
            return None
        p = self.document.add_paragraph()
        try:
            picture = p.add_run().add_picture(
                io.BytesIO(raw),
                width=self.document.sections[0].page_width
                - self.document.sections[0].left_margin
                - self.document.sections[0].right_margin,
            )
        except (ValueError, docx.image.exceptions.UnrecognizedImageError) as exc:
            raise UnrepresentableText('Word cannot display this retained image; use HTML or PDF.') from exc
        picture._inline.docPr.set('descr', alt)
        return p


def render(document, style, fonts, assets=None):
    strings = [document.title, document.author, document.source_name, document.edition_name or ""]
    strings += [text for unit in document.units for _, text in components(document, unit)]
    strings += [note_text(note) for note in document.annotations]
    strings += [mark.href for unit in document.units for mark in unit.target_marks if mark.href]
    strings += [
        text
        for unit in document.units
        if unit.source_content
        for text in [unit.source_content.heading or '', object_identity(unit.source_content)]
    ]
    for text in strings:
        for character in text:
            value = ord(character)
            if (
                value < 32
                and value not in {9, 10, 13}
                or 0xD800 <= value <= 0xDFFF
                or value in {0xFFFE, 0xFFFF}
            ):
                raise UnrepresentableText(
                    f"Word cannot represent U+{value:04X}. The original text is retained; "
                    "use Text or Markdown for an exact export."
                )
    return Writer(document, current(style["values"]), fonts, assets).render()
