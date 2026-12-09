"""Finite grammar, corruption and real pinned-package checks; no service/remote access."""

import base64
import json
import os
import re
from pathlib import Path

import pytest

from kanava.completed_contracts import CompletedPackage
from kanava.completed_packages import native_inputs
from kanava.completed_series import _mtp, document, validate_series
from kanava.completed_series_dtg import REVIEW_PATH, review_id, split_relationships
from kanava.completed_series_markdown import containers, image_path, prose
from kanava.completed_series_spec import PINNED_FILES, SPECS
from kanava.completed_series_transport import (
    POINTER_ROOT,
    TRANSPORT_PATH,
    cached_payload,
    parse_pointer,
    resolve_assets,
    validate_transport,
)
from kanava.errors import KanavaError
from kanava.integrity import digest

STAGING = Path(os.environ.get("KANAVA_SERIES_STAGING", "/private/tmp/kanava-series-staging"))


def header():
    return "---\nschema: paired-text/2\ntext-id: test\nlanguage: bo\nedition: fixed\n---\n\n"


def test_mtp_framing_preserves_first_empty_object():
    text = (
        header()
        + "<!-- pair: MTP-000001 | golden: A B | role: source_metadata | format: prose -->\n\n\n ༄༡ \n"
    )
    _, pairs, _ = containers(text, "source.md", "pearls-v1", source=True)
    assert pairs[0]["markdown"] == "\n ༄༡ "
    assert text[pairs[0]["container_start"] : pairs[0]["container_end"]] == "\n ༄༡ "


def test_dtg_wrappers_empty_and_nonnumeric_source_order():
    text = header() + (
        '# Work\n\n## Chapter 1\n\n<a id="dtg-002661"></a>\n\n<!-- pair: DTG-002661 | golden: A | roles: '
        'main_text | part: chapter-01 | format: verse -->\n ཀ \n\n<!-- /pair -->\n\n<a id="dtg-000011"></'
        'a>\n\n<!-- pair: DTG-000011 | golden: B | roles: joined_anchor | part: chapter-01 | format: '
        'prose -->\n\n<!-- /pair -->\n'
    )
    _, pairs, _ = containers(text, "source.md", "root-v1", source=True)
    assert [p["id"] for p in pairs] == ["DTG-002661", "DTG-000011"]
    assert [p["markdown"] for p in pairs] == [" ཀ \n", ""]
    assert pairs[0]["heading"] == "Chapter 1"
    assert pairs[1]["heading"] is None


def test_native_marks_repeated_calls_code_and_image_links():
    rendered = prose(
        "*Precious*[^N-1] and **clear**[^N-1] `ཀ` [page](https://github.com/Lotus-King-Translation/Mu-Tig-Phreng-Ba/blob/main/evidence/golden/01/00427.png)",
        "paired/translation.md",
        note_ids={"N-1"},
    )
    assert rendered["text"] == "Precious and clear ཀ page"
    assert [c["offset"] for c in rendered["calls"]] == [8, 18]
    assert [c["note_id"] for c in rendered["calls"]] == ["N-1", "N-1"]
    assert [m["kind"] for m in rendered["marks"]] == ["italic", "bold"]
    assert (
        image_path(
            "https://github.com/Lotus-King-Translation/Mu-Tig-Phreng-Ba/blob/main/evidence/golden/01/00427.png",
            "paired/translation.md",
            "Mu-Tig-Phreng-Ba",
        )
        == "evidence/golden/01/00427.png"
    )


@pytest.mark.parametrize("text", ["x[^missing]", "<script>x</script>", "*unclosed", "[bad](javascript:bad)"])
def test_unsupported_native_prose_rejected(text):
    with pytest.raises(KanavaError):
        prose(text, "pair")


