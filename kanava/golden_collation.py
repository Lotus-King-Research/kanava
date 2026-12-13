"""Collate Tibetan syllables while preserving exact witness and edition offsets."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher

from .errors import fail

# Delimiters, page labels and whitespace are evidence in the retained sources.
# Only lexical syllables participate in alignment.
SYLLABLE = re.compile(r"ༀ|[\u0f40-\u0f6c\u0f71-\u0fbc]+")
LETTER = re.compile(r"[\u0f40-\u0f6c\u0f71-\u0fbc]")
PROFILE = "tibetan-syllables-nfc/2"
LEGACY_PROFILE = "tibetan-syllables-nfc/1"
TSHEG = ("་", "༌")
LINE_BREAK = re.compile(r"\s*\n\s*")
# A tsheg keyed twice, or a space keyed after one inside a word: a witness's slips, never its spelling.
DOUBLED_TSHEG = re.compile(r"(?<=[\u0f0b\u0f0c])[\u0f0b\u0f0c]+")
SPACED_TSHEG = re.compile(r"(?<=[\u0f0b\u0f0c])[ \u00a0]+(?=[\u0f40-\u0f6c\u0f71-\u0fbc])")
# What joins one word to the next: tsheg, shad and the like, and spaces (not the head marks ༄༅).
JOINING = re.compile(r"[\u0f0b-\u0f12\u0f14\s]")


def reading_form(readings: list[dict]) -> str | None:
    """
    How the readings at a variant differ when they spell the very same letters: "encoding" (ༀ against ཨོཾ,
    the same syllable written with other code points), "spacing" (only a space differs, as after a
    visarga) or "division" (the syllables are divided differently, a tsheg added or left out). None when
    the letters themselves differ. The readings stay separate either way: which form the edition prints
    is still the editor's choice.
    """
    forms = [unicodedata.normalize("NFC", reading["text"]).replace("ༀ", "ཨོཾ") for reading in readings]
    if len(forms) < 2 or len({"".join(LETTER.findall(form)) for form in forms}) > 1:
        return None
    if len(set(forms)) == 1:
        return "encoding"
    if len({re.sub(r"\s+", "", form) for form in forms}) == 1:
        return "spacing"
    return "division"


def in_base_layout(text: str, base: str) -> str:
    """
    A witness's reading as the edition prints it: the witness's letters and punctuation, set in the base
    text's spacing and lines. A witness's line breaks are only where its own page or paragraph ended, so
    none comes into the edition with its reading: inside the reading one becomes a space, or nothing after
    a tsheg. At the reading's end the base's own spacing stands (its space, or the break between its
    paragraphs); where the base has none there, a space after a shad stays and nothing follows a tsheg. A
    tsheg the witness keyed twice prints once, and a space it keyed after a tsheg, inside a word, not at
    all (The Excellent Path's variant 125: Beijing's བྱ་་, as Chengdu reads it, བྱ་).
    """
    core = text.rstrip()
    trail = text[len(core) :]

    def unbroken(match):
        before = core[match.start() - 1] if match.start() else ""
        return "" if not before or before in TSHEG else " "

    core = SPACED_TSHEG.sub("", DOUBLED_TSHEG.sub("", LINE_BREAK.sub(unbroken, core)))
    if not trail or core.endswith(TSHEG):
        return core
    base_trail = base[len(base.rstrip()) :]
    return core + (base_trail or (" " if "\n" in trail else trail))


def laid_out(variant: dict) -> dict:
    """
    The variant with each witness's reading in the base's layout (in_base_layout), as choosing it puts it
    in the edition. The base's own reading, first, and every witness's exact text stay as they are.
    """
    base, *others = variant["readings"]
    laid = [{**reading, "text": in_base_layout(reading["text"], base["text"])} for reading in others]
    return variant | {"readings": [base, *laid]}


def joint_before(text: str, at: int) -> str:
    """The tsheg, shad and spaces that join the words before offset `at` to the word that starts there."""
    start = at
    while start and JOINING.match(text[start - 1]):
        start -= 1
    return text[start:at]


def with_joints(variant: dict, texts: dict[str, str], base_id: str) -> dict:
    """
    An insertion (words the base has not) joins the word before it as each witness writes it: where a
    witness runs its syllables on with a tsheg, the edition prints a tsheg there, not the shad the base
    ends that word with (The Excellent Path's variant 35: Beijing's མེད་དོ། །, never མེད། དོ། །). Each
    reading then carries the `joint` the edition prints before it, in the base's layout (in_base_layout);
    the base's own reading, and a reading with no witness, the base's. Where every witness joins as the
    base does, by the same marks, the variant stays as it is.
    """
    if variant["start"] != variant["end"] or base_id not in texts:
        return variant
    base = joint_before(texts[base_id], variant["start"])
    joints = [base]
    for reading in variant["readings"][1:]:
        first = next((a for a in reading["attestations"] if a["witness_id"] in texts), None)
        own = joint_before(texts[first["witness_id"]], first["start"]) if first else base
        same = "".join(own.split()) == "".join(base.split())
        joints.append(base if same else in_base_layout(own, base))
    if not base or all(joint == base for joint in joints):
        return variant
    readings = [
        reading | {"joint": joint} for reading, joint in zip(variant["readings"], joints, strict=True)
    ]
    return variant | {"readings": readings}


@dataclass(frozen=True)
class WitnessText:
    witness_id: str
    text: str
    syllables: list[str]
    offsets: list[int]
    ends: list[int]

    @classmethod
    def from_text(cls, witness_id: str, text: str):
        matches = list(SYLLABLE.finditer(text))
        return cls(
            witness_id,
            text,
            [unicodedata.normalize("NFC", m[0]) for m in matches],
            [m.start() for m in matches] + [len(text)],
            [m.end() for m in matches],
        )

    def alignment_keys(self):
        # Both spellings anchor the same syllable. Their exact forms remain separate readings.
        return ["ༀ" if syllable == "ཨོཾ" else syllable for syllable in self.syllables]

    def separator(self, index):
        return self.text[self.ends[index - 1] : self.offsets[index]] if index else ""


@dataclass(frozen=True)
class Alignment:
    witness: WitnessText
    before: dict[int, int]
    after: dict[int, int]
    changed: list[tuple[int, int]]

    @classmethod
    def compare(cls, base: WitnessText, witness: WitnessText):
        matcher = SequenceMatcher(None, base.alignment_keys(), witness.alignment_keys())
        before, after, changed = {}, {}, []
        matched = 0
        for tag, start, end, other_start, other_end in matcher.get_opcodes():
            if tag == "equal":
                matched += end - start
                for index in range(start, end + 1):
                    offset = other_start + index - start
                    before.setdefault(index, offset)
                    after.setdefault(index, offset)
                    if index < end and base.syllables[index] != witness.syllables[offset]:
                        changed.append((index, index + 1))
            elif tag == "insert":
                before[start], after[start] = other_start, other_end
                changed.append((start, end))
            else:
                before.setdefault(start, other_start)
                after.setdefault(start, other_start)
                before.setdefault(end, other_end)
                after.setdefault(end, other_end)
                changed.append((start, end))
        if not matched or 2 * matched / (len(base.syllables) + len(witness.syllables)) < 0.6:
            fail(
                "WITNESS_ALIGNMENT",
                f"{witness.witness_id} does not align reliably with the base. "
                "Check its extent and recension.",
            )
        return cls(witness, before, after, changed)


def collate(base: WitnessText, others: list[WitnessText]) -> list[dict]:
    """Group overlapping edits and retain each witness's actual slice, including omissions."""
    alignments = [Alignment.compare(base, witness) for witness in others]
    ranges = sorted((start, end) for alignment in alignments for start, end in alignment.changed)
    combined: list[tuple[int, int]] = []
    for start, end in ranges:
        if combined and (start < combined[-1][1] or combined[-1] == (start, end)):
            combined[-1] = (combined[-1][0], max(end, combined[-1][1]))
        else:
            combined.append((start, end))

    def attestation(witness, start, end, keep_separator):
        lo, hi = witness.offsets[start], witness.offsets[end]
        if keep_separator and start:
            lo = witness.ends[start - 1]
        return {"witness_id": witness.witness_id, "start": lo, "end": hi, "text": witness.text[lo:hi]}

    variants = []
    for index, (start, end) in enumerate(combined):
        slices = []
        for alignment in alignments:
            if start == end:
                lo, hi = alignment.before[start], alignment.after[end]
            else:
                # Insertions at an edge form their own site and contribute their own slice.
                lo, hi = alignment.after[start], alignment.before[end]
            slices.append((alignment.witness, lo, hi))
        keep_separator = (
            0 < start < end
            and (index == 0 or combined[index - 1][1] < start)
            and any(lo == hi and witness.separator(lo) != base.separator(start) for witness, lo, hi in slices)
        )
        initial = attestation(base, start, end, keep_separator)
        readings = {tuple(base.syllables[start:end]): {"text": initial["text"], "attestations": [initial]}}
        for witness, lo, hi in slices:
            excerpt = attestation(witness, lo, hi, keep_separator)
            key = tuple(witness.syllables[lo:hi])
            readings.setdefault(key, {"text": excerpt["text"], "attestations": []})["attestations"].append(
                excerpt
            )
        if len(readings) > 1:
            variants.append(
                {
                    "variant_id": len(variants) + 1,
                    "start": initial["start"],
                    "end": initial["end"],
                    "readings": list(readings.values()),
                }
            )
    return variants


