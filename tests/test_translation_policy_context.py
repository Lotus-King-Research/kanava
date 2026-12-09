from kanava.contracts import GlossaryEntry, Guidelines, PolicyInput


def test_model_context_preserves_entire_glossary_and_rules_without_duplicate_editions(work, segmented):
    workspace, _, policies, translations = work
    guide = "Keep every source distinction.\n" * 200
    policies.save(
        "source-standard",
        PolicyInput(
            name="Source standard",
            scope="project",
            scope_id=segmented["project"]["project_id"],
            guidelines=Guidelines(translation=guide),
            entries=[
                GlossaryEntry(entry_id="tibetan", headword="བོད་", preferred="Tibetan", status="Established"),
                GlossaryEntry(
                    entry_id="later", headword="ཆོས", preferred="dharma", grammatical_forms="dharmas"
                ),
                GlossaryEntry(entry_id="absent", headword="རིག་པ་", preferred="awareness"),
            ],
        ),
        "install-standard",
    )
    request = translations.prepare(
        [e["translation_edition_id"] for e in segmented["editions"]], 1, "translate"
    )
    with workspace.repo.connection() as db:
        context = workspace.repo.document(db, request.context_snapshot_ref)
        assert len(context["policy_documents"]) == 1
        rules = next(iter(context["policy_documents"].values()))
        glossary = rules["glossary"]
        entries = [
            {
                key: value
                for key, value in {
                    **glossary["common_fields"],
                    **dict(zip(glossary["columns"], row, strict=True)),
                }.items()
                if value is not None
            }
            for row in glossary["rows"]
        ]
        assert rules["guidelines"][0]["sections"]["translation"] == guide
        assert {e["entry_id"] for e in entries} == {"tibetan", "later", "absent"}
        assert next(e for e in entries if e["entry_id"] == "later")["grammatical_forms"] == "dharmas"
        assert all("entries" not in c and "guidelines" not in c for c in rules["collections"])
        for target in request.edition_targets:
            retained = workspace.repo.document(db, target.edition_policy_ref)
            assert len(retained["entries"]) == 3
            assert retained["collections"][0]["guidelines"]["translation"] == guide
            assert (
                context["policies"][target.translation_edition_id]["policy_snapshot_ref"]
                == target.edition_policy_ref
            )
            for entry in retained["entries"]:
                supplied = next(item for item in entries if item["entry_id"] == entry["entry_id"])
                assert supplied == entry