@pytest.fixture(scope="module")
def packages():
    if not all((STAGING / (s["repo"] + ".json")).exists() for s in SPECS.values()):
        pytest.skip("Build the three actual pinned packages for source integration checks.")
    return {
        adapter: CompletedPackage.model_validate_json((STAGING / (s["repo"] + ".json")).read_bytes())
        for adapter, s in SPECS.items()
    }


def raw_files(package):
    return {f.path: base64.b64decode(f.data) for f in package.files}


@pytest.fixture(scope="module")
def checked_packages(packages):
    return {adapter: validate_series(package) for adapter, package in packages.items()}


@pytest.mark.parametrize("adapter", ["tashi-v1", "pearls-v1", "root-v1"])
def test_actual_packages(adapter, packages, checked_packages):
    package = packages[adapter]
    checked = checked_packages[adapter]
    assert len(native_inputs(package, checked)) == SPECS[adapter]["counts"][0]
    assert [checked["summary"][k] for k in ["pairs", "golden_objects", "notes"]] == SPECS[adapter]["counts"]
    assert checked["files"] == raw_files(package)
    for pair in checked["pairs"]:
        assert pair["source_sha256"] == digest(pair["source"])
        for container in [pair["source_container"], pair["target_container"]]:
            text = checked["files"][container["path"]].decode()
            assert text[container["container_start"] : container["container_end"]] == container["markdown"]
    assert all(n["body"] and n["status"] == "open-review-flag" for n in checked["notes"])
    if adapter == "tashi-v1":
        title = checked["pairs"][1]
        assert title["source"] == "" and title["source_content"]["kind"] == "image"
        assert title["source_content"]["assets"]
    elif adapter == "root-v1":
        assert (
            digest(checked["files"]["paired/translation.md"])
            == "aaab16250bfb25a835a32e3ffb79ba8d946e07b2aa3b1ba251b1c1b62f68ae79"
        )
        assert checked["pairs"][9]["id"] == "DTG-002661"
        assert len([p for p in checked["pairs"] if p["source_content"]["heading"]]) == 7
        assert any(p["source"] == "" for p in checked["pairs"])
        joined = next(p for p in checked["pairs"] if p["id"] == "DTG-002666")
        assert joined["source"] == "\n" and joined["source_content"]["kind"] == "empty"
        assert len([p for p in checked["pairs"] if p["source_content"]["kind"] == "graphic"]) == 4
        assert any(n["id"] == "G-C2-BOUNDARY-METADATA" and n["asset_paths"] for n in checked["notes"])


def test_mtp_all_authored_chapters_notes_and_repeated_calls(packages):
    files = raw_files(packages["pearls-v1"])
    _, source, _ = containers(
        files["paired/source.md"].decode(), "paired/source.md", "pearls-v1", source=True
    )
    _, target, definitions = containers(
        files["paired/translation.md"].decode(), "paired/translation.md", "pearls-v1"
    )
    golden, notes, _ = _mtp(files, SPECS["pearls-v1"], source, target, definitions)
    assert [len(source), len(golden), len(notes)] == [674, 2053, 2597]
    ids = {n["id"] for n in notes}
    projections = [prose(t["markdown"], "paired/translation.md", note_ids=ids) for t in target]
    assert sum(len(p["calls"]) for p in projections) > len(ids)
    for authored, projected in zip(target, projections, strict=True):
        assert [c["note_id"] for c in projected["calls"]] == re.findall(
            r"\[\^([^]]+)\]", authored["markdown"]
        )
    assert source[0]["markdown"].startswith("\n")
    for n in notes:
        projected = prose(n["_markdown"], n["_path"], note_ids=ids, note_calls=False)
        assert projected["text"]
        assert (
            "[^" not in projected["text"] and "**" not in projected["text"] and "`" not in projected["text"]
        )
    machine = document(files, "translations/machine.json")
    assert [p["translation"] for p in machine["pairs"]] == [t["markdown"] for t in target]


