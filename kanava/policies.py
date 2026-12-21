"""Versioned terminology/guidelines, explicit precedence and segment-level impact."""

from __future__ import annotations

import json
from contextlib import nullcontext

import regex

from .contracts import Guidelines, PolicyInput, Project, TranslationEdition
from .domain import Workspace
from .errors import fail
from .integrity import digest, json_bytes
from .policy_prose import semantic_entry
from .storage import SHARED_PROJECT, editor_actor, now

BASELINE = (
    "Preserve the source's meaning, qualifications, negation and uncertainty. Use modern, readable language. "
    "User style is otherwise unspecified."
)


TERM_END = "་༌།༎ \u00a0"
# Readings of one overlapping run are compared exhaustively up to this many occurrences.
READINGS_LIMIT = 12


def occurrences(source: str, term: str):
    """Spans where a glossary term stands in the source, without its closing tsheg or shad.

    Matching is the literal matching of `Policies.applicable`, so a prefixed verb stem still
    meets its unprefixed headword.
    """
    core = term.rstrip(TERM_END)
    if not core:
        return
    start = source.find(term)
    while start >= 0:
        yield start, start + len(core)
        start = source.find(term, start + 1)


def governing(entries: list[dict], source: str, flawed) -> set[int]:
    """Which applicable entries govern an occurrence of their own in the source.

    A whole expression governs its occurrence: an entry found only inside a longer entry's
    occurrence does not. Where occurrences cross without either containing the other, the
    source can be read either way; the reading that leaves the fewest entries with findings
    is taken, the leftmost longest on a tie. `flawed(index)` says whether an entry has findings.
    """
    slots: dict[tuple[int, int], set[int]] = {}
    for index, entry in enumerate(entries):
        for term in (entry["headword"], *entry["aliases"]):
            for span in occurrences(source, term) if term else ():
                slots.setdefault(span, set()).add(index)
    # An entry whose matching term is only a tsheg or a space has no span to compare: it stays checked.
    governed = set(range(len(entries))) - set().union(*slots.values())
    run: list[tuple[int, int]] = []
    reach = 0
    for span in [*sorted(slots, key=lambda s: (s[0], -s[1])), None]:
        if span is not None and run and span[0] < reach:
            run.append(span)
            reach = max(reach, span[1])
            continue
        for chosen in _reading(run, slots, flawed):
            governed |= slots[chosen]
        if span is not None:
            run, reach = [span], span[1]
    return governed


def _reading(run, slots, flawed):
    if len(run) < 2:
        return run

    def overlap(a, b):
        return a[0] < b[1] and b[0] < a[1]

    def longest_first():
        chosen = []
        for span in sorted(run, key=lambda s: (s[0] - s[1], s[0])):
            if not any(overlap(span, other) for other in chosen):
                chosen.append(span)
        return chosen

    if len(run) > READINGS_LIMIT:
        return longest_first()

    def within(inner, outer):
        return outer[0] <= inner[0] and inner[1] <= outer[1] and inner != outer

    def admissible(chosen):
        for span in run:
            if span in chosen:
                continue
            crossing = [other for other in chosen if overlap(span, other)]
            # Left out with room to stand, or left out in favour of its own parts.
            if not crossing or all(within(other, span) for other in crossing):
                return False
        return True

    best = None

    def choose(position, chosen):
        nonlocal best
        if position == len(run):
            if admissible(chosen):
                rank = (
                    sum(flawed(index) for span in chosen for index in slots[span]),
                    sorted((start, -end) for start, end in chosen),
                )
                if best is None or rank < best[0]:
                    best = (rank, list(chosen))
            return
        span = run[position]
        if not any(overlap(span, other) for other in chosen):
            choose(position + 1, [*chosen, span])
        choose(position + 1, chosen)

    choose(0, [])
    return best[1] if best else longest_first()


def selection(r, db, project_id):
    """A project's collection choices: the shared collections it uses (None: every shared collection that is
    not selected-only), the glossary it chose, and whether it has chosen one."""
    shared, _ = r.setting(db, project_id, "shared_policies", None)
    choice, version = r.setting(db, project_id, "glossary_selection", {})
    return shared, choice.get("collection_id"), bool(version)


