"""Organization and project permissions for agent reference dictionaries."""

from .contracts import DictionaryCatalog, Project, ReferenceDictionarySelection
from .errors import fail
from .storage import AUDIT_ACTOR

KEY = 'reference_dictionaries'
NO_DICTIONARIES = (
    'Use the Organization glossary and your own language knowledge. '
    'Do not consult any other dictionary or glossary.'
)
GLOSSARY_DEFINITION = (
    'Organization glossary means the governing terminology supplied in this policy. '
    'Reference dictionaries are the separately installed dictionaries by other authors.'
)


def selected(r, db, scope):
    data, version = r.setting(db, scope, KEY, {'sources': []})
    return ReferenceDictionarySelection.model_validate(data).sources, version


def allowed(r, db, project_id):
    r.entity(db, project_id, Project, 'project')
    organization, _ = selected(r, db, 'global')
    project, _ = selected(r, db, project_id)
    return sorted(set(organization).intersection(project))


def policy(r, db, project_id):
    sources = allowed(r, db, project_id)
    return {
        'organization_glossary': GLOSSARY_DEFINITION,
        'allowed_sources': sources,
        'instructions': NO_DICTIONARIES
        if not sources
        else (
            'Use the Organization glossary and your own language knowledge. '
            'You may consult only these Reference dictionaries: ' + ', '.join(sources) + '. '
            'Do not consult any other dictionary or glossary. '
            'Reference dictionaries do not override the Organization glossary.'
        ),
    }


def validate(r, db, sources, *, project=False):
    if len(sources) != len(set(sources)):
        fail('SCHEMA_INVALID', 'Choose each Reference dictionary once.')
    if sources:
        binding, _ = r.setting(db, 'global', 'dictionary_catalog')
        catalog = r.load(db, binding['catalog_id'], DictionaryCatalog, 'dictionary_catalog')
        if set(sources) - {entry.label for entry in catalog.entries}:
            fail('SCHEMA_INVALID', 'Choose Reference dictionaries from the current catalog.')
    if project and set(sources) - set(selected(r, db, 'global')[0]):
        fail('DICTIONARY_FORBIDDEN', 'The organization has not allowed these Reference dictionaries.', 403)


def require_user():
    if AUDIT_ACTOR.get() == 'agent':
        fail('DICTIONARY_FORBIDDEN', 'Only a user can change Reference dictionary permissions.', 403)


def save(services, scope, request):
    require_user()
    data = ReferenceDictionarySelection.model_validate(request.data).model_dump()
    r = services.workspace.repo
    with r.transaction() as db:
        if scope != 'global':
            r.entity(db, scope, Project, 'project')
        validate(r, db, data['sources'], project=scope != 'global')
        before = services.policies.review_context(db, 'global' if scope == 'global' else 'project', scope)
        version = r.save_setting(db, scope, KEY, data, request.expected_version)
        services.pipeline.policy_changed(db, before)
        return {'data': data, 'version': version}


def overview(services, project_id=None):
    r = services.workspace.repo
    with r.connection() as db:
        organization, organization_version = selected(r, db, 'global')
        project, project_version = selected(r, db, project_id) if project_id else ([], 0)
        effective = allowed(r, db, project_id) if project_id else []
        catalog = services.dictionaries.catalog(db)
        return {
            'organization': {'data': {'sources': organization}, 'version': organization_version},
            'project': {'data': {'sources': project}, 'version': project_version},
            'allowed_sources': effective,
            'sources': [
                {'label': source.label, 'title': source.title}
                for source in catalog.entries
                if not project_id or source.label in organization
            ],
        }


def constrain(r, db, project_id, sources):
    if project_id is None:
        fail('DICTIONARY_SCOPE_REQUIRED', 'Agent dictionary lookup requires a project_id.', 403)
    permitted = allowed(r, db, project_id)
    if sources is not None and set(sources) - set(permitted):
        fail('DICTIONARY_FORBIDDEN', 'These Reference dictionaries are not allowed for this project.', 403)
    return permitted if sources is None else sources


def execution_policy(r, db, project_id, context):
    """Recheck queued research before delivery or acceptance after a permission change."""
    current = policy(r, db, project_id)
    references = context.get('supplied_references', context.get('consulted_references', []))
    if any(
        item.get('kind') == 'dictionary_entry'
        and item.get('content', {}).get('source_label') not in current['allowed_sources']
        for item in references
    ):
        fail(
            'DICTIONARY_ACCESS_CHANGED',
            'Reference dictionary permissions changed. Start a new research request.',
            409,
        )
    return current