def agreed_attestations(
    base: WitnessText, others: list[WitnessText], variants: list[dict], first: int, last: int, end: int
) -> list[dict]:
    """
    Where each witness has base syllables [first, last), words the collation found no variant in, up to
    base offset `end` (the next syllable's start, or the separator a variant there holds). The collation's
    last variant before them anchors each witness: past it, every witness spells the base syllable for
    syllable until the next variant. A witness that does not, from that anchor, is left out rather than
    placed by guess.
    """
    start = base.offsets[first]
    anchor = None
    for variant in variants:
        if variant["end"] > start:
            break
        anchor = variant
    origin = bisect_left(base.offsets, anchor["end"]) if anchor else 0
    held = (
        {a["witness_id"]: a["end"] for reading in anchor["readings"] for a in reading["attestations"]}
        if anchor
        else {}
    )
    whole = end == base.offsets[last]
    found = [{"witness_id": base.witness_id, "start": start, "end": end, "text": base.text[start:end]}]
    for witness in others:
        if anchor and witness.witness_id not in held:
            continue
        at = bisect_left(witness.offsets, held[witness.witness_id]) if anchor else 0
        lo, hi = at + first - origin, at + last - origin
        if hi > len(witness.syllables) or witness.syllables[at:hi] != base.syllables[origin:last]:
            continue
        lo, hi = witness.offsets[lo], witness.offsets[hi] if whole else witness.ends[hi - 1]
        found.append({"witness_id": witness.witness_id, "start": lo, "end": hi, "text": witness.text[lo:hi]})
    return found


