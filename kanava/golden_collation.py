"""Collate Tibetan syllables while preserving exact witness and edition offsets."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher

from .errors import fail

# Delimiters, page labels and whitespace are evidence in the retained sources.
# Only lexical syllables participate in alignment.
SYLLABLE = re.compile(r"[\u0f40-\u0f6c\u0f71-\u0fbc]+")
PROFILE = "tibetan-syllables-nfc/1"


@dataclass(frozen=True)
class WitnessText:
    witness_id: str
    text: str
    syllables: list[str]
    offsets: list[int]

    @classmethod
    def from_text(cls, witness_id: str, text: str):
        matches = list(SYLLABLE.finditer(text))
        return cls(
            witness_id,
            text,
            [unicodedata.normalize("NFC", m[0]) for m in matches],
            [m.start() for m in matches] + [len(text)],
        )


@dataclass(frozen=True)
class Alignment:
    witness: WitnessText
    before: dict[int, int]
    after: dict[int, int]
    changed: list[tuple[int, int]]

    @classmethod
    def compare(cls, base: WitnessText, witness: WitnessText):
        matcher = SequenceMatcher(None, base.syllables, witness.syllables)
        before, after, changed = {}, {}, []
        matched = 0
        for tag, start, end, other_start, other_end in matcher.get_opcodes():
            if tag == "equal":
                matched += end - start
                for index in range(start, end + 1):
                    offset = other_start + index - start
                    before.setdefault(index, offset)
                    after.setdefault(index, offset)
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
                f"{witness.witness_id} does not align reliably with the base. Check its extent and recension.",
            )
        return cls(witness, before, after, changed)


def collate(base: WitnessText, others: list[WitnessText]) -> list[dict]:
    """Group overlapping edits and retain each witness's actual slice, including omissions."""
    alignments = [Alignment.compare(base, witness) for witness in others]
    ranges = sorted((start, end) for alignment in alignments for start, end in alignment.changed)
    combined: list[tuple[int, int]] = []
    for start, end in ranges:
        if combined and start <= combined[-1][1]:
            combined[-1] = (combined[-1][0], max(end, combined[-1][1]))
        else:
            combined.append((start, end))

    def attestation(witness, start, end):
        lo, hi = witness.offsets[start], witness.offsets[end]
        return {"witness_id": witness.witness_id, "start": lo, "end": hi, "text": witness.text[lo:hi]}

    variants = []
    for start, end in combined:
        initial = attestation(base, start, end)
        readings = {tuple(base.syllables[start:end]): {"text": initial["text"], "attestations": [initial]}}
        for alignment in alignments:
            lo, hi = alignment.before[start], alignment.after[end]
            excerpt = attestation(alignment.witness, lo, hi)
            key = tuple(alignment.witness.syllables[lo:hi])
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


def edition_text(base: str, variants: list[dict], decisions: dict) -> tuple[str, list[dict]]:
    """Apply attested selections and map every variant onto the resulting source."""
    pieces, mapped, cursor, length = [], [], 0, 0
    for variant in variants:
        start, end = variant["start"], variant["end"]
        reading = decisions.get(str(variant["variant_id"]), {}).get("reading", 0)
        prefix, chosen = base[cursor:start], variant["readings"][reading]["text"]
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
