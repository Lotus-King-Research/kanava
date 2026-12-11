"""The shared, versioned source of truth for exposed appearance parameters."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .errors import fail

# Where a control is offered. The workbench layers hold what shows on screen; a publication's typography is
# edited in Publish, for all of a person's publications ("house") or for one project ("publication").
SCREEN = ["global", "project", "editor", "reader"]
PRINT = ["house", "publication"]
EVERYWHERE = SCREEN + PRINT


class Parameter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str
    group: str
    label: str
    # What the control is called away from its group: in a message, or read aloud.
    name: str
    type: Literal["number", "color", "select", "boolean"]
    unit: str
    # Shown after a number that has no CSS unit, such as the × of a ratio.
    suffix: str = ""
    default: float | int | str | bool
    minimum: float | int | None = None
    maximum: float | int | None = None
    step: float | int | None = None
    options: list[str] | None = None
    scope: list[str] = EVERYWHERE
    css: str
    # A choice that is a CSS keyword rather than a name, so a stylesheet takes it unquoted.
    keyword: bool = False
    rule: str = "screen: global → project → view; publication: global → project → house → publication"


def number(
    group, key, label, default, minimum, maximum, step=1, unit="px", *, name=None, suffix="", scope=EVERYWHERE
):
    return Parameter(
        key=key,
        group=group,
        label=label,
        name=name or f"{label} {group.lower()}",
        type="number",
        unit=unit,
        suffix=suffix,
        default=default,
        minimum=minimum,
        maximum=maximum,
        step=step,
        scope=scope,
        css="--" + key,
    )


def select(group, key, label, default, options, *, name=None, keyword=False, scope=EVERYWHERE):
    return Parameter(
        key=key,
        group=group,
        label=label,
        name=name or f"{label} {group.lower()}",
        type="select",
        unit="",
        default=default,
        options=options,
        scope=scope,
        css="--" + key,
        keyword=keyword,
    )


# The groups follow the order of the work: every kind of text is sized first, then given its line spacing,
# then the space round it, and only then its letters and faces. Each group names the kinds of text down its
# rows, so one pass sets one property for all of them.
SIZE, LEADING, SPACE, LETTERS, FACES, EMPHASIS = (
    "Text size",
    "Line spacing",
    "Space between",
    "Letter and word spacing",
    "Typefaces",
    "Emphasis",
)
PAGE, LAYOUT, INTERFACE, PALETTE = "Page", "Layout", "Interface", "Palette and surfaces"

REGISTRY = [
    number(SIZE, "bo-size", "Tibetan", 24, 10, 72),
    number(SIZE, "target-size", "Translation", 19, 10, 56),
    number(SIZE, "phonetic-size", "Phonetics", 15, 9, 40),
    # A rubric (yig chung) is an instruction among the recited lines. Its size and ink apply to both scripts,
    # so the Tibetan is small letters too; its face, slant and weight are the translation's own.
    number(SIZE, "rubric-scale", "Rubrics", 0.9, 0.5, 1.5, 0.02, "", name="Rubrics size ratio", suffix="×"),
    number(SIZE, "note-size", "Notes", 15, 9, 32),
    number(SIZE, "research-size", "Research", 16, 11, 32, scope=SCREEN),
    number(SIZE, "heading-scale", "Headings", 1, 0.6, 2.5, 0.05, "", name="Headings scale", suffix="×"),
    *[
        number(
            SIZE,
            f"h{i}-ratio",
            f"Heading {i}",
            value,
            0.6,
            4,
            0.05,
            "",
            name=f"Heading {i} ratio",
            suffix="×",
        )
        for i, value in enumerate([1.85, 1.55, 1.3, 1.12, 1], 1)
    ],
    number(LEADING, "bo-leading", "Tibetan", 2, 1.65, 4, 0.05, ""),
    number(LEADING, "target-leading", "Translation", 1.7, 1.2, 3.5, 0.05, ""),
    number(LEADING, "phonetic-leading", "Phonetics", 1.6, 1.2, 3.5, 0.05, ""),
    number(LEADING, "heading-leading", "Headings", 1.35, 1.1, 3, 0.05, ""),
    number(LEADING, "heading-bo-leading", "Tibetan headings", 1.5, 1.2, 4, 0.05, ""),
    number(LEADING, "research-leading", "Research and notes", 1.65, 1.2, 3.5, 0.05, ""),
    number(SPACE, "segment-spacing", "Passages", 8, 0, 160, name="Space between passages"),
    number(
        SPACE,
        "paragraph-rhythm",
        "Prose passages",
        1,
        0,
        4,
        0.05,
        "",
        name="Prose passage spacing ratio",
        suffix="×",
    ),
    number(
        SPACE,
        "verse-rhythm",
        "Verse passages",
        0.75,
        0,
        3,
        0.05,
        "",
        name="Verse passage spacing ratio",
        suffix="×",
    ),
    number(SPACE, "pair-spacing", "Within a passage", 12, 0, 96, name="Space within a passage"),
    # The editor's rows space each kind of text on its own. The Reader and a publication part a passage's
    # texts by the space within a passage alone, so these stay on screen.
    number(SPACE, "bo-spacing", "After Tibetan", 12, 0, 120, name="Space after Tibetan", scope=SCREEN),
    number(
        SPACE, "target-spacing", "After translation", 14, 0, 120, name="Space after translation", scope=SCREEN
    ),
    number(
        SPACE, "phonetic-spacing", "After phonetics", 8, 0, 120, name="Space after phonetics", scope=SCREEN
    ),
    number(SPACE, "heading-before", "Before headings", 32, 0, 240, name="Space before headings"),
    number(SPACE, "heading-after", "After headings", 18, 0, 160, name="Space after headings"),
    number(SPACE, "entry-spacing", "Between notes", 20, 0, 96, name="Space between notes"),
    number(
        LETTERS,
        "bo-tracking",
        "Tibetan clusters",
        0,
        0,
        0.25,
        0.005,
        "em",
        name="Tracking between Tibetan clusters",
    ),
    number(
        LETTERS,
        "target-tracking",
        "Translation letters",
        0,
        -0.02,
        0.3,
        0.005,
        "em",
        name="Translation letter spacing",
    ),
    number(
        LETTERS,
        "target-word-spacing",
        "Translation words",
        0,
        -0.05,
        1,
        0.01,
        "em",
        name="Translation word spacing",
    ),
    number(
        LETTERS,
        "heading-tracking",
        "Heading letters",
        -0.01,
        -0.03,
        0.3,
        0.005,
        "em",
        name="Heading letter spacing",
    ),
    select(
        FACES, "bo-family", "Tibetan", "Noto Serif Tibetan", ["Noto Serif Tibetan"], name="Tibetan typeface"
    ),
    number(FACES, "bo-weight", "Tibetan weight", 400, 100, 900, 100, "", name="Tibetan weight"),
    select(
        FACES, "target-family", "Translation", "Lora", ["Lora", "EB Garamond"], name="Translation typeface"
    ),
    number(FACES, "target-weight", "Translation weight", 400, 400, 700, 100, "", name="Translation weight"),
    select(FACES, "phonetic-family", "Phonetics", "Lora", ["Lora", "EB Garamond"], name="Phonetics typeface"),
    number(FACES, "phonetic-weight", "Phonetics weight", 400, 400, 700, 100, "", name="Phonetics weight"),
    select(FACES, "heading-family", "Headings", "Lora", ["Lora", "EB Garamond"], name="Headings typeface"),
    number(FACES, "heading-weight", "Headings weight", 500, 400, 700, 100, "", name="Headings weight"),
    select(FACES, "rubric-family", "Rubrics", "Lora", ["Lora", "EB Garamond"], name="Rubrics typeface"),
    select(
        FACES,
        "rubric-style",
        "Rubrics style",
        "italic",
        ["italic", "normal"],
        name="Rubrics style",
        keyword=True,
    ),
    number(FACES, "rubric-weight", "Rubrics weight", 400, 400, 700, 100, "", name="Rubrics weight"),
    number(
        EMPHASIS,
        "phonetic-emphasis",
        "Phonetics",
        0.72,
        0.3,
        1,
        0.02,
        "",
        name="Phonetics foreground intensity",
    ),
    number(
        EMPHASIS, "rubric-emphasis", "Rubrics", 0.8, 0.3, 1, 0.02, "", name="Rubrics foreground intensity"
    ),
    # The page belongs to a publication alone, so it is set in Publish.
    number(PAGE, "paper-width", "Paper width", 148, 50, 550, 1, "mm", name="Paper width", scope=PRINT),
    number(PAGE, "paper-height", "Paper height", 210, 60, 550, 1, "mm", name="Paper height", scope=PRINT),
    number(PAGE, "margin-top", "Top margin", 18, 0, 100, 1, "mm", name="Top margin", scope=PRINT),
    number(PAGE, "margin-bottom", "Bottom margin", 20, 0, 100, 1, "mm", name="Bottom margin", scope=PRINT),
    number(PAGE, "margin-left", "Left margin", 18, 0, 100, 1, "mm", name="Left margin", scope=PRINT),
    number(PAGE, "margin-right", "Right margin", 18, 0, 100, 1, "mm", name="Right margin", scope=PRINT),
    select(
        PAGE,
        "running-header",
        "Running header",
        "none",
        ["title", "edition", "none"],
        name="Running header",
        scope=PRINT,
    ),
    select(
        PAGE,
        "running-footer",
        "Running footer",
        "none",
        ["title", "edition", "none"],
        name="Running footer",
        scope=PRINT,
    ),
    select(
        PAGE,
        "page-numbers",
        "Page numbers",
        "outside",
        ["outside", "center", "none"],
        name="Page numbers",
        scope=PRINT,
    ),
    number(
        LAYOUT,
        "source-width",
        "Source column share",
        48,
        25,
        70,
        1,
        "%",
        name="Source column share",
        scope=SCREEN,
    ),
    number(
        LAYOUT,
        "target-width",
        "Target column measure",
        620,
        280,
        1000,
        name="Target column measure",
        scope=SCREEN,
    ),
    number(
        LAYOUT,
        "workspace-width",
        "Maximum workspace width",
        1680,
        960,
        2400,
        name="Maximum workspace width",
        scope=SCREEN,
    ),
    # A publication read on a screen keeps to this line length; on paper the page and its margins set it.
    number(LAYOUT, "reader-measure", "Reader line length", 700, 280, 1600, name="Reader line length"),
    number(LAYOUT, "inspector-width", "Inspector width", 350, 280, 640, name="Inspector width", scope=SCREEN),
    number(LAYOUT, "gutter", "Column gutter", 36, 16, 96, name="Column gutter", scope=SCREEN),
    number(LAYOUT, "row-padding", "Row padding", 22, 8, 52, name="Row padding", scope=SCREEN),
    number(
        LAYOUT,
        "preview-lines",
        "Note preview lines",
        4,
        1,
        20,
        1,
        "",
        name="Note preview lines",
        scope=SCREEN,
    ),
    select(
        INTERFACE,
        "ui-family",
        "Font family",
        "system-ui",
        ["system-ui", "Lora", "EB Garamond"],
        name="Interface font family",
        scope=SCREEN,
    ),
    number(INTERFACE, "ui-size", "Text size", 13, 12, 18, name="Interface text size", scope=SCREEN),
    number(
        INTERFACE, "label-weight", "Label weight", 500, 400, 700, 100, "", name="Label weight", scope=SCREEN
    ),
    number(INTERFACE, "control-height", "Control height", 32, 28, 52, name="Control height", scope=SCREEN),
    number(
        INTERFACE,
        "density",
        "Interface spacing",
        1,
        0.8,
        1.5,
        0.05,
        "",
        name="Interface spacing",
        scope=SCREEN,
    ),
    number(INTERFACE, "icon-size", "Icon size", 20, 14, 24, name="Icon size", scope=SCREEN),
    number(
        INTERFACE, "focus-ring", "Focus ring thickness", 2, 1, 4, name="Focus ring thickness", scope=SCREEN
    ),
    # Dark is the designed state (spec §20.1); daylight derives a light page from the same three colours.
    select(PALETTE, "theme", "Theme", "dark", ["dark", "daylight", "system"], name="Theme", scope=SCREEN),
    *[
        Parameter(
            group=PALETTE,
            key=key,
            label=label,
            name=label + " colour",
            type="color",
            unit="",
            default=value,
            css="--" + key,
            scope=scope,
        )
        for key, label, value, scope in [
            ("background", "Background", "#262421", EVERYWHERE),
            ("foreground", "Foreground", "#E0DBD2", EVERYWHERE),
            ("accent", "Accent", "#B8913A", SCREEN),
        ]
    ],
    number(
        PALETTE,
        "muted-contrast",
        "Muted foreground intensity",
        0.65,
        0.5,
        0.9,
        0.01,
        "",
        name="Muted foreground intensity",
        scope=SCREEN,
    ),
    number(
        PALETTE,
        "accent-lift",
        "Accent text lightening",
        0.2,
        0,
        0.8,
        0.02,
        "",
        name="Accent text lightening",
        scope=SCREEN,
    ),
    number(
        PALETTE,
        "surface-lift",
        "Surface lightening",
        0.035,
        0,
        0.12,
        0.005,
        "",
        name="Surface lightening",
        scope=SCREEN,
    ),
    number(
        PALETTE,
        "border-strength",
        "Border intensity",
        0.12,
        0.05,
        0.3,
        0.01,
        "",
        name="Border intensity",
        scope=SCREEN,
    ),
    number(
        PALETTE,
        "selection-intensity",
        "Selection intensity",
        0.38,
        0.15,
        0.7,
        0.01,
        "",
        name="Selection intensity",
        scope=SCREEN,
    ),
    number(PALETTE, "radius", "Corner radius", 4, 0, 16, name="Corner radius", scope=SCREEN),
    number(
        PALETTE,
        "shadow-intensity",
        "Shadow intensity",
        0.3,
        0,
        0.7,
        0.05,
        "",
        name="Shadow intensity",
        scope=SCREEN,
    ),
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
                fail("SCHEMA_INVALID", f"{parameter.name} is outside its supported range.")
        elif parameter.type == "color":
            if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                fail("SCHEMA_INVALID", f"{parameter.name} must be a six-digit hex color.")
        elif parameter.type == "select" and value not in parameter.options:
            fail("SCHEMA_INVALID", f"{parameter.name} is not an available option.")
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


def current(values: dict, *, check_layout=True):
    """Stored or captured values as the current registry reads them, every control filled: a retired control's
    value, which an earlier capture keeps, is left out rather than refused."""
    if isinstance(values, dict):
        values = {key: value for key, value in values.items() if key in INDEX}
    return validate(values, partial=False, check_layout=check_layout)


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
