"""Select exact pinned git-show blobs into three portable owner-local packages.

No checkout writes, release regeneration, translation, network, or library access.
All content interpretation and validation belongs to kanava.completed_series.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
from pathlib import Path

from kanava.completed_series import DTG_READING, manifest_pair_ids, required_assets
from kanava.completed_series_spec import (
    COMMON_FILES,
    DTG_EXTRA,
    PINNED_FILES,
    POLICY_PATHS,
    POLICY_REV,
    SPECS,
)
from kanava.completed_series_transport import SELECTION_PATH, TRANSPORT_PATH, resolve_assets

TEXT_SUFFIXES = {".md", ".json", ".jsonl", ".csv", ".tsv", ".txt", ".sha256"}


def show(repo, revision, path):
    return subprocess.check_output(
        ["git", "-C", str(repo), "show", f"{revision}:{path}"], stderr=subprocess.PIPE
    )


def tree(repo, revision, directory):
    """Git show of tree objects is the only inventory/read operation."""
    entries = show(repo, revision, directory).decode().split("\n\n", 1)[1].splitlines()
    for name in entries:
        path = directory + name
        if name.endswith("/"):
            if name not in {"tools/", "images/", "assets/", "recovery/"}:
                yield from tree(repo, revision, path)
        elif Path(path).suffix in TEXT_SUFFIXES:
            yield path


def build(source_root, policy_repo, adapter, *, resolve_local_lfs=False):
    spec = SPECS[adapter]
    repo = Path(source_root) / spec["repo"]
    revision = spec["revision"]
    selected = set(COMMON_FILES) | set(PINNED_FILES[adapter])
    omitted = []
    for root in spec["roots"]:
        for p in tree(repo, revision, root):
            if (
                adapter == "pearls-v1"
                and p.startswith("translations/")
                and Path(p).name in {"reading.md", "bilingual.md"}
            ):
                original = show(repo, revision, p)
                omitted.append(
                    {
                        "git_path": p,
                        "git_commit": revision,
                        "sha256": hashlib.sha256(original).hexdigest(),
                        "bytes": len(original),
                        "reason": (
                            "Redundant generated reader; current authored chapters and aggregate retained."
                        ),
                    }
                )
            else:
                selected.add(p)
    if adapter == "root-v1":
        selected.update(DTG_EXTRA + [DTG_READING])
    files = {p: show(repo, revision, p) for p in sorted(selected)}
    assets = required_assets(files, adapter)
    for path in assets:
        files[path] = show(repo, revision, path)
    resolve_assets(files, repo, revision, assets, resolve_local_lfs=resolve_local_lfs)
    if omitted:
        files[SELECTION_PATH] = json.dumps(
            {"schema": "kanava-series-selection/1", "source_repository": spec["repo"], "omitted": omitted},
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    for path in POLICY_PATHS:
        files["policy/" + path] = show(policy_repo, POLICY_REV, path)
    if sum(map(len, files.values())) > 64 * 1024 * 1024:
        raise ValueError(f"{adapter} exceeds the 64 MiB raw package bound")
    manifest = {
        "schema": "kanava-completed/1",
        "profile": "paired-text/2",
        "adapter": adapter,
        "title": spec["title"],
        "source_revision": revision,
        "source": "paired/source.md",
        "translation": "paired/translation.md",
        **{
            key: spec[key]
            for key in [
                "plan",
                "golden",
                "coverage",
                "notes",
                "note_document",
                "source_layers",
                "supplements",
            ]
        },
        "historical_notes": sorted(
            p
            for p in selected
            if ("/releases/" in p and p.endswith(("/notes.json", "/edition.json"))) or p in DTG_EXTRA[:1]
        ),
        "evidence": sorted(
            p
            for p in selected
            if any(word in p.upper() for word in ["REVIEW", "HANDOFF", "DECISIONS", "USAGE", "PROPOSAL"])
        )
        + [p for p in [TRANSPORT_PATH, SELECTION_PATH] if p in files],
        "local_context": COMMON_FILES,
        "pair_ids": manifest_pair_ids(files, adapter),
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
            {"path": p, "sha256": hashlib.sha256(raw).hexdigest(), "data": base64.b64encode(raw).decode()}
            for p, raw in sorted(files.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--policy-repo", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--resolve-local-lfs",
        action="store_true",
        help="Read existing pinned LFS objects only; verify SHA-256 and size; never fetch.",
    )
    parser.add_argument(
        "--replace-staging",
        action="store_true",
        help="Replace the three named package outputs and receipts in the staging directory.",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for adapter, spec in SPECS.items():
        path = args.output_dir / (spec["repo"] + ".json")
        receipt_path = path.with_suffix(".receipt.json")
        if (path.exists() or receipt_path.exists()) and not args.replace_staging:
            raise FileExistsError(f"Refusing to overwrite {path} or its receipt")
        package = build(args.source_root, args.policy_repo, adapter, resolve_local_lfs=args.resolve_local_lfs)
        raw = json.dumps(package, ensure_ascii=False, sort_keys=True).encode()
        if len(raw) > 64 * 1024 * 1024:
            raise ValueError(f"{adapter} exceeds the 64 MiB serialized package bound")
        path.write_bytes(raw)
        receipt = {
            "package": str(path),
            "package_sha256": hashlib.sha256(raw).hexdigest(),
            "adapter": adapter,
            "source_revision": spec["revision"],
            "policy_revision": POLICY_REV,
            "file_count": len(package["files"]),
            "package_bytes": len(raw),
            "file_hashes": {f["path"]: f["sha256"] for f in package["files"]},
            "original_hashes": {
                f["path"]: f["sha256"]
                for f in package["files"]
                if f["path"] not in {TRANSPORT_PATH, SELECTION_PATH}
            },
            "transport_hashes": {
                f["path"]: f["sha256"]
                for f in package["files"]
                if f["path"] in {TRANSPORT_PATH, SELECTION_PATH}
            },
            "validation": "built; backend inspection required",
        }
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({k: v for k, v in receipt.items() if not k.endswith("hashes")}), flush=True)


if __name__ == "__main__":
    main()