def test_pin_bytes_and_policy_identity(packages, checked_packages):
    identities = set()
    for adapter, package in packages.items():
        files = raw_files(package)
        for path, sha in PINNED_FILES[adapter].items():
            assert digest(files[path]) == sha
        identities.add(checked_packages[adapter]["policy_identity"])
    assert len(identities) == 1


def test_changed_current_english_rejected_even_with_rehashed_envelope(packages):
    package = packages["root-v1"].model_copy(deep=True)
    original = next(f for f in package.files if f.path == "paired/translation.md")
    raw = base64.b64decode(original.data).replace(b"Here is the text named", b"Here was the text named", 1)
    original.data, original.sha256 = base64.b64encode(raw).decode(), digest(raw)
    with pytest.raises(KanavaError, match="reviewed pin"):
        validate_series(package)


def test_missing_mandatory_image_rejected(packages):
    package = packages["tashi-v1"].model_copy(deep=True)
    package.files = [f for f in package.files if f.path != "editions/scans/adzom-1973/images/00218.png"]
    with pytest.raises(KanavaError, match="image is missing"):
        validate_series(package)


def test_source_order_rejected(packages):
    package = packages["root-v1"].model_copy(deep=True)
    package.manifest.pair_ids.sort()
    with pytest.raises(KanavaError, match="identity/order"):
        validate_series(package)


def test_mtp_resolved_lfs_provenance(packages, checked_packages):
    package = packages["pearls-v1"]
    files = raw_files(package)
    pointers = [p for p, raw in files.items() if raw.startswith(b"version https://git-lfs")]
    assert len(pointers) == 109 and all(p.startswith(POINTER_ROOT) for p in pointers)
    entries = validate_transport(files, "pearls-v1", SPECS["pearls-v1"])
    assert len(entries) == 109
    assert checked_packages["pearls-v1"]["summary"]["notes"] == 2597
    for entry in entries:
        pointer = files[entry["pointer_path"]]
        oid, size = parse_pointer(pointer, entry["git_path"])
        assert digest(files[entry["payload_path"]]) == oid
        assert len(files[entry["payload_path"]]) == size
        assert entry["git_commit"] == SPECS["pearls-v1"]["revision"]
    assert len((STAGING / "Mu-Tig-Phreng-Ba.json").read_bytes()) < 60 * 1024 * 1024


def test_rehashed_image_substitution_rejected(packages):
    package = packages["root-v1"].model_copy(deep=True)
    original = next(f for f in package.files if f.path.endswith("/S09-native-detail.png"))
    raw = base64.b64decode(original.data) + b"changed"
    original.data, original.sha256 = base64.b64encode(raw).decode(), digest(raw)
    with pytest.raises(KanavaError, match="pinned source identity"):
        validate_series(package)


def pointer_for(raw, size=None):
    return (
        "version https://git-lfs.github.com/spec/v1\n"
        f"oid sha256:{digest(raw)}\n"
        f"size {len(raw) if size is None else size}\n"
    ).encode()


def put_cache(repo, oid, raw):
    path = repo / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def test_lfs_resolution_is_explicit_and_offline(tmp_path):
    image = b"\x89PNG\r\n\x1a\noriginal-image"
    pointer = pointer_for(image)
    cache = put_cache(tmp_path, digest(image), image)
    files = {"evidence/image.png": pointer}
    with pytest.raises(KanavaError, match="enable --resolve-local-lfs"):
        resolve_assets(files, tmp_path, "pinned-commit", ["evidence/image.png"])
    assert files == {"evidence/image.png": pointer}
    entries = resolve_assets(files, tmp_path, "pinned-commit", ["evidence/image.png"], resolve_local_lfs=True)
    assert files["evidence/image.png"] == cache.read_bytes() == image
    assert files[entries[0]["pointer_path"]] == pointer
    assert json.loads(files[TRANSPORT_PATH])["entries"] == entries


