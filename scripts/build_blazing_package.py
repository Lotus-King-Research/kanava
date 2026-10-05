"""Read two pinned Git snapshots into portable JSON. Writes no library or source repo.

Use `kanava agent completed-inspect`, `completed-validate`, then `completed-import`
against the supported backend. This adapter only maps and retains input files.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import posixpath
import re
import subprocess
from pathlib import Path

SOURCE_REV = "49924adc6a9ddc27abcc34deb18dd35d09e7c337"
POLICY_REV = "882454cb2576d0b2529296bd7a3a7c87371ab4cf"


def build(source_repo, policy_repo):
    def show(repo, rev, path):
        return subprocess.check_output(["git", "-C", str(repo), "show", f"{rev}:{path}"])

    paths = subprocess.check_output(
        ["git", "-C", str(source_repo), "ls-tree", "-r", "--name-only", SOURCE_REV], text=True
    ).splitlines()
    selected = [
        p
        for p in paths
        if (
            p.startswith(("paired/", "translations/", "golden/"))
            and p.endswith((".md", ".json", ".jsonl", ".csv"))
        )
        or p
        in {
            "AGENTS.md",
            "DECISIONS.md",
            "FORMAT.md",
            "PROJECT-STATUS.md",
            "editions/REGISTER.csv",
            "diplomatic/HANDOFF.md",
        }
    ]
    files = {p: show(source_repo, SOURCE_REV, p) for p in selected}
    golden = [json.loads(line) for line in files["golden/reading.jsonl"].decode().splitlines()]
    layers = json.loads(files["golden/source-layers.json"])
    assets = {e["path"] for obj in [*golden, *layers.get("annotations", [])] for e in obj.get("evidence", [])}
    for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", files["golden/SOURCE-SUPPLEMENTS.md"].decode()):
        assets.add(posixpath.normpath(posixpath.join("golden", link)))
    for path in sorted(assets):
        files[path] = show(source_repo, SOURCE_REV, path)
    policy_paths = [
        "AGENTS.md",
        "DECISIONS.md",
        "FORMAT.md",
        "PROJECT-STATUS.md",
        "translations/HANDOFF.md",
        "guidelines/tibetan_translation_standard_v2.md",
        "glossary/expanded_tibetan_english_glossary.csv",
    ]
    for path in policy_paths:
        files["policy/" + path] = show(policy_repo, POLICY_REV, path)
    plan = json.loads(files["translations/PAIR-PLAN.json"])
    manifest = {
        "schema": "kanava-completed/1",
        "profile": "paired-text/2",
        "title": "Blazing Lamp",
        "source_revision": SOURCE_REV,
        "source": "paired/source.md",
        "translation": "paired/translation.md",
        "plan": "translations/PAIR-PLAN.json",
        "golden": "golden/reading.jsonl",
        "coverage": "paired/coverage.json",
        "notes": "translations/notes.json",
        "note_document": "translations/NOTES.md",
        "historical_notes": sorted(
            p for p in files if p.startswith("translations/releases/") and p.endswith("/notes.json")
        ),
        "source_layers": "golden/source-layers.json",
        "supplements": "golden/SOURCE-SUPPLEMENTS.md",
        "evidence": [
            "AGENTS.md",
            "FORMAT.md",
            "DECISIONS.md",
            "PROJECT-STATUS.md",
            "translations/HANDOFF.md",
            "translations/DECISIONS.md",
            "translations/USAGE.md",
            "translations/REVIEW.md",
        ],
        "pair_ids": [p["id"] for p in plan],
        "policy": {
            "name": "Tibetan translation standard 2.1.0 · P1/P2/P3",
            "revision": POLICY_REV,
            "glossary": "policy/glossary/expanded_tibetan_english_glossary.csv",
            "standard": "policy/guidelines/tibetan_translation_standard_v2.md",
            "context": ["policy/AGENTS.md", "policy/DECISIONS.md", "policy/translations/HANDOFF.md"],
        },
    }
    return {
        "manifest": manifest,
        "files": [
            {"path": p, "sha256": hashlib.sha256(data).hexdigest(), "data": base64.b64encode(data).decode()}
            for p, data in sorted(files.items())
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-repo", type=Path, required=True)
    parser.add_argument("--policy-repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(build(args.source_repo, args.policy_repo), ensure_ascii=False, sort_keys=True)
    )
