"""Isolated browser-test server. Fixture translations are never added to a user's library."""

from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi import HTTPException

from kanava.api import create_app
from kanava.contracts import (
    ExecutionRecord,
    ModelRequest,
    ProjectCreate,
    ResearchResponse,
    SegmentProposal,
    TranslationResponse,
)
from kanava.storage import identity, now
from scripts.fixture_editions import two_translations


def translate(
    services, project, version_id, segment_id, words, text, operation_id, provenance, issues=(), options=()
):
    """Commit a fixture translation of one passage, aligned as a single lexical group, with the other wordings
    (`options`, each a text and the indexes of the `issues` it answers) the translator offers."""
    r = services.workspace.repo
    services.projects.tokenize(version_id, segment_id, words, provenance)
    request = services.translations.prepare(
        [e["translation_edition_id"] for e in project["editions"]],
        segment_id,
        f"{operation_id}-req-{segment_id}",
    )
    with r.connection() as db:
        tokens = services.workspace.load_snapshot(
            db, request.source_token_snapshot_id, version_id, segment_id, 'source'
        ).tokens
    ids = [token.token_id for token in tokens if token.kind != 'whitespace']
    response = TranslationResponse.model_validate(
        {
            "request_id": request.request_id,
            "text_version_id": version_id,
            "target_segment_id": segment_id,
            "source_token_snapshot_id": request.source_token_snapshot_id,
            "outputs": [
                {
                    "translation_edition_id": e.translation_edition_id,
                    "target_language": e.target_language,
                    "target_text": text,
                    "translation_issues": [{**issue, "source_token_ids": ids[:1]} for issue in issues],
                    "options": [{"text": wording, "issues": list(answers)} for wording, answers in options],
                    "alignment": [
                        {
                            "source_token_ids": ids,
                            "target_spans": [{"start": 0, "end": len(text)}],
                            "kind": "lexical",
                            "reason": None,
                            "transliteration_tag": None,
                            "transliteration_profile_ref": None,
                        }
                    ],
                }
                for e in request.edition_targets
            ],
        }
    )
    with r.transaction() as db:
        response_ref, empty = r.artifact(db, response), r.artifact(db, b'')
        execution = ExecutionRecord(
            attempt_id=identity('fixture_'),
            request_id=request.request_id,
            operation='translation',
            transport='fixture',
            execution_profile_ref=request.execution_profile_ref,
            prompt_ref=request.prompt_snapshot_ref,
            response_schema_ref=r.artifact(db, TranslationResponse.model_json_schema()),
            stdout_ref=response_ref,
            stderr_ref=empty,
            response_ref=response_ref,
            command=[],
            requested_model='test fixture',
            requested_reasoning='fixture',
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence='Isolated browser-test fixture, no claim of model execution.',
            exit_code=0,
            status='completed',
            started_at=now(),
            completed_at=now(),
        )
        r.record(db, execution.attempt_id, 'execution', execution)
    services.translations.commit(request.request_id, execution.attempt_id, response)


