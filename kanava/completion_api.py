"""Register the additive editorial workflow routes."""

from .glossary_browser import register_routes as register_glossary_browser
from .history_pages import HistoryPages
from .note_api import register_note_routes
from .routes import editorial, jobs, library, passages, phonetics, policies, projects, publications, sources
from .translation_versions import register_routes as register_versions


def register_completion_routes(app, services):
    register_versions(app, services)
    register_note_routes(app, services)
    register_glossary_browser(app, services)
    passages.register_translation_issue_route(app, services)
    policies.register_glossary_table_routes(app, services)
    library.register_library_routes(app, services)
    projects.register_management_routes(app, services)
    editorial.register_editorial_routes(app, services)
    publications.register_publication_task_routes(app, services)
    policies.register_policy_recovery_routes(app, services)
    sources.register_source_passage_route(app, services)
    policies.register_policy_impact_route(app, services)
    phonetics.register_phonetic_editing_routes(app, services)

    histories = HistoryPages(services)
    jobs.register_job_usage_routes(app, services, histories)
    library.register_desk_routes(app, services)
    jobs.register_history_routes(app, services, histories)