def governs(policy, project_id, edition_id, shared, chosen, *, include_inactive=False):
    """Whether the edition's scope or project selections make a collection applicable.

    Usage includes retired collections to report saved choices.
    """
    if not policy["active"] and not include_inactive:
        return False
    if policy["scope"] == "project":
        return policy["scope_id"] == project_id
    if policy["scope"] == "edition":
        return policy["scope_id"] == edition_id
    if policy["policy_id"] == chosen:
        return True
    return not policy.get("selected_only") if shared is None else policy["policy_id"] in shared


def supplies_entries(policy, chosen, choosing):
    """Whether a governing collection's glossary entries apply: once a project has chosen its glossary,
    only that glossary and an edition's own collections supply entries."""
    return not choosing or policy["scope"] == "edition" or policy["policy_id"] == chosen


class Policies:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo
        self.on_changed = None

    def save(
        self, policy_id: str, request: PolicyInput, operation_id: str, *, db=None, source_ref=None
    ) -> dict:
        payload = {"policy_id": policy_id, "request": request.model_dump()}
        with self.r.transaction() if db is None else nullcontext(db) as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            result = self.save_in(db, policy_id, request, source_ref=source_ref)
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def save_in(self, db, policy_id, request, *, notify=True, source_ref=None):
        """Validate and save a policy revision within the caller's transaction."""
        project_id = None
        if request.scope == "global":
            if request.scope_id is not None:
                fail("SCHEMA_INVALID", "Global collections do not have a project or edition scope ID.")
        elif request.scope == "project":
            project, _ = self.r.entity(db, request.scope_id, Project, "project")
            project_id = project.project_id
        else:
            edition = self.w.edition(db, request.scope_id)
            project_id = edition.project_id
        if shared := SHARED_PROJECT.get():
            if project_id != shared:
                fail('PROJECT_OWNER_REQUIRED', 'Only the owner can change a library collection.', 403)
        old = None
        existing = db.execute("SELECT project_id FROM entities WHERE id=?", (policy_id,)).fetchone()
        if existing:
            if shared and existing['project_id'] != shared:
                fail('NOT_FOUND', 'The requested item does not exist.', 404)
            old, _ = self.r.entity(db, policy_id, kind="policy")
            if (old["scope"], old["scope_id"]) != (request.scope, request.scope_id):
                fail("POLICY_CONFLICT", "A collection's scope is fixed; copy it to create another scope.")
        sections = ('translation', 'terminology', 'style', 'context')
        had_instructions = bool(
            old and (old['entries'] or any(old['guidelines'].get(key, '').strip() for key in sections))
        )
        has_instructions = bool(
            request.entries or any(getattr(request.guidelines, key).strip() for key in sections)
        )
        # Creating or renaming an empty collection cannot change any passage's
        # translation policy. Avoid walking every project's review context.
        before = (
            self.review_context(db, request.scope, request.scope_id)
            if self.on_changed and notify and (had_instructions or has_instructions)
            else {}
        )
        record = {
            "schema_version": 1,
            "policy_id": policy_id,
            **request.model_dump(exclude={"expected_revision"}),
            "revision": request.expected_revision + 1,
            "updated_at": now(),
        }
        if source_ref is not None:
            record['source_ref'] = source_ref
        if old and old.get('selected_only') and 'selected_only' not in request.model_fields_set:
            record['selected_only'] = True
        revision = self.r.put_entity(db, policy_id, "policy", record, request.expected_revision, project_id)
        if self.on_changed and notify:
            self.on_changed(db, before)
        return {"policy": record, "entity_version": revision}

    def revision_in(self, db, policy_id, revision):
        self.r.entity(db, policy_id, kind="policy")
        row = db.execute(
            """SELECT json_extract(a.content,'$.record_id') FROM events e
            JOIN artifacts a ON a.hash=e.artifact_ref
            WHERE e.entity_id=? AND e.kind='policy.saved' AND json_extract(a.content,'$.version')=?""",
            (policy_id, revision),
        ).fetchone()
        if not row:
            fail("NOT_FOUND", "This collection revision does not exist.", 404)
        policy = self.r.load(db, row[0], kind="policy")
        if policy['policy_id'] != policy_id or policy['revision'] != revision:
            fail(
                "INTEGRITY_CHECK_FAILED", "The collection revision does not match its retained history.", 500
            )
        return policy, row[0]

    def revision(self, policy_id, revision):
        with self.r.connection() as db:
            policy, record_id = self.revision_in(db, policy_id, revision)
            return {"policy": policy, "record_id": record_id}

    def history(self, policy_id, before=0, limit=50):
        if before < 0 or not 1 <= limit <= 100:
            fail("SCHEMA_INVALID", "Choose a valid history page.")
        with self.r.connection() as db:
            current, _ = self.r.entity(db, policy_id, kind="policy")
            rows = db.execute(
                """SELECT json_extract(a.content,'$.version') AS revision,
                json_extract(a.content,'$.record_id') AS record_id, e.created_at,
                json_extract(p.content,'$.name') AS name,
                json_extract(p.content,'$.source_ref') AS source_ref,
                json_array_length(json_extract(p.content,'$.entries')) AS entry_count
                FROM events e JOIN artifacts a ON a.hash=e.artifact_ref
                JOIN records r ON r.id=json_extract(a.content,'$.record_id')
                JOIN artifacts p ON p.hash=r.artifact_ref
                WHERE e.entity_id=? AND e.kind='policy.saved'
                AND (?=0 OR json_extract(a.content,'$.version') < ?)
                ORDER BY revision DESC LIMIT ?""",
                (policy_id, before, before, limit + 1),
            ).fetchall()
            items = [
                {key: value for key, value in dict(row).items() if key != 'source_ref' or value is not None}
                for row in rows[:limit]
            ]
            return {
                "current_revision": current['revision'],
                "items": items,
                "next_before": items[-1]['revision'] if len(rows) > limit else None,
            }

    def restore(self, policy_id, revision, expected_revision, operation_id):
        payload = {
            "action": "restore_policy",
            "policy_id": policy_id,
            "revision": revision,
            "expected_revision": expected_revision,
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            policy, record_id = self.revision_in(db, policy_id, revision)
            request = PolicyInput.model_validate(
                {key: policy[key] for key in PolicyInput.model_fields if key in policy}
                | {"expected_revision": expected_revision}
            )
            result = self.save_in(db, policy_id, request, source_ref=policy.get('source_ref'))
            self.r.event(
                db,
                policy_id,
                "policy.restored",
                {
                    "restored_record_id": record_id,
                    "restored_revision": revision,
                    "new_revision": result['policy']['revision'],
                    "actor": editor_actor(),
                },
            )
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def select_shared(self, project_id, collection_ids, expected_version, operation_id, *, db=None):
        payload = {
            "project_id": project_id,
            "collection_ids": collection_ids,
            "expected_version": expected_version,
        }
        with self.r.transaction() if db is None else nullcontext(db) as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            self.r.entity(db, project_id, Project, "project")
            if SHARED_PROJECT.get():
                shared, chosen, _ = selection(self.r, db, project_id)
                collections = [p for p in self.r.entities(db, 'policy') if p['scope'] == 'global']
                visible = {
                    p['policy_id'] for p in collections if governs(p, project_id, None, shared, chosen)
                }
                selected = (
                    set(collection_ids)
                    if collection_ids is not None
                    else {p['policy_id'] for p in collections if governs(p, project_id, None, None, chosen)}
                )
                if selected - visible:
                    fail(
                        'PROJECT_OWNER_REQUIRED',
                        'Only the owner can add library collections to the project.',
                        403,
                    )
            if collection_ids is not None:
                if len(collection_ids) != len(set(collection_ids)):
                    fail("SCHEMA_INVALID", "Choose each shared collection once.")
                for policy_id in collection_ids:
                    policy, _ = self.r.entity(db, policy_id, kind="policy")
                    if policy['scope'] != 'global':
                        fail("POLICY_CONFLICT", "Only library collections can be selected for sharing.")
            before = self.review_context(db, "project", project_id) if self.on_changed else {}
            version = self.r.save_setting(db, project_id, "shared_policies", collection_ids, expected_version)
            if self.on_changed:
                self.on_changed(db, before)
            result = {"selection": collection_ids, "selection_version": version}
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def review_context(self, db, scope, scope_id):
        result = {}
        for row in db.execute('SELECT DISTINCT edition_id FROM heads'):
            edition = self.w.edition(db, row[0])
            if scope == 'project' and scope_id != edition.project_id:
                continue
            if scope == 'edition' and scope_id != edition.translation_edition_id:
                continue
            result[row[0]] = self.effective(db, edition)
        return result

    def context(self, edition_id, summary=False):
        with self.r.connection() as db:
            db.execute('BEGIN')
            edition = self.w.edition(db, edition_id)
            selection, version = self.r.setting(db, edition.project_id, "shared_policies", None)
            effective = self.effective(db, edition)
            if summary:
                effective = {
                    **effective,
                    'entry_count': len(effective['entries']),
                    'entries': [],
                    'collections': [
                        {
                            **{k: v for k, v in p.items() if k != 'entries'},
                            'entries': [],
                            'entry_count': len(p['entries']),
                        }
                        for p in effective['collections']
                    ],
                }
            return {"effective": effective, "selection": selection, "selection_version": version}

    def usage(self, policy_id):
        with self.r.connection() as db:
            db.execute('BEGIN')
            policy, _ = self.r.entity(db, policy_id, kind="policy")
            editions = self.r.entities(db, "translation_edition")
            projects = {project['project_id']: project for project in self.r.entities(db, "project")}
            selections = {}
            items = []
            for edition in editions:
                project_id = edition['project_id']
                edition_id = edition['translation_edition_id']
                shared, chosen = None, None
                if policy['scope'] == 'global':
                    if project_id not in selections:
                        selections[project_id] = selection(self.r, db, project_id)
                    shared, chosen, _ = selections[project_id]
                if not governs(policy, project_id, edition_id, shared, chosen, include_inactive=True):
                    continue
                items.append(
                    {
                        "project_id": project_id,
                        "project_title": projects[project_id]['title'],
                        "edition_id": edition_id,
                        "edition_name": edition['name'],
                        "language": edition['target_language'],
                        "text_version_id": edition['text_version_id'],
                    }
                )
            return {"policy_id": policy_id, "active": policy['active'], "editions": items}

    def inputs(self, db, edition: TranslationEdition) -> str:
        (
            """Identify everything effective() reads for an edition, without reading the collections. Only """
            "shared\n"
            "collections and those of the edition's own project can apply to it, and both are indexed by "
            "project.\n"
            "Policies and settings change only by retaining a new record, so equal record ids give an equal "
            "effective\n"
            "policy. Keep this in step with effective() and the reference dictionary policy it includes."
        )
        from .dictionary_access import KEY as DICTIONARIES

        policies = db.execute(
            "SELECT id,record_id FROM entities WHERE project_id IS NULL AND kind='policy' UNION ALL "
            "SELECT id,record_id FROM entities WHERE project_id=? AND kind='policy' ORDER BY id",
            (edition.project_id,),
        ).fetchall()
        settings = db.execute(
            "SELECT scope,key,record_id FROM settings WHERE scope IN (?,'global') "
            "AND key IN ('shared_policies','glossary_selection',?) ORDER BY scope,key",
            (edition.project_id, DICTIONARIES),
        ).fetchall()
        return digest(
            json_bytes(
                {
                    "edition": edition.model_dump(mode="json"),
                    "baseline": BASELINE,
                    "policies": [list(row) for row in policies],
                    "settings": [list(row) for row in settings],
                }
            )
        )

    def effective(self, db, edition: TranslationEdition, override: dict | None = None) -> dict:
        shared, chosen, choosing = selection(self.r, db, edition.project_id)
        collections = []
        # Scope is fixed when a collection is created. As in inputs(), only shared
        # collections and collections owned by this project can govern the edition.
        available = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT data FROM entities WHERE project_id IS NULL AND kind='policy' UNION ALL "
                "SELECT data FROM entities WHERE project_id=? AND kind='policy'",
                (edition.project_id,),
            )
        ]
        if override is not None:
            available = [p for p in available if p["policy_id"] != override["policy_id"]] + [dict(override)]
        for item in available:
            if not governs(item, edition.project_id, edition.translation_edition_id, shared, chosen):
                continue
            item.pop("entity_version", None)
            # An exact copy is retained in every effective snapshot, independently of mutable selection.
            collections.append(item)
        collections.sort(
            key=lambda c: ({"global": 0, "project": 1, "edition": 2}[c["scope"]], c["policy_id"])
        )
        candidates: dict[tuple, list] = {}
        guides, conflicts = [], []
        for collection in collections:
            rank = {"global": 0, "project": 1, "edition": 2}[collection["scope"]]
            for entry in collection["entries"]:
                if not supplies_entries(collection, chosen, choosing):
                    continue
                if not entry["active"] or entry["language"].lower() != edition.target_language.lower():
                    continue
                key = (entry["headword"], entry["context"])
                item = {
                    **entry,
                    "collection_id": collection["policy_id"],
                    "collection_revision": collection["revision"],
                    "precedence": rank,
                }
                current = candidates.get(key, [])
                if not current or current[0]["precedence"] < rank:
                    candidates[key] = [item]
                elif current[0]["precedence"] == rank:
                    candidates[key].append(item)
            sections = {
                key: value
                for key, value in collection["guidelines"].items()
                if key != "prose_marks" and value.strip()
            }
            if (
                collection["scope"] == "global"
                and shared is not None
                and collection["policy_id"] not in shared
            ):
                # A glossary-only choice does not enable otherwise excluded shared instructions.
                sections = {}
            if sections:
                guides.append(
                    {"collection_id": collection["policy_id"], "precedence": rank, "sections": sections}
                )
        entries = []
        for key in sorted(candidates):
            items = candidates[key]
            mandatory = {e["preferred"] for e in items if e["mandatory"]}
            if len(mandatory) > 1:
                conflicts.append(
                    {
                        "headword": key[0],
                        "context": key[1],
                        "entry_ids": [e["entry_id"] for e in items],
                        "message": "Equal-precedence mandatory renderings disagree.",
                    }
                )
            entries.extend(items)
        from .dictionary_access import policy as dictionary_policy

        return {
            "schema_version": 1,
            "translation_edition_id": edition.translation_edition_id,
            "reference_dictionaries": dictionary_policy(self.r, db, edition.project_id),
            "target_language": edition.target_language,
            "baseline": BASELINE,
            "collections": collections,
            "entries": entries,
            "guidelines": guides,
            "conflicts": conflicts,
        }

    def pin(self, db, edition: TranslationEdition) -> str:
        return self.r.artifact(db, self.effective(db, edition))

    @staticmethod
    def applicable(snapshot: dict, source: str) -> list[dict]:
        return [
            entry
            for entry in snapshot["entries"]
            if any(term and term in source for term in [entry["headword"], *entry["aliases"]])
        ]

    def model_context(self, snapshot: dict) -> dict:
        """Supply every glossary value and guideline once, with explicit table columns.

        Common fields and column names are factored out of repeated rows. This is a
        lossless representation of the full glossary, not retrieval or term filtering.
        """
        entries = snapshot["entries"]
        keys = sorted(set().union(*(entry.keys() for entry in entries))) if entries else []
        common = {
            key: entries[0].get(key)
            for key in keys
            if all(entry.get(key) == entries[0].get(key) for entry in entries)
        }
        columns = [key for key in keys if key not in common]
        return {
            **{key: value for key, value in snapshot.items() if key != "entries"},
            "policy_snapshot_ref": digest(json_bytes(snapshot)),
            "collections": [
                {key: value for key, value in collection.items() if key not in {"entries", "guidelines"}}
                for collection in snapshot["collections"]
            ],
            "glossary": {
                "columns": columns,
                "common_fields": common,
                "rows": [[entry.get(key) for key in columns] for entry in entries],
            },
        }

    def fingerprint(self, snapshot: dict, source: str) -> str:
        # Collection version changes alone do not invalidate unrelated segments.
        entries = [semantic_entry(e) for e in self.applicable(snapshot, source)]
        sections = [
            {"precedence": g["precedence"], "sections": g["sections"]} for g in snapshot["guidelines"]
        ]
        return digest(
            json_bytes(
                {
                    "baseline": snapshot["baseline"],
                    "language": snapshot["target_language"],
                    "entries": sorted(entries, key=lambda e: json_bytes(e)),
                    "guidelines": sections,
                    "reference_dictionaries": snapshot.get('reference_dictionaries'),
                }
            )
        )

    def status(self, db, edition: TranslationEdition, source: str, policy_ref: str) -> dict:
        retained = self.r.document(db, policy_ref)
        current = self.effective(db, edition)
        return {
            "outdated": self.fingerprint(retained, source) != self.fingerprint(current, source),
            "current_ref": digest(json_bytes(current)),
            "retained_ref": policy_ref,
            "conflicts": [c for c in current["conflicts"] if c["headword"] in source],
        }

    def checks(self, snapshot: dict, source: str, target: str, *, forms: bool = False) -> list[dict]:
        (
            """Glossary checks of a translation. With forms, each also names the rendering it is about, """
            "for the Review tab\n"
            "(weak spots T9); what model requests and retained records hold is unchanged.\n"
            "An entry is checked where it governs an occurrence of its own (see governing)."
        )
        folded = target.casefold()

        def occurs(form):
            return bool(
                form
                and regex.search(
                    r"(?<![\p{L}\p{M}\p{N}])" + regex.escape(form.casefold()) + r"(?![\p{L}\p{M}\p{N}])",
                    folded,
                )
            )

        applicable = self.applicable(snapshot, source)
        by_entry = []
        for entry in applicable:
            findings = []
            by_entry.append(findings)
            renderings = [entry["preferred"], *entry["allowed"]]
            if entry["mandatory"] and not any(occurs(rendering) for rendering in renderings):
                findings.append(
                    {
                        "code": "TERMINOLOGY_REVIEW",
                        "entry_id": entry["entry_id"],
                        "headword": entry["headword"],
                        **({"form": entry["preferred"]} if forms else {}),
                        "message": (
                            f"Preferred rendering '{entry['preferred']}' was not found; "
                            "review context and inflection."
                        ),
                    }
                )
            for form in entry["discouraged"]:
                if occurs(form):
                    findings.append(
                        {
                            "code": "DISCOURAGED_RENDERING",
                            "entry_id": entry["entry_id"],
                            "headword": entry["headword"],
                            **({"form": form} if forms else {}),
                            "message": f"Discouraged rendering '{form}' occurs in the translation.",
                        }
                    )
        governed = governing(applicable, source, lambda index: bool(by_entry[index]))
        return [
            finding for index, findings in enumerate(by_entry) if index in governed for finding in findings
        ]

    def impact(self, policy_id: str) -> dict:
        with self.r.connection() as db:
            policy, _ = self.r.entity(db, policy_id, kind="policy")
            affected = []
            for row in db.execute(
                "SELECT h.edition_id,h.segment_id,h.record_id FROM heads h ORDER BY h.edition_id,h.segment_id"
            ):
                edition = self.w.edition(db, row[0])
                if policy["scope"] == "project" and policy["scope_id"] != edition.project_id:
                    continue
                if policy["scope"] == "edition" and policy["scope_id"] != edition.translation_edition_id:
                    continue
                head = self.r.load(db, row[2], kind="pair_revision")
                source = self.w.segment(db, edition.text_version_id, row[1]).source_text
                status = self.status(db, edition, source, head["policy_snapshot_ref"])
                if status["outdated"]:
                    affected.append(
                        {
                            "project_id": edition.project_id,
                            "edition_id": edition.translation_edition_id,
                            "edition_name": edition.name,
                            "segment_id": row[1],
                            "revision": head["revision"],
                            "source": source,
                            "target": head["target_text"],
                            **status,
                        }
                    )
            return {"policy_id": policy_id, "affected": affected}

    def list(self, summary=False):
        with self.r.connection() as db:
            if summary:
                return [
                    {
                        **json.loads(row['data']),
                        'entries': [],
                        'entry_count': row['entry_count'],
                        'entity_version': row['version'],
                    }
                    for row in db.execute(
                        "SELECT json_remove(data,'$.entries') data,json_array_length(data,'$.entries') "
                        "entry_count,version FROM entities WHERE kind='policy' ORDER BY updated_at DESC,"
                        "id"
                    )
                ]
            return self.r.entities(db, "policy")

    def import_json(
        self,
        text: str,
        scope: str,
        scope_id: str | None,
        accept: bool = False,
        operation_id: str | None = None,
    ):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                data = {"name": "Imported glossary", "entries": data, "guidelines": Guidelines().model_dump()}
            request = PolicyInput.model_validate(
                {
                    "name": data.get("name", "Imported glossary"),
                    "scope": scope,
                    "scope_id": scope_id,
                    "entries": data.get("entries", []),
                    "guidelines": data.get("guidelines", {}),
                }
            )
        except (ValueError, TypeError, AttributeError) as exc:
            fail("SCHEMA_INVALID", f"Glossary import could not be read: {exc}")
        seen, duplicates = {}, []
        for e in request.entries:
            key = (e.headword, e.language, e.context)
            if key in seen:
                duplicates.append({"headword": e.headword, "entry_ids": [seen[key], e.entry_id]})
            seen[key] = e.entry_id
        preview = {"request": request.model_dump(), "duplicates": duplicates, "count": len(request.entries)}
        if accept:
            if not operation_id:
                fail("SCHEMA_INVALID", "A stable import operation ID is required.")
            return self.save("policy_" + digest(operation_id)[:32], request, operation_id)
        return preview