def review_fixture(services, edition_id, segment_id, outcome='changes_requested', findings=None):
    (
        """Retain a synthetic AI review of the passage's accepted revision, as a review job would; no """
        "model is called."
    )
    from kanava.contracts import ExecutionProfile, PairRevision, ReviewResponse

    r = services.workspace.repo
    if findings is None:
        findings = (
            []
            if outcome == 'pass'
            else [
                {
                    'code': 'fixture_word_choice',
                    'note': 'Review the proposed wording in this retained fixture.',
                    'source_token_ids': [1],
                    'target_spans': [{'start': 0, 'end': 7}],
                    'suggestion': 'Written Tibetan',
                }
            ]
        )
    with r.transaction() as db:
        pair = PairRevision.model_validate(services.workspace.head(db, edition_id, segment_id))
        draft = services.workspace.draft(db, edition_id, segment_id)
        value = ReviewResponse.model_validate(
            {'outcome': 'pass' if outcome == 'pass' else 'changes_requested', 'findings': findings}
        )
        request = ModelRequest(
            request_id=identity('fixture_request_'),
            operation='review',
            project_id=pair.project_id,
            text_version_id=pair.text_version_id,
            segment_id=segment_id,
            context_ref=r.artifact(
                db,
                {
                    'pair': pair.model_dump(),
                    'policy': services.policies.effective(db, services.workspace.edition(db, edition_id)),
                    'target_base': {'draft_sequence': draft['sequence'] if draft else 0},
                },
            ),
            instructions_ref=r.artifact(db, {'fixture': 'Synthetic review for browser tests; no model call'}),
            execution_profile_ref=r.artifact(db, ExecutionProfile()),
            response_schema_ref=r.artifact(db, ReviewResponse.model_json_schema()),
            created_at=now(),
        )
        r.record(db, request.request_id, 'model_request', request)
        ref = r.artifact(db, value)
        execution = ExecutionRecord(
            attempt_id=identity('fixture_'),
            request_id=request.request_id,
            operation='review',
            transport='fixture',
            execution_profile_ref=request.execution_profile_ref,
            prompt_ref=request.context_ref,
            response_schema_ref=request.response_schema_ref,
            stdout_ref=ref,
            stderr_ref=r.artifact(db, b''),
            response_ref=ref,
            command=[],
            requested_model='fixture',
            requested_reasoning='fixture',
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence='Synthetic retained review; not live AI.',
            exit_code=0,
            status='completed',
            started_at=now(),
            completed_at=now(),
        )
        execution_ref = r.record(db, execution.attempt_id, 'execution', execution)
    return services.editor.review(
        pair.pair_revision_id,
        value,
        'ai',
        execution_ref,
        proposals=services.pipeline.review_proposals(pair, value, execution),
    )


# The reviewer's findings on "Tibetan text." for the options fixture.
OPTION_FINDINGS = [
    {
        'code': 'word_choice',
        'note': 'The passage names the writing itself.',
        'source_token_ids': [1],
        'target_spans': [{'start': 8, 'end': 12}],
        'suggestion': 'writing',
    },
    {
        'code': 'terminology',
        'note': 'Script is the established word here.',
        'source_token_ids': [1],
        'target_spans': [{'start': 8, 'end': 12}],
        'suggestion': 'script',
    },
    {
        'code': 'register',
        'note': 'The first word is right as it stands.',
        'source_token_ids': [1],
        'target_spans': [{'start': 0, 'end': 7}],
        'suggestion': 'Tibetan',
    },
]


PEOPLE = {'person-first': 'first', 'person-second': 'second'}
AGENTS = {'grant-first': {'account_id': 'person-first', 'label': 'Research agent'}}


def as_person(app):
    (
        """Hosted routing names the account behind each request (hosted.py); here the cookie kanava-test-"""
        "person does, and\n"
        "the header X-Kanava-Test-Agent makes the request one of that account's agents, as its bearer grant "
        "would."
    )
    from http.cookies import CookieError, SimpleCookie

    async def routed(scope, receive, send):
        if scope['type'] == 'http':
            cookies = SimpleCookie()
            for key, value in scope.get('headers', []):
                if key == b'cookie':
                    try:
                        cookies.load(value.decode('latin-1'))
                    except CookieError:
                        pass
            person = cookies.get('kanava-test-person')
            if person and person.value in PEOPLE:
                scope = {**scope, 'kanava.account': person.value}
                grant = dict(scope.get('headers', [])).get(b'x-kanava-test-agent', b'').decode('latin-1')
                if AGENTS.get(grant, {}).get('account_id') == person.value:
                    scope = {**scope, 'kanava.actor': 'agent', 'kanava.credential_id': grant}
        await app(scope, receive, send)

    return routed


# The other wordings the translator offers for the first passage when the fixture has options: one for each
# doubt, and one that answers both.
TRANSLATOR_OPTIONS = [('Tibetan script.', [0]), ('The Tibetan letters.', [0, 1])]


