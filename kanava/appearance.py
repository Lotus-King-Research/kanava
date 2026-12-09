"""The shared, versioned source of truth for exposed appearance parameters."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .errors import fail


class Parameter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str
    group: str
    label: str
    type: Literal["number", "color", "select", "boolean"]
    unit: str
    default: float | int | str | bool
    minimum: float | int | None = None
    maximum: float | int | None = None
    step: float | int | None = None
    options: list[str] | None = None
    scope: list[str] = ["global", "project", "editor", "reader", "publication"]
    css: str
    rule: str = "global → project → view/publication override"


def number(group, key, label, default, minimum, maximum, step=1, unit="px"):
    return Parameter(
        key=key,
        group=group,
        label=label,
        type="number",
        unit=unit,
        default=default,
        minimum=minimum,
        maximum=maximum,
        step=step,
        css="--" + key,
    )


def select(group, key, label, default, options):
    return Parameter(
        key=key,
        group=group,
        label=label,
        type="select",
        unit="",
        default=default,
        options=options,
        css="--" + key,
    )


REGISTRY = [
    select("Tibetan", "bo-family", "Font family", "Noto Serif Tibetan", ["Noto Serif Tibetan"]),
    number("Tibetan", "bo-weight", "Weight", 400, 100, 900, 100, ""),
    number("Tibetan", "bo-size", "Text size", 24, 16, 40),
    number("Tibetan", "bo-leading", "Line height", 2, 1.65, 3, 0.05, ""),
    number("Tibetan", "bo-spacing", "Block spacing", 12, 0, 64),
    number("Tibetan", "bo-tracking", "Tracking between clusters", 0, 0, 0.03, 0.005, "em"),
    number("Tibetan", "source-width", "Source column share", 48, 25, 70, 1, "%"),
    select("Translation", "target-family", "Font family", "Lora", ["Lora", "EB Garamond"]),
    number("Translation", "target-weight", "Weight", 400, 400, 700, 100, ""),
    number("Translation", "target-size", "Text size", 19, 14, 32),
    number("Translation", "target-leading", "Line height", 1.7, 1.3, 2.4, 0.05, ""),
    number("Translation", "target-spacing", "Paragraph spacing", 14, 0, 64),
    number("Translation", "target-tracking", "Letter spacing", 0, -0.02, 0.1, 0.005, "em"),
    number("Translation", "target-word-spacing", "Word spacing", 0, -0.05, 0.3, 0.01, "em"),
    number("Translation", "target-width", "Target column measure", 620, 280, 1000),
    select("Phonetics", "phonetic-family", "Font family", "Lora", ["Lora", "EB Garamond"]),
    number("Phonetics", "phonetic-weight", "Weight", 400, 400, 700, 100, ""),
    number("Phonetics", "phonetic-size", "Text size", 15, 12, 28),
    number("Phonetics", "phonetic-leading", "Line height", 1.6, 1.3, 2.4, 0.05, ""),
    number("Phonetics", "phonetic-spacing", "Block spacing", 8, 0, 40),
    number("Phonetics", "phonetic-emphasis", "Foreground intensity", 0.72, 0.5, 1, 0.02, ""),
    select("Headings", "heading-family", "Latin font family", "Lora", ["Lora", "EB Garamond"]),
    number("Headings", "heading-scale", "Overall scale", 1, 0.85, 1.5, 0.05, ""),
    number("Headings", "heading-weight", "Weight", 500, 400, 700, 100, ""),
    number("Headings", "heading-leading", "Latin line height", 1.35, 1.1, 2, 0.05, ""),
    number("Headings", "heading-bo-leading", "Tibetan line height", 1.5, 1.2, 2.4, 0.05, ""),
    number("Headings", "heading-tracking", "Letter spacing", -0.01, -0.03, 0.06, 0.005, "em"),
    number("Headings", "heading-before", "Space before", 32, 0, 100),
    number("Headings", "heading-after", "Space after", 18, 0, 80),
    *[
        number("Headings", f"h{i}-ratio", f"Heading {i} ratio", value, 0.8, 3, 0.05, "")
        for i, value in enumerate([1.85, 1.55, 1.3, 1.12, 1], 1)
    ],
    number("Research and notes", "research-size", "Research text size", 16, 13, 24),
    number("Research and notes", "research-leading", "Research line height", 1.65, 1.3, 2.4, 0.05, ""),
    number("Research and notes", "entry-spacing", "Entry spacing", 20, 4, 48),
    number("Research and notes", "note-size", "Note text size", 15, 12, 24),
    number("Research and notes", "preview-lines", "Preview lines", 4, 1, 20, 1, ""),
    select("Interface", "ui-family", "Font family", "system-ui", ["system-ui", "Lora", "EB Garamond"]),
    number("Interface", "ui-size", "Text size", 13, 12, 18),
    number("Interface", "label-weight", "Label weight", 500, 400, 700, 100, ""),
    number("Interface", "control-height", "Control height", 32, 28, 52),
    number("Interface", "density", "Interface spacing", 1, 0.8, 1.5, 0.05, ""),
    number("Interface", "icon-size", "Icon size", 20, 14, 24),
    number("Interface", "focus-ring", "Focus ring thickness", 2, 1, 4),
    number("Layout", "workspace-width", "Maximum workspace width", 1680, 960, 2400),
    number("Layout", "reader-measure", "Reader line length", 700, 440, 1000),
    number("Layout", "inspector-width", "Inspector width", 350, 280, 640),
    number("Layout", "gutter", "Column gutter", 36, 16, 96),
    number("Layout", "row-padding", "Row padding", 22, 8, 52),
    number("Layout", "pair-spacing", "Space within a pair", 12, 4, 48),
    number("Layout", "segment-spacing", "Space between pairs", 8, 0, 64),
    number("Layout", "paragraph-rhythm", "Paragraph rhythm", 1, 0.75, 2, 0.05, ""),
    number("Layout", "verse-rhythm", "Verse rhythm", 0.75, 0.5, 1.5, 0.05, ""),
    # Dark is the designed state (spec §20.1); daylight derives a light page from the same three colours.
    Parameter(
        group="Palette and surfaces",
        key="theme",
        label="Theme",
        type="select",
        unit="",
        default="dark",
        options=["dark", "daylight", "system"],
        scope=["global", "project", "editor", "reader"],
        css="--theme",
    ),
    *[
        Parameter(
            group="Palette and surfaces",
            key=key,
            label=label,
            type="color",
            unit="",
            default=value,
            css="--" + key,
        )
        for key, label, value in [
            ("background", "Background", "#262421"),
            ("foreground", "Foreground", "#E0DBD2"),
            ("accent", "Accent", "#B8913A"),
        ]
    ],
    number("Palette and surfaces", "muted-contrast", "Muted foreground intensity", 0.65, 0.5, 0.9, 0.01, ""),
    number("Palette and surfaces", "accent-lift", "Accent text lightening", 0.2, 0, 0.8, 0.02, ""),
    number("Palette and surfaces", "surface-lift", "Surface lightening", 0.035, 0, 0.12, 0.005, ""),
    number("Palette and surfaces", "border-strength", "Border intensity", 0.12, 0.05, 0.3, 0.01, ""),
    number("Palette and surfaces", "selection-intensity", "Selection intensity", 0.38, 0.15, 0.7, 0.01, ""),
    number("Palette and surfaces", "radius", "Corner radius", 4, 0, 16),
    number("Palette and surfaces", "shadow-intensity", "Shadow intensity", 0.3, 0, 0.7, 0.05, ""),
    number("Publication", "paper-width", "Paper width", 148, 100, 300, 1, "mm"),
    number("Publication", "paper-height", "Paper height", 210, 148, 420, 1, "mm"),
    number("Publication", "margin-top", "Top margin", 18, 5, 60, 1, "mm"),
    number("Publication", "margin-bottom", "Bottom margin", 20, 5, 60, 1, "mm"),
    number("Publication", "margin-left", "Left margin", 18, 5, 60, 1, "mm"),
    number("Publication", "margin-right", "Right margin", 18, 5, 60, 1, "mm"),
    number("Publication", "publication-unit-spacing", "Unit spacing", 12, 0, 48, 1, "pt"),
    select("Publication", "running-header", "Running header", "none", ["title", "edition", "none"]),
    select("Publication", "running-footer", "Running footer", "none", ["title", "edition", "none"]),
    select("Publication", "page-numbers", "Page numbers", "outside", ["outside", "center", "none"]),
]
INDEX = {p.key: p for p in REGISTRY}
DEFAULTS = {p.key: p.default for p in REGISTRY}
VERSION = 1


def validate(values: dict, partial=True, *, check_layout=True):
    if not isinstance(values, dict):
        fail("SCHEMA_INVALID", "Appearance values must be an object.")
    unknown = set(values) - INDEX.keys()
    if unknown:
        fail("SCHEMA_INVALID", "Unknown appearance parameters: " + ", ".join(sorted(unknown)))
    result = {} if partial else dict(DEFAULTS)
    for key, value in values.items():
        parameter = INDEX[key]
        if parameter.type == "number":
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not parameter.minimum <= value <= parameter.maximum
            ):
                fail("SCHEMA_INVALID", f"{parameter.label} is outside its supported range.")
        elif parameter.type == "color":
            if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                fail("SCHEMA_INVALID", f"{parameter.label} must be a six-digit hex color.")
        elif parameter.type == "select" and value not in parameter.options:
            fail("SCHEMA_INVALID", f"{parameter.label} is not an available option.")
        result[key] = value
    effective = {**DEFAULTS, **result}
    if check_layout and effective["margin-left"] + effective["margin-right"] >= effective["paper-width"] - 30:
        fail("SCHEMA_INVALID", "Publication side margins leave too little space for text.")
    if (
        check_layout
        and effective["margin-top"] + effective["margin-bottom"] >= effective["paper-height"] - 50
    ):
        fail("SCHEMA_INVALID", "Publication top/bottom margins leave too little space for text.")
    return result


def migrate(document: dict, *, check_layout=True):
    if not isinstance(document, dict) or set(document) - {'schema_version', 'values', 'retired_values'}:
        fail(
            'SCHEMA_INVALID',
            'Appearance preferences must contain only a schema version, values and retired values.',
        )
    version = document.get('schema_version', 1)
    if type(version) is not int or version != VERSION:
        fail('SCHEMA_INVALID', 'These appearance preferences require a supported schema.')
    values, retired = document.get('values', {}), document.get('retired_values', {})
    if not isinstance(values, dict) or not isinstance(retired, dict):
        fail('SCHEMA_INVALID', 'Appearance values and retired values must be objects.')
    preserved = {key: value for key, value in values.items() if key in INDEX}
    retired = {**retired, **{key: value for key, value in values.items() if key not in INDEX}}
    # Values from retired controls remain round-trippable instead of being
    # silently lost when the available registry changes.
    return {
        'schema_version': VERSION,
        'values': validate(preserved, check_layout=check_layout),
        'retired_values': retired,
    }