def edition_text(base: str, variants: list[dict], decisions: dict) -> tuple[str, list[dict]]:
    """Apply attested selections and map every variant onto the resulting source."""
    pieces, mapped, cursor, length = [], [], 0, 0
    for variant in variants:
        start, end = variant["start"], variant["end"]
        reading = decisions.get(str(variant["variant_id"]), {}).get("reading", 0)
        prefix, chosen = base[cursor:start], variant["readings"][reading]["text"]
        # An insertion chosen with its witness's joint (with_joints) takes it in place of the base's.
        joint, base_joint = variant["readings"][reading].get("joint"), variant["readings"][0].get("joint")
        if joint is not None and base_joint and prefix.endswith(base_joint):
            prefix = prefix[: len(prefix) - len(base_joint)] + joint
        pieces.extend((prefix, chosen))
        lo = length + len(prefix)
        length = lo + len(chosen)
        mapped.append(
            {**variant, "base_start": start, "base_end": end, "start": lo, "end": length, "reading": reading}
        )
        cursor = end
    return "".join(pieces) + base[cursor:], mapped


def passage_variants(variants, start: int, end: int, source_length: int) -> list[dict]:
    """Project evidence into an exact passage, including a terminal insertion."""
    ends = [variant["end"] for variant in variants]
    first = bisect_right(ends, start)
    # A zero-width reading at the first scalar belongs to this passage.
    while first and variants[first - 1]["start"] == variants[first - 1]["end"] == start:
        first -= 1
    selected = []
    for index in range(first, len(variants)):
        variant = variants[index]
        lo, hi = variant["start"], variant["end"]
        if lo > end or (lo == end and end != source_length):
            break
        selected.append(
            {**variant, "passage_start": max(start, lo) - start, "passage_end": min(end, hi) - start}
        )
    return selected