def seed(
    services,
    title="Typography and editing fixture",
    operation_id="fixture-import",
    uncertainty=False,
    options=False,
):
    r = services.workspace.repo
    source = "བོད་ ཡིག།"
    with two_translations():
        project = services.projects.create(
            ProjectCreate(
                title=title,
                author="Browser acceptance fixture",
                text='\n\n'.join([source] * 4),
                word_matching=True,
            ),
            operation_id,
        )
    version_id = project["source_edition"]["active_text_version_id"]
    with r.transaction() as db:
        provenance = r.artifact(db, {"schema_version": 1, "actor": "browser-test fixture"})
    services.projects.segment(
        version_id,
        [
            SegmentProposal(
                text=source,
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for _ in range(4)
        ],
        provenance,
    )
    for segment_id in range(1, 5):
        translate(
            services,
            project,
            version_id,
            segment_id,
            ["བོད་", "ཡིག", "།"],
            "Tibetan text.",
            operation_id,
            provenance,
            [
                {
                    "code": "ambiguous_reading",
                    "note": "Retained source uncertainty from the initial translation fixture.",
                },
                *(
                    [
                        {
                            "code": "other_uncertainty",
                            "note": "Whether the word names the script or the language.",
                        }
                    ]
                    if options
                    else []
                ),
            ]
            if (uncertainty or options) and segment_id == 1
            else (),
            TRANSLATOR_OPTIONS if options and segment_id == 1 else (),
        )
    return project


# A title, a four-line stanza, a paragraph, a list of twelve one-line items, two paragraphs, a
# colophon and an untranslated line: the shapes of a real text, for the pair-row rhythm checks.
RHYTHM = [
    ('ནམ་མཁའ་སྤྲིན་ཕུང་།', 'prose', 'h1', None, 'A Bank of Clouds in the Sky'),
    ('གདོད་ནས་སྐྱེ་མེད་སྤྲོས་ཀུན་ཞི། །', 'verse', 'body', None, 'Unborn from the beginning, all elaboration at peace,'),
    ('མཁའ་མཉམ་གང་དེ་རབ་མཆོད་དེ། །', 'verse', 'body', None, 'Having paid homage to what is as vast as space,'),
    ('སེམས་ཉིད་རང་བཞིན་རྫོགས་པ་ཆེ། །', 'verse', 'body', None, 'The nature of mind, the natural Great Perfection,'),
    ('ནམ་མཁའ་སྤྲིན་ཕུང་གསལ་བར་བྱ། །', 'verse', 'body', None, 'I will explain the Bank of Clouds.'),
    (
        'རྣལ་འབྱོར་གང་ཞིག་སེམས་ཉིད་མི་རྟོག་པའི་ཡེ་ཤེས་ཉམས་སུ་ལེན་པར་འདོད་པས། གནད་བཞི་ལ་མཁས་པར་བྱ་བ་ནི།',
        'prose',
        'body',
        None,
        (
            'A practitioner who wishes to cultivate the nonconceptual wisdom of the nature of mind should '
            'master four key points:'
        ),
    ),
    *[
        (bo, 'prose', 'body', f'l1-{i}', en)
        for i, (bo, en) in enumerate(
            [
                ('གསལ་བ་ཡོད་དོ། །', 'Clarity is present.'),
                ('སྐུ་ཡོད་དོ། །', 'Enlightened bodies are present.'),
                ('ཡེ་ཤེས་ཡོད་དོ། །', 'Primordial wisdom is present.'),
                ('ཡོན་ཏན་ཡོད་དོ། །', 'Qualities are present.'),
                ('ཕྲིན་ལས་ཡོད་དོ། །', 'Enlightened activity is present.'),
                ('ཞིང་ཡོད་དོ། །', 'Pure realms are present.'),
                ('གཞལ་ཡས་ཁང་ཡོད་དོ། །', 'Celestial palaces are present.'),
                ('གཙོ་འཁོར་ཡོད་དོ། །', 'Principal and retinue are present.'),
                ('ལྟ་བ།', 'View.'),
                ('སྒོམ་པ།', 'Meditation.'),
                ('སྤྱོད་པ།', 'Conduct.'),
                ('འབྲས་བུའོ། །', 'Fruition.'),
            ],
            1,
        )
    ],
    (
        'དང་པོ་ལྟ་བའི་ངོ་བོ་རང་བྱུང་གི་ཡེ་ཤེས་ཏེ།',
        'prose',
        'body',
        None,
        "First, the view's essence is self-arising primordial wisdom:",
    ),
    (
        'དཔེར་ན་ནམ་མཁའ་ལྟ་བུ་ཡེ་ནས་རྣམ་པར་དག་པའོ། །',
        'prose',
        'body',
        None,
        'Like the sky, it has been completely pure from the very beginning.',
    ),
    ('དགེའོ། །', 'prose', 'colophon', None, 'Virtue!'),
    ('སརྦ་མངྒ་ལཾ།', 'prose', 'body', None, None),
]


def rhythm(services):
    import re

    r = services.workspace.repo
    operation_id = identity('rhythm-fixture_')
    with two_translations():
        project = services.projects.create(
            ProjectCreate(
                title=identity('Rhythm fixture '),
                author='Synthetic pair-row rhythm fixture',
                text='\n\n'.join(bo for bo, *_ in RHYTHM),
                word_matching=True,
            ),
            operation_id,
        )
    version_id = project["source_edition"]["active_text_version_id"]
    with r.transaction() as db:
        provenance = r.artifact(
            db, {"schema_version": 1, "actor": "browser-test fixture; synthetic translations"}
        )
    services.projects.segment(
        version_id,
        [
            SegmentProposal(
                text=bo,
                type=kind,
                formatting=style,
                list_item_id=item,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for bo, kind, style, item, _ in RHYTHM
        ],
        provenance,
    )
    for segment_id, (bo, _, _, _, en) in enumerate(RHYTHM, 1):
        if en:
            translate(
                services,
                project,
                version_id,
                segment_id,
                re.findall(r'[^་།\s]+་?|།', bo),
                en,
                operation_id,
                provenance,
                [{"code": "ambiguous_reading", "note": "ཡེ་ཤེས་ can also be read as 'gnosis'."}]
                if segment_id == 9
                else (),
            )
    return project


# Seventy-five one-line passages without translations: a text longer than the thirty passages the live
# preview asks for at a time.
LONG = 75


def long_text(services):
    digits = '༠༡༢༣༤༥༦༧༨༩'
    lines = [f"ཚིག་རྐང་{''.join(digits[int(d)] for d in str(number))}།" for number in range(1, LONG + 1)]
    project = services.projects.create(
        ProjectCreate(
            title=identity('Long preview fixture '),
            author='Synthetic long text fixture',
            text='\n\n'.join(lines),
        ),
        identity('long-fixture_'),
    )
    version_id = project['source_edition']['active_text_version_id']
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(
            db, {'schema_version': 1, 'actor': 'browser-test fixture'}
        )
    services.projects.segment(
        version_id,
        [
            SegmentProposal(
                text=line,
                type='verse',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for line in lines
        ],
        provenance,
    )
    return {**project, 'lines': lines}


if __name__ == '__main__':
    with TemporaryDirectory(prefix='kanava-browser-test-') as temp:
        app = create_app(
            Path(temp) / "library", enable_workers=False, allowed_origins=['http://127.0.0.1:8754']
        )
        seed(app.state.services)

        @app.post('/__test/annotations/run')
        def run_annotation_fixture():
            from kanava.pipeline import Pipeline
            from scripts.annotation_fixture import NoteCli

            return {'processed': Pipeline(app.state.services, NoteCli(app.state.services)).run_next()}

        @app.post('/__test/imported-acceptance/run')
        def run_imported_fixture(broken: str = '', edition: str = ''):
            # Structural word-alignment fixture, never live AI. Only queued imported-English runs are taken,
            # whatever other specs left in this shared server's queue. Broken passages name their edition, so
            # another spec's queued run never fails by sharing a passage number.
            if broken and not edition:
                raise HTTPException(400, 'broken passages need their edition')
            from kanava.contracts import ExecutionProfile
            from kanava.pipeline import Pipeline
            from scripts.imported_fixture import AlignCli

            s = app.state.services
            pipeline = Pipeline(
                s, AlignCli(s, broken={int(sid) for sid in broken.split(',') if sid}, edition=edition or None)
            )
            with s.workspace.repo.transaction() as db:
                rows = db.execute(
                    "SELECT * FROM jobs WHERE state='queued' AND kind='alignment' "
                    "AND json_extract(payload,'$.imported_acceptance') IS NOT NULL ORDER BY created_at"
                ).fetchall()
                claimed = [pipeline.start_job_in(db, row) for row in rows]
            for row, run, payload in claimed:
                with s.workspace.repo.connection() as db:
                    profile = ExecutionProfile.from_retained(
                        s.workspace.repo.document(db, run.execution_profile_ref)
                    )
                try:
                    s.realignment.process(pipeline, run, profile, pipeline.cli.preflight, payload)
                except Exception as exc:
                    pipeline.handle_job_error(run, row['kind'], exc)
            return {'processed': len(claimed)}

        @app.post('/__test/golden-edition/run')
        def run_golden_fixture():
            return {'processed': app.state.services.golden.run_next(app.state.services.pipeline)}

        @app.post('/__test/appearance/project')
        def create_appearance_fixture(unique: bool = False):
            s = app.state.services
            title = identity('Position recovery fixture ') if unique else 'Appearance acceptance fixture'
            operation_id = identity('appearance-fixture_') if unique else 'appearance-fixture'
            p = s.projects.create(
                ProjectCreate(title=title, text='\n\n'.join(['ཆོས་ཀྱི་དབྱིངས།'] * 30)), operation_id
            )
            with s.workspace.repo.transaction() as db:
                ref = s.workspace.repo.artifact(
                    db, {'schema_version': 1, 'actor': 'appearance browser fixture'}
                )
            version = p['source_edition']['active_text_version_id']
            if not s.workspace.repo.path.exists():
                raise RuntimeError('Fixture database unavailable')
            with s.workspace.repo.connection() as db:
                segmented = db.execute(
                    'SELECT 1 FROM manifests WHERE text_version_id=?', (version,)
                ).fetchone()
            if not segmented:
                s.projects.segment(
                    version,
                    [
                        SegmentProposal(
                            text='ཆོས་ཀྱི་དབྱིངས།',
                            type='prose',
                            formatting='body',
                            list_item_id=None,
                            boundary_uncertain=False,
                            boundary_reason=None,
                        )
                    ]
                    * 30,
                    ref,
                )
                for segment in range(1, 31):
                    s.projects.tokenize(version, segment, ['ཆོས་', 'ཀྱི་', 'དབྱིངས', '།'], ref)
            return p

        @app.post('/__test/context/overflow')
        def create_context_overflow_fixture():
            from scripts.acceptance_fixtures import context_overflow

            return context_overflow(app.state.services)

        @app.post('/__test/typography/boundaries')
        def create_typography_boundary_fixture():
            from scripts.acceptance_fixtures import typography_fixture

            return typography_fixture(app.state.services)

        @app.post('/__test/alignment/project')
        def create_alignment_fixture():
            return seed(app.state.services, identity('Alignment fixture '), identity('alignment-fixture_'))

        @app.post('/__test/rhythm/project')
        def create_rhythm_fixture():
            return rhythm(app.state.services)

        @app.post('/__test/long/project')
        def create_long_fixture():
            return long_text(app.state.services)

        @app.post('/__test/jobs/block/{project_id}')
        def block_jobs(project_id: str):
            # The bar's status: a translation run stopped by a usage limit, as the AI service reports one.
            import json

            error = json.dumps(
                {
                    'code': 'RATE_LIMITED',
                    'message': 'The AI service reported a usage limit.',
                    'path': 'run',
                    'severity': 'error',
                }
            )
            with app.state.services.workspace.repo.transaction() as db:
                blocked = db.execute(
                    "UPDATE jobs SET state='blocked',error=? WHERE project_id=? AND kind='pipeline'",
                    (error, project_id),
                ).rowcount
            return {'blocked': blocked}

        @app.post('/__test/search/uncertain')
        def create_uncertain_search_fixture():
            return seed(
                app.state.services,
                identity('Uncertainty fixture '),
                identity('uncertainty-fixture_'),
                uncertainty=True,
            )

        @app.post('/__test/options/project')
        def create_options_fixture():
            # The first passage offers the translator's two other wordings and the reviewer's: one new, one
            # the translator already offers (not added again), one the words as they stand (not added).
            s = app.state.services
            p = seed(s, identity('Options fixture '), identity('options-fixture_'), options=True)
            for edition in p['editions']:
                review_fixture(s, edition['translation_edition_id'], 1, findings=OPTION_FINDINGS)
            return p

        @app.post('/__test/source/project')
        def create_source_fixture():
            s = app.state.services
            source = ['བོད་ ཡིག།', 'ཆོས་ཀྱི་དབྱིངས།']
            with two_translations():
                p = s.projects.create(
                    ProjectCreate(
                        title=identity('Source fixture '), text='\n\n'.join(source), word_matching=True
                    ),
                    identity('source-fixture_'),
                )
            with s.workspace.repo.transaction() as db:
                ref = s.workspace.repo.artifact(
                    db, {'schema_version': 1, 'actor': 'source browser fixture; no model output'}
                )
            s.projects.segment(
                p['source_edition']['active_text_version_id'],
                [
                    SegmentProposal(
                        text=text,
                        type='prose',
                        formatting='body',
                        list_item_id=None,
                        boundary_uncertain=False,
                        boundary_reason=None,
                    )
                    for text in source
                ],
                ref,
            )
            return p

        @app.post('/__test/carry/project')
        def create_carry_fixture():
            # Five translated verse lines, so a correction of line 3 keeps lines 1 and 5 (translation memory,
            # #47).
            s = app.state.services
            lines = [
                ('བོད་ ཡིག།', ['བོད་', 'ཡིག', '།'], 'Tibetan script.'),
                ('ཆོས་ ཉིད།', ['ཆོས་', 'ཉིད', '།'], 'Reality itself.'),
                ('སེམས་ ཉིད།', ['སེམས་', 'ཉིད', '།'], 'Mind itself.'),
                ('རང་ བཞིན།', ['རང་', 'བཞིན', '།'], 'Its own nature.'),
                ('ཡེ་ ཤེས།', ['ཡེ་', 'ཤེས', '།'], 'Primordial wisdom.'),
            ]
            operation_id = identity('carry-fixture_')
            with two_translations():
                p = s.projects.create(
                    ProjectCreate(
                        title=identity('Carry fixture '),
                        text='\n\n'.join(bo for bo, _, _ in lines),
                        word_matching=True,
                    ),
                    operation_id,
                )
            version_id = p['source_edition']['active_text_version_id']
            with s.workspace.repo.transaction() as db:
                provenance = s.workspace.repo.artifact(
                    db, {'schema_version': 1, 'actor': 'carry browser fixture; synthetic translations'}
                )
            s.projects.segment(
                version_id,
                [
                    SegmentProposal(
                        text=bo,
                        type='verse',
                        formatting='body',
                        list_item_id=None,
                        boundary_uncertain=False,
                        boundary_reason=None,
                    )
                    for bo, _, _ in lines
                ],
                provenance,
            )
            for segment_id, (_, words, en) in enumerate(lines, 1):
                translate(s, p, version_id, segment_id, words, en, operation_id, provenance)
            return p

        @app.post('/__test/reader/scale')
        def create_scale_fixture():
            from scale_fixture import seed_scale

            return seed_scale(app.state.services)

        @app.post('/__test/reader/segment/{project_id}/{version_id}')
        def segment_waiting_reader(project_id: str, version_id: str):
            s = app.state.services
            with s.workspace.repo.transaction() as db:
                text = s.workspace.version(db, version_id).source_text
                ref = s.workspace.repo.artifact(
                    db, {'schema_version': 1, 'actor': 'synthetic segmentation arrival; no model output'}
                )
            s.projects.segment(
                version_id,
                [
                    SegmentProposal(
                        text=text,
                        type='prose',
                        formatting='body',
                        list_item_id=None,
                        boundary_uncertain=False,
                        boundary_reason=None,
                    )
                ],
                ref,
            )
            with s.workspace.repo.transaction() as db:
                db.execute(
                    "UPDATE jobs SET state='completed',updated_at=? WHERE project_id=?", (now(), project_id)
                )
            return {'segmented': True}

        @app.post('/__test/backups/run')
        def run_backup_fixture():
            return {'ran': app.state.services.backups.run_next()}

        @app.post('/__test/restored/{task_id}')
        def inspect_restored_fixture(task_id: str):
            from kanava.api import Services

            task = next(t for t in app.state.services.backups.list() if t['task_id'] == task_id)
            restored = Services(task['destination'])
            with restored.workspace.repo.connection() as db:
                return {
                    'projects': restored.workspace.repo.entities(db, 'project'),
                    'drafts': [dict(r) for r in db.execute('SELECT edition_id,segment_id,data FROM drafts')],
                    'jobs': [dict(r) for r in db.execute('SELECT state FROM jobs')],
                }

        @app.post('/__test/resources/run')
        def run_resource_fixture():
            return {'ran': app.state.services.resource_worker.run_next()}

        @app.post('/__test/alignment/complete/{request_id}')
        def complete_alignment_fixture(request_id: str, uncertain: bool = True):
            from kanava.contracts import AlignmentResponse

            services = app.state.services
            r = services.workspace.repo
            request = services.realignment.model_request(request_id)
            with r.transaction() as db:
                context = r.document(db, request.context_ref)
                item = context['binding']
                value = AlignmentResponse(
                    request_id=request_id,
                    translation_edition_id=item['translation_edition_id'],
                    text_version_id=item['text_version_id'],
                    segment_id=item['segment_id'],
                    source_token_snapshot_id=item['base']['source_snapshot_id'],
                    target_text_sha256=item['base']['text_sha256'],
                    alignment=[
                        {
                            'source_token_ids': [
                                t['token_id']
                                for t in context['source_tokens']['tokens']
                                if t['kind'] != 'whitespace'
                            ],
                            'target_token_ids': [
                                t['token_id'] for t in context['target_tokens'] if t['kind'] != 'whitespace'
                            ],
                            'kind': 'lexical',
                            'reason': None,
                            'transliteration_tag': None,
                            'transliteration_profile_ref': None,
                        }
                    ],
                    reason='Browser fixture mapping; not live AI.',
                    uncertainty=['Human semantic review remains required.'] if uncertain else [],
                )
                response_ref = r.artifact(db, value)
                execution = ExecutionRecord(
                    attempt_id=identity('fixture_'),
                    request_id=request_id,
                    operation='alignment',
                    transport='fixture',
                    execution_profile_ref=request.execution_profile_ref,
                    prompt_ref=r.artifact(db, context),
                    response_schema_ref=request.response_schema_ref,
                    stdout_ref=response_ref,
                    stderr_ref=r.artifact(db, b''),
                    response_ref=response_ref,
                    command=[],
                    requested_model='fixture',
                    requested_reasoning='fixture',
                    effective_model=None,
                    effective_reasoning=None,
                    context_verified=True,
                    context_evidence='Isolated browser fixture, not live AI.',
                    exit_code=0,
                    status='completed',
                    started_at=now(),
                    completed_at=now(),
                )
                r.record(db, execution.attempt_id, 'execution', execution)
            result = services.realignment.commit(request_id, value, execution)
            with r.transaction() as db:
                db.execute("UPDATE jobs SET state='completed' WHERE id=?", (item['job_id'],))
            return result

        @app.post('/__test/review/{edition_id}/{segment_id}')
        def complete_review_fixture(edition_id: str, segment_id: int, outcome: str = 'changes_requested'):
            return review_fixture(app.state.services, edition_id, segment_id, outcome)

        @app.post('/__test/final-edit/{edition_id}/{segment_id}')
        def final_edit_fixture(edition_id: str, segment_id: int):
            (
                """The editor's final pass as it is retained: a query as an editorial note and a wording """
                "as a suggestion. No model call."
            )
            from kanava.contracts import AnnotationInput, AnnotationSave, Proposal
            from kanava.integrity import digest

            services = app.state.services
            r = services.workspace.repo
            with r.transaction() as db:
                head, edition = (
                    services.workspace.head(db, edition_id, segment_id),
                    services.workspace.edition(db, edition_id),
                )
                services.annotations.save_in(
                    db,
                    edition.project_id,
                    identity('annotation_'),
                    AnnotationSave(
                        operation_id=identity('final_edit_note_'),
                        expected_revision=0,
                        annotation=AnnotationInput(
                            type='editorial',
                            body=(
                                '“Tibetan”\n\nKeep the language name, or say “written Tibetan” as elsewhere?'
                            ),
                            tags=['Final edit'],
                            text_version_id=head['text_version_id'],
                            translation_edition_id=edition_id,
                            segment_id=segment_id,
                        ),
                    ),
                    actor='agent',
                    notify=False,
                )
                proposal = Proposal(
                    proposal_id=identity('proposal_'),
                    request_id=None,
                    attempt_id=None,
                    project_id=edition.project_id,
                    translation_edition_id=edition_id,
                    text_version_id=head['text_version_id'],
                    segment_id=segment_id,
                    base_revision=head['revision'],
                    base_draft_sequence=0,
                    base_text_sha256=digest(head['target_text']),
                    start=0,
                    end=len(head['target_text']),
                    old_text=head['target_text'],
                    new_text='Tibetan, plainly said.',
                    reason='Final edit · Let the line land on its noun.',
                    policy_snapshot_ref=head['policy_snapshot_ref'],
                    source_token_snapshot_id=head['source_token_snapshot_id'],
                    created_at=now(),
                )
                services.editor.add_proposal_in(db, proposal)
            return {'proposal_id': proposal.proposal_id}

        @app.post('/__test/research/complete/{request_id}')
        def complete_research_fixture(request_id: str):
            services = app.state.services
            r = services.workspace.repo
            with r.transaction() as db:
                request = r.load(db, request_id, ModelRequest, 'model_request')
                context = r.document(db, request.context_ref)
                span = context['allowed_target_spans'][0]
                value = ResearchResponse.model_validate(
                    {
                        'title': 'Browser research fixture',
                        'sections': [
                            {
                                'heading': 'Rendering',
                                'text': (
                                    'This fixture demonstrates selection-bound suggestions. It is not live '
                                    'AI output.'
                                ),
                                'reference_ids': [],
                            }
                        ],
                        'alternatives': [],
                        'uncertainty': [],
                        'proposals': [
                            {
                                'start': span['start'],
                                'end': span['end'],
                                'old_text': context['target_base']['text'][span['start'] : span['end']],
                                'new_text': 'Tibetan writing.',
                                'reason': 'Browser acceptance fixture.',
                            }
                        ],
                    }
                )
                response_ref = r.artifact(db, value)
                execution = ExecutionRecord(
                    attempt_id=identity('fixture_'),
                    request_id=request_id,
                    operation='research',
                    transport='fixture',
                    execution_profile_ref=request.execution_profile_ref,
                    prompt_ref=r.artifact(db, context),
                    response_schema_ref=request.response_schema_ref,
                    stdout_ref=response_ref,
                    stderr_ref=r.artifact(db, b''),
                    response_ref=response_ref,
                    command=[],
                    requested_model='fixture',
                    requested_reasoning='fixture',
                    effective_model=None,
                    effective_reasoning=None,
                    context_verified=True,
                    context_evidence='Isolated browser fixture, not live AI.',
                    exit_code=0,
                    status='completed',
                    started_at=now(),
                    completed_at=now(),
                )
                r.record(db, execution.attempt_id, 'execution', execution)
            result = services.research.commit(request_id, value, execution)
            with r.transaction() as db:
                row, _ = r.entity(db, request_id, kind='research_request')
                db.execute("UPDATE jobs SET state='completed' WHERE id=?", (row['job_id'],))
            return result

        @app.post('/__test/history/project')
        def history_fixture():
            services = app.state.services
            project = seed(
                services,
                title=identity('Bounded history fixture '),
                operation_id=identity('history-fixture_'),
            )
            pid = project['project']['project_id']
            with services.workspace.repo.transaction() as db:
                for index in range(65):
                    job_id, run_id = identity('fixture_job_'), identity('fixture_run_')
                    run = {
                        'schema_version': 1,
                        'current_stage': 'retained_fixture',
                        'current_segment': 1,
                        'total_segments': 1,
                        'completed_segments': 1,
                        'failed_segments': 0,
                        'state': 'completed',
                        'error': None,
                    }
                    services.workspace.repo.put_entity(db, run_id, 'pipeline_run', run, 0, pid)
                    db.execute(
                        'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (job_id, pid, run_id, 'review', '{}', 'completed', None, None, now(), now()),
                    )
                    if index == 64:
                        for step in range(85):
                            services.workspace.repo.put_entity(
                                db,
                                identity('fixture_step_'),
                                'run_step',
                                {
                                    'key': f'fixture-step-{step}',
                                    'operation': 'fixture',
                                    'state': 'completed',
                                    'request_id': None,
                                    'error': None,
                                    'attempt_ids': [],
                                },
                                0,
                                run_id,
                            )
            return project

        # Two people on one shared project, as hosted Kanava names them (#400): a request with the cookie
        # kanava-test-person acts as that account, and both can open every project here. Without it, nothing
        # changes.
        app.state.services.workspace.repo.project_people = lambda project_id: PEOPLE
        app.state.services.workspace.repo.agent_grant = AGENTS.get
        # Only publication work is enabled in this temporary fixture library.
        # Keep the server and its renderer inside the TemporaryDirectory lifetime.
        app.state.services.publication_tasks.start()
        try:
            uvicorn.run(as_person(app), host='127.0.0.1', port=8754, log_level='warning')
        finally:
            app.state.services.publication_tasks.stop()