@pytest.mark.parametrize("problem", ["missing", "hash", "size", "escape"])
def test_lfs_cache_rejects_missing_corrupt_or_redirected_bytes(tmp_path, problem):
    raw = b"original-image"
    oid = digest(raw)
    pointer = pointer_for(raw, len(raw) + 1 if problem == "size" else None)
    if problem != "missing":
        path = put_cache(tmp_path, oid, b"corrupt-image!" if problem == "hash" else raw)
        if problem == "escape":
            outside = tmp_path / "outside-image"
            outside.write_bytes(raw)
            path.unlink()
            path.symlink_to(outside)
    with pytest.raises(KanavaError):
        cached_payload(tmp_path, pointer, "evidence/image.png")


@pytest.mark.parametrize("field,value", [("git_commit", "wrong"), ("size", 1), ("pointer_sha256", "0" * 64)])
def test_lfs_transport_relationship_corruption_rejected(packages, field, value):
    files = raw_files(packages["pearls-v1"])
    transport = json.loads(files[TRANSPORT_PATH])
    transport["entries"][0][field] = value
    files[TRANSPORT_PATH] = json.dumps(transport).encode()
    with pytest.raises(KanavaError):
        validate_transport(files, "pearls-v1", SPECS["pearls-v1"])


def test_dtg_relationships_are_native_annotations_with_exact_evidence(checked_packages):
    checked = checked_packages["root-v1"]
    targets = {p["id"]: p for p in checked["pairs"]}
    notes = {n["id"]: n for n in checked["notes"]}
    calls = [c for p in checked["pairs"] for c in p["target"]["calls"]]
    assert len(calls) == 3389
    assert len({c["note_id"] for c in calls if c["note_id"].startswith("N-")}) == 340
    assert len({c["note_id"] for c in calls if c["note_id"].startswith("G-")}) == 173
    assert notes["N-017"]["pairs"] == []
    assert len([n for n in notes if n.startswith("N-")]) == 341
    review_calls = [c for c in calls if c.get("kind") == "review-section"]
    assert len(review_calls) == 21
    assert len({c["note_id"] for c in review_calls}) == 15
    assert len([n for n in notes.values() if n["category"] == "current-review-section"]) == 15
    assert targets["DTG-000111"]["target"]["text"] == "What distinguishes the aware from matter?"
    assert targets["DTG-000111"]["target"]["calls"][0]["note_id"] == review_id("phase-d-matter-note")
    original_target = checked["files"]["paired/translation.md"].decode()
    original_review = checked["files"][REVIEW_PATH].decode()
    for pair in checked["pairs"]:
        text = pair["target"]["text"]
        assert "Earlier notes:" not in text and "Review note:" not in text
        assert all(0 <= c["offset"] <= len(text) for c in pair["target"]["calls"])
    for call in calls:
        if call.get("kind") in {"review-section", "earlier-note"}:
            assert original_target[call["slice_start"] : call["slice_end"]] == call["markdown"]
    for call in review_calls:
        note = notes[call["note_id"]]
        original = note["original"]
        assert original_review[original["slice_start"] : original["slice_end"]] == original["markdown"]
        assert original["document_sha256"] == digest(checked["files"][REVIEW_PATH])
        assert note["body"] and "**" not in note["body"] and "```" not in note["body"]
    recorded = notes[review_id("pd-q04-02")]["original"]["embedded_json"]
    assert len(recorded) == 1 and recorded[0]["record"][0]["pair"] == "DTG-000446"
    assert original_review[recorded[0]["slice_start"] : recorded[0]["slice_end"]] == recorded[0]["markdown"]


def test_dtg_unknown_scaffolding_does_not_silently_disappear():
    container = {
        "id": "DTG-test",
        "path": "paired/translation.md",
        "container_start": 0,
        "markdown": "English.\n\nEarlier notes: unrelated translated words.",
    }
    with pytest.raises(KanavaError, match="note links use an unrecognized format"):
        split_relationships(container)
