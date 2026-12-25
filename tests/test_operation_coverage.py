import re
from pathlib import Path

from kanava import agent_cli, agent_review
from tests.test_shared_project_routes import route_apps as route_apps

# Each caller is a place in frontend/src. A few routes share an operation with
# a different path used by the app. Those entries name the equivalent caller.
HUMAN_CALLERS = {
    ('DELETE', '/api/projects/{project_id}/access/{member_id}'): 'management.ts:mountAccess',
    ('DELETE', '/api/publications/{publication_id}'): 'publications.ts:deleteSaved',
    # Settings › Agent access (hosted) lists the account's agent access, each with Revoke.
    ('DELETE', '/auth/agents/{credential_id}'): 'agent_access.ts:agentAccessPanel',
    # An agent revokes its own credential; a person revokes it in Settings › Agent access.
    ('DELETE', '/auth/tokens'): 'agent_access.ts:agentAccessPanel',
    ('GET', '/api/appearance/context'): 'appearance.ts:readInitial',
    ('GET', '/api/appearance/presets/{preset_id}/export'): 'appearance.ts:panel',
    ('GET', '/api/appearance/registry'): 'appearance.ts:readInitial',
    ('GET', '/api/artifacts/{ref}'): 'source_content.ts:sourceObject',
    ('GET', '/api/backups'): 'backups.ts:mount',
    ('GET', '/api/backups/{task_id}/download'): 'backups.ts:renderStatus',
    ('GET', '/api/projects/{project_id}/work-backup'): 'management.ts:mount',
    # Import answers with the same receipt and opens the work; Processing › Imported English names its
    # package.
    ('GET', '/api/completed-packages/{package_id}'): 'completed_import.ts:completedImportForm',
    # Processing › Imported English: Download the imported package.
    ('GET', '/api/completed-packages/{package_id}/export'): 'imported_acceptance.ts:importedPanel',
    ('GET', '/api/completed-packages/{package_id}/files/{path:path}'): 'note_body.ts:renderNoteBody',
    # /concordance/sources returns the same status in shared.
    ('GET', '/api/concordance'): 'concordance_sources.ts:mountConcordanceSources',
    # Research › Tibetan concordance › Earlier searches, each with the answer it got.
    ('GET', '/api/concordance/history'): 'research.ts:concordance',
    ('GET', '/api/concordance/sources'): 'concordance_sources.ts:mountConcordanceSources',
    ('GET', '/api/corpus'): 'research.ts:run',
    ('GET', '/api/dictionaries'): 'dictionaries.ts:mount',
    ('GET', '/api/dictionaries/access'): 'dictionary_access.ts:mountDictionaryAccess',
    ('GET', '/api/dictionaries/lookup'): 'words.ts:lookUp',
    # Finish and translate reports what was kept; each passage's Review says whether its English was carried,
    # or why not.
    ('GET', '/api/editions/{edition_id}/carry-forward'): 'passage_conversation.ts:MEMORY_REASONS',
    ('GET', '/api/editions/{edition_id}/editing-position'): 'viewport.ts:mount',
    ('GET', '/api/editions/{edition_id}/imported-acceptance'): 'imported_acceptance.ts:importedStatus',
    ('GET', '/api/editions/{edition_id}/note-counts'): 'workbench_inspector.ts:refreshNoteCounts',
    ('GET', '/api/editions/{edition_id}/policy-context'): 'library_details.ts:load',
    ('GET', '/api/editions/{edition_id}/policy-drafts'): 'glossary_pane.ts:mount',
    ('GET', '/api/editions/{edition_id}/policy-recovery-history'): 'policy_extras.ts:load',
    ('GET', '/api/editions/{edition_id}/reading-index'): 'workbench_text.ts:loadRows',
    ('GET', '/api/editions/{edition_id}/reading-position'): 'viewport.ts:mount',
    # The reading index lists the same passages.
    ('GET', '/api/editions/{edition_id}/segments'): 'workbench_text.ts:loadRows',
    ('GET', '/api/editions/{edition_id}/segments/{segment_id}'): 'workbench_text.ts:renderRow',
    ('GET', '/api/editions/{edition_id}/segments/{segment_id}/external-reviews'): 'external_reviews.ts:load',
    ('GET', '/api/editions/{edition_id}/segments/{segment_id}/history'): 'workbench_inspector.ts:events',
    # The passage's History lists the same revisions.
    (
        'GET',
        '/api/editions/{edition_id}/segments/{segment_id}/history-page',
    ): 'translation_versions.ts:refresh',
    (
        'GET',
        '/api/editions/{edition_id}/segments/{segment_id}/source-evidence',
    ): 'golden_edition.ts:showSourceEvidence',
    ('GET', '/api/editions/{edition_id}/segments/{segment_id}/versions'): 'translation_versions.ts:refresh',
    (
        'GET',
        '/api/editions/{edition_id}/segments/{segment_id}/versions/{record_id}/comparison',
    ): 'translation_versions.ts:card',
    ('GET', '/api/editions/{edition_id}/summary'): 'management.ts:duplicate',
    ('GET', '/api/editions/{edition_id}/unresolved'): 'workbench_text.ts:moveFinding',
    ('GET', '/api/execution/preflight'): 'main.ts:renderChipPanel',
    ('GET', '/api/golden-editions'): 'golden_edition.ts:start',
    ('GET', '/api/golden-editions/{preparation_id}'): 'golden_edition.ts:load',
    ('GET', '/api/golden-editions/{preparation_id}/text'): 'golden_edition.ts:turnPage',
    ('GET', '/api/golden-editions/{preparation_id}/variant'): 'golden_deck.ts:load',
    ('GET', '/api/guideline-presets'): 'policy_extras.ts:load',
    # Processing shows each run with its steps.
    ('GET', '/api/jobs/{job_id}'): 'processing_history.ts:processingHistory',
    # Processing shows each step's failed attempts and why they failed.
    ('GET', '/api/jobs/{job_id}/failures-page'): 'processing_history.ts:read',
    ('GET', '/api/jobs/{job_id}/steps-page'): 'processing_history.ts:read',
    ('GET', '/api/jobs/{job_id}/summary'): 'processing_history.ts:processingHistory',
    ('GET', '/api/library'): 'library_browser.ts:load',
    ('GET', '/api/library/desk'): 'library_browser.ts:summarise',
    # Settings › Models › Usage across the library.
    ('GET', '/api/library/token-usage'): 'model_catalog.ts:modelsPanel',
    ('GET', '/api/library/waiting'): 'library_browser.ts:loadWaiting',
    ('GET', '/api/memory'): 'words.ts:selectionAnswers',
    # The app sends a write again with its operation ID and gets the retained receipt (as Mark project Ready
    # does).
    ('GET', '/api/operations/{operation_id}'): 'project_ready.ts:approve',
    ('GET', '/api/phonetic-drafts/{draft_id}'): 'phonetic_editing.ts:load',
    ('GET', '/api/policies'): 'policies.ts:sharedCollections',
    ('GET', '/api/policies/{policy_id}/history'): 'policies.ts:page',
    # The same impact, a page at a time.
    ('GET', '/api/policies/{policy_id}/impact'): 'policy_extras.ts:load',
    ('GET', '/api/policies/{policy_id}/impact-page'): 'policy_extras.ts:load',
    ('GET', '/api/policies/{policy_id}/revisions/{revision}'): 'glossary_pane.ts:export',
    ('GET', '/api/policies/{policy_id}/table'): 'glossary_pane.ts:table',
    ('GET', '/api/policies/{policy_id}/usage'): 'policies.ts:collectionUsage',
    ('GET', '/api/policy-drafts/{draft_id}'): 'policies.ts:show',
    ('GET', '/api/policy-drafts/{draft_id}/checkpoints'): 'policy_extras.ts:showCheckpoints',
    ('GET', '/api/policy-drafts/{draft_id}/checkpoints/{record_id}'): 'policy_extras.ts:showCheckpoints',
    ('GET', '/api/policy-imports/previews/{preview_id}/report'): 'policy_imports.ts:mapping',
    ('GET', '/api/policy-imports/previews/{preview_id}/rows'): 'policy_imports.ts:load',
    ('GET', '/api/projects'): 'main.ts:reloadLibrary',
    ('GET', '/api/projects/{project_id}'): 'library_details.ts:load',
    ('GET', '/api/projects/{project_id}/access'): 'management.ts:mountAccess',
    # Notes and the passage's Review list the same notes.
    ('GET', '/api/projects/{project_id}/annotations'): 'note_threads.ts:load',
    # Notes, with the same kind, state and search filters.
    ('GET', '/api/projects/{project_id}/editorial/notes'): 'note_threads.ts:load',
    ('GET', '/api/projects/{project_id}/editorial/notes/{annotation_id}'): 'main.ts:projectMatch',
    ('GET', '/api/projects/{project_id}/editorial/resources/{kind}'): 'editorial.ts:load',
    ('GET', '/api/projects/{project_id}/editorial/{entity_id}/history'): 'editorial.ts:load',
    ('GET', '/api/projects/{project_id}/glossary'): 'workbench_inspector.ts:addTerm',
    ('GET', '/api/projects/{project_id}/glossary/search'): 'main.ts:terms',
    # Processing lists the same runs, a page at a time.
    ('GET', '/api/projects/{project_id}/jobs'): 'processing_history.ts:processingHistory',
    ('GET', '/api/projects/{project_id}/jobs-page'): 'processing_history.ts:processingHistory',
    # The project read includes the same pipeline settings.
    ('GET', '/api/projects/{project_id}/pipeline'): 'main.ts:readProject',
    ('GET', '/api/projects/{project_id}/place'): 'library_browser.ts:summarise',
    ('GET', '/api/projects/{project_id}/publication-history'): 'publications.ts:refresh',
    ('GET', '/api/projects/{project_id}/publication-tasks'): 'publications.ts:loadTasks',
    # Publication history includes the same saved publications.
    ('GET', '/api/projects/{project_id}/publications'): 'publications.ts:refresh',
    ('GET', '/api/projects/{project_id}/ready'): 'project_ready.ts:check',
    ('GET', '/api/projects/{project_id}/research'): 'research.ts:refresh',
    # External review (the review-* protocol) is how an agent reviews a draft; a person uses the app's own
    # review. Each passage's Review shows the external review records of every run.
    ('GET', '/api/projects/{project_id}/review-runs'): 'external_reviews.ts:load',
    ('GET', '/api/projects/{project_id}/search'): 'main.ts:passages',
    ('GET', '/api/projects/{project_id}/source-drafts'): 'editorial.ts:variant',
    ('GET', '/api/projects/{project_id}/sources/{version_id}/comparison'): 'management.ts:load',
    # Processing shows the selected source, its editions and the active run.
    ('GET', '/api/projects/{project_id}/start-context'): 'processing_history.ts:processingHistory',
    ('GET', '/api/projects/{project_id}/status'): 'processing_history.ts:processingHistory',
    ('GET', '/api/projects/{project_id}/threads'): 'note_threads.ts:load',
    ('GET', '/api/projects/{project_id}/threads/{note_id}/comments'): 'note_threads.ts:loadComments',
    ('POST', '/api/projects/{project_id}/voice'): 'voice_notes.ts:uploadVoice',
    ('GET', '/api/projects/{project_id}/threads/{note_id}/voice'): 'voice_notes.ts:voiceSource',
    ('GET', '/api/projects/{project_id}/token-usage'): 'processing_history.ts:processingHistory',
    # Project sign-off reads the same readiness report.
    ('GET', '/api/projects/{project_id}/translation-workflow'): 'project_ready.ts:check',
    ('GET', '/api/projects/{project_id}/workspace'): 'workspace_preferences.ts:readWorkspace',
    # A saved publication's preview in Publish shows its captured document.
    ('GET', '/api/publication-documents/{document_id}'): 'publications.ts:showSaved',
    ('GET', '/api/publication-tasks/{task_id}'): 'publications.ts:publish',
    ('GET', '/api/publications/{publication_id}/outputs/{format_}'): 'publications.ts:showSaved',
    ('GET', '/api/publications/{publication_id}/preview'): 'publications.ts:showSaved',
    ('GET', '/api/research/{result_id}'): 'research.ts:show',
    ('GET', '/api/review-contexts/{context_id}/evidence'): 'external_reviews.ts:load',
    ('GET', '/api/review-records/{record_id}'): 'external_reviews.ts:loadHistory',
    # Review shows where each passage's external review stands.
    ('GET', '/api/review-runs/{run_id}/status'): 'external_reviews.ts:load',
    # Words shows the glossary terms that apply to each passage; Review raises the glossary checks.
    ('GET', '/api/review-runs/{run_id}/terminology'): 'words.ts:passageTerms',
    ('GET', '/api/settings/models'): 'model_catalog.ts:modelsPanel',
    # Settings › Connections: each provider's sign-in, connected and disconnected there.
    ('GET', '/api/settings/providers/{provider}'): 'connections.ts:connectionsPanel',
    ('DELETE', '/api/settings/providers/{provider}'): 'connections.ts:connectionsPanel',
    ('GET', '/api/settings/providers/{provider}/sign-in'): 'connections.ts:providerRow',
    ('POST', '/api/settings/providers/{provider}/sign-in'): 'connections.ts:providerRow',
    ('DELETE', '/api/settings/providers/{provider}/sign-in'): 'connections.ts:providerRow',
    ('POST', '/api/settings/providers/{provider}/sign-in/code'): 'connections.ts:providerRow',
    # Each setting is read in the section that changes it, as Dictionaries reads its preferences.
    ('GET', '/api/settings/{scope}/{key}'): 'dictionaries.ts:mount',
    ('GET', '/api/source-drafts/{draft_id}'): 'main.ts:openProject',
    ('GET', '/api/source-drafts/{draft_id}/index'): 'viewport.ts:mount',
    ('GET', '/api/source-drafts/{draft_id}/position'): 'viewport.ts:mount',
    ('GET', '/api/source-drafts/{draft_id}/preview'): 'source_editor.ts:preview',
    ('GET', '/api/source-editions/{source_id}/phonetic-exceptions'): 'phonetic_editing.ts:exceptions',
    # Each passage's phonetics come with its row.
    ('GET', '/api/source-editions/{source_id}/phonetics'): 'viewport.ts:readWindow',
    # The phonetic editor read includes the current revision.
    ('GET', '/api/source-editions/{source_id}/phonetics/{segment_id}'): 'phonetic_editing.ts:phoneticEditor',
    (
        'GET',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/editor',
    ): 'phonetic_editing.ts:phoneticEditor',
    ('GET', '/api/sources/{version_id}'): 'main.ts:projectMatch',
    ('GET', '/api/sources/{version_id}/lineage'): 'management.ts:lineage',
    ('GET', '/api/sources/{version_id}/segments/{segment_id}'): 'main.ts:projectMatch',
    # Settings › Agent access (hosted) lists the account's agent access, revoked access included.
    ('GET', '/auth/agents'): 'agent_access.ts:agentAccessPanel',
    # Settings › Agent access (hosted) says who is signed in, in which library.
    ('GET', '/auth/session'): 'agent_access.ts:agentAccessPanel',
    ('PATCH', '/api/editions/{edition_id}'): 'management.ts:editions',
    ('PATCH', '/api/policies/{policy_id}/table'): 'glossary_session.ts:flush',
    ('PATCH', '/api/projects/{project_id}'): 'management.ts:selectSource',
    ('PATCH', '/api/projects/{project_id}/management'): 'management.ts:mount',
    ('PATCH', '/api/projects/{project_id}/pipeline'): 'main.ts:setPipeline',
    ('PATCH', '/api/projects/{project_id}/threads/{note_id}'): 'note_threads.ts:changeNote',
    ('PATCH', '/api/source-editions/{source_id}'): 'management.ts:sources',
    ('POST', '/api/appearance/presets'): 'appearance.ts:presetDialog',
    ('POST', '/api/appearance/presets/import'): 'appearance.ts:panel',
    ('POST', '/api/appearance/presets/{preset_id}/apply'): 'appearance.ts:panel',
    ('POST', '/api/backups'): 'backups.ts:mount',
    ('POST', '/api/backups/import'): 'backups.ts:mount',
    ('POST', '/api/backups/restore'): 'backups.ts:mount',
    ('POST', '/api/backups/{task_id}/retry'): 'backups.ts:renderStatus',
    ('POST', '/api/completed-packages/import'): 'completed_packages.ts:importCompleted',
    ('POST', '/api/completed-packages/inspect'): 'completed_packages.ts:inspectCompleted',
    # /inspect calls the same handler.
    ('POST', '/api/completed-packages/validate'): 'completed_packages.ts:inspectCompleted',
    ('POST', '/api/concordance/query'): 'research.ts:run',
    ('POST', '/api/concordance/sources'): 'concordance_sources.ts:mountConcordanceSources',
    ('POST', '/api/dictionaries/catalogs/{catalog_id}/select'): 'dictionaries.ts:renderSources',
    ('POST', '/api/dictionaries/install'): 'dictionaries.ts:renderSources',
    ('POST', '/api/dictionaries/refresh'): 'dictionaries.ts:renderSources',
    ('POST', '/api/dictionaries/tasks/{task_id}/control'): 'dictionaries.ts:renderTasks',
    ('POST', '/api/dictionaries/{label}/import'): 'dictionaries.ts:renderSources',
    ('POST', '/api/dictionaries/{label}/select'): 'dictionaries.ts:renderSources',
    # Finish and translate carries the unchanged English in the same operation.
    ('POST', '/api/editions/{edition_id}/carry-forward'): 'source_editor.ts:preview',
    ('POST', '/api/editions/{edition_id}/duplicate'): 'management.ts:duplicate',
    ('POST', '/api/editions/{edition_id}/editing-window'): 'viewport.ts:readWindow',
    ('POST', '/api/editions/{edition_id}/imported-acceptance'): 'imported_acceptance.ts:importedPanel',
    ('POST', '/api/editions/{edition_id}/reading-window'): 'viewport.ts:readWindow',
    ('POST', '/api/editions/{edition_id}/review-again'): 'main.ts:reviewAgain',
    # Accept draft, and Mark Ready on an older server that does not accept the draft itself.
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/commit',
    ): 'passage_ready.ts:acceptDraft',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/fix'): 'workbench_inspector.ts:requestFix',
    ('POST', '/api/editions/{edition_id}/segments/merge'): 'workbench_passages.ts:changePassages',
    ('POST', '/api/editions/{edition_id}/segments/split'): 'workbench_passages.ts:changePassages',
    ('POST', '/api/editions/{edition_id}/segments/undo'): 'workbench_passages.ts:changePassages',
    ('GET', '/api/editions/{edition_id}/successor'): 'workbench_passages.ts:followPassages',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/memory-suggestions',
    ): 'workbench_inspector.ts:useMemorySuggestion',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/options',
    ): 'passage_options.ts:takeOption',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/points/{point_id}',
    ): 'passage_conversation.ts:decidePoint',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/ready'): 'passage_ready.ts:once',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/review',
    ): 'workbench_inspector.ts:requestReview',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/restore/{revision}',
    ): 'workbench_inspector.ts:restoreRevision',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/reuse',
    ): 'workbench_inspector.ts:researchPanel',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/source-tokens',
    ): 'workbench_text.ts:editWordBoundaries',
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/source-tokens/adopt',
    ): 'workbench_inspector.ts:adoptionSection',
    # A person settles a translator's questions with Keep the wording on their point in Review (#416); an
    # agent's resolution also keeps its investigation as a source note.
    (
        'POST',
        '/api/editions/{edition_id}/segments/{segment_id}/translation-issues/resolve',
    ): 'passage_conversation.ts:decidePoint',
    ('POST', '/api/golden-editions'): 'golden_edition.ts:start',
    ('POST', '/api/golden-editions/{preparation_id}/control'): 'golden_edition.ts:control',
    ('POST', '/api/golden-editions/{preparation_id}/reading/clear'): 'golden_deck.ts:undo',
    ('POST', '/api/golden-editions/{preparation_id}/readings'): 'golden_edition.ts:submitAdding',
    ('POST', '/api/golden-editions/{preparation_id}/readings/change'): 'golden_edition.ts:submitEditing',
    ('POST', '/api/golden-editions/{preparation_id}/readings/remove'): 'golden_edition.ts:removeOwn',
    ('POST', '/api/guideline-presets/import'): 'policy_extras.ts:guidelinePresets',
    ('POST', '/api/jobs/{job_id}/control'): 'workbench_inspector.ts:controlFix',
    ('POST', '/api/policies/{policy_id}/restore'): 'policies.ts:page',
    ('POST', '/api/policy-drafts/{draft_id}/apply'): 'policies.ts:show',
    ('POST', '/api/policy-drafts/{draft_id}/compare'): 'policy_drafts.ts:compare',
    ('POST', '/api/policy-drafts/{draft_id}/copy'): 'policies.ts:show',
    ('POST', '/api/policy-drafts/{draft_id}/discard'): 'policy_drafts.ts:discard',
    ('POST', '/api/policy-drafts/{draft_id}/merge'): 'policy_drafts.ts:merge',
    ('POST', '/api/policy-drafts/{draft_id}/preset-use'): 'policies.ts:edit',
    ('POST', '/api/policy-drafts/{draft_id}/recover-checkpoint'): 'policy_extras.ts:showCheckpoints',
    ('POST', '/api/policy-imports/previews'): 'policy_imports.ts:mapping',
    ('POST', '/api/policy-imports/previews/{preview_id}/accept'): 'policy_imports.ts:mapping',
    ('POST', '/api/policy-imports/sources'): 'policy_imports.ts:importPolicies',
    ('POST', '/api/projects'): 'places/library.ts:newProject',
    # New project, then Import collection with the same JSON file and Use for this project.
    ('POST', '/api/projects/policy-setup'): 'policy_imports.ts:importPolicies',
    ('POST', '/api/projects/{project_id}/annotations/{annotation_id}/reattach'): 'editorial.ts:reattach',
    ('POST', '/api/projects/{project_id}/annotations/{annotation_id}/variant-draft'): 'editorial.ts:variant',
    # A person attaches a source's reading to a passage as a Research reference note with its bibliography
    # reference.
    ('POST', '/api/projects/{project_id}/concordance/records'): 'thread_composer.ts:submit',
    ('POST', '/api/projects/{project_id}/editions'): 'management.ts:addEdition',
    ('POST', '/api/projects/{project_id}/glossary/collections'): 'glossary_pane.ts:create',
    ('POST', '/api/projects/{project_id}/languages'): 'management.ts:addLanguage',
    ('POST', '/api/projects/{project_id}/process'): 'processing_history.ts:processingHistory',
    ('POST', '/api/projects/{project_id}/processing/resume'): 'processing_status.ts:resumeProcessing',
    ('POST', '/api/projects/{project_id}/publication-documents'): 'publications.ts:publish',
    ('POST', '/api/projects/{project_id}/publication-preview'): 'publications.ts:preview',
    ('POST', '/api/projects/{project_id}/publication-problems'): 'publications.ts:countProblems',
    ('POST', '/api/projects/{project_id}/publication-tasks'): 'publications.ts:publish',
    # Publish queues the same render operation.
    ('POST', '/api/projects/{project_id}/publications'): 'publications.ts:publish',
    ('POST', '/api/projects/{project_id}/research'): 'workbench_inspector.ts:researchPanel',
    # Review again reviews every passage of the edition; a person reviews in each passage's Review.
    ('POST', '/api/projects/{project_id}/review-runs'): 'main.ts:reviewAgain',
    # Import collection and Use for this project, then Translate untranslated passages in Processing.
    ('POST', '/api/projects/{project_id}/start'): 'processing_history.ts:processingHistory',
    ('POST', '/api/projects/{project_id}/threads'): 'thread_composer.ts:submit',
    ('POST', '/api/projects/{project_id}/threads/{note_id}/retry'): 'note_threads.ts:retryNote',
    ('POST', '/api/proposals/decide'): 'workbench_inspector.ts:decideSuggestion',
    ('POST', '/api/publication-tasks/{task_id}/control'): 'publications.ts:loadTasks',
    ('POST', '/api/publications/{publication_id}/reader'): 'publications.ts:publishToReader',
    ('POST', '/api/research/{result_id}/pin'): 'research.ts:result',
    # Translate shows the passage's Tibetan among its neighbours, with its notes and references.
    ('POST', '/api/review-contexts/{context_id}/pages'): 'workbench_text.ts:renderRow',
    # A person's own reading of the Tibetan is kept as a note on the passage.
    ('POST', '/api/review-contexts/{context_id}/reading'): 'thread_composer.ts:submit',
    # Translate shows the passage's Tibetan among its neighbours, with its notes and references.
    ('POST', '/api/review-runs/{run_id}/segments/{segment_id}/contexts'): 'workbench_text.ts:renderRow',
    # A person corrects the English in the passage; accepting it makes the revision.
    ('POST', '/api/review-runs/{run_id}/segments/{segment_id}/corrections'): 'drafts.ts:flush',
    # Another person checks the passage in Review: Keep the wording or Ask the translator.
    (
        'POST',
        '/api/review-runs/{run_id}/segments/{segment_id}/verifications',
    ): 'passage_conversation.ts:decidePoint',
    # A person's review is theirs (You); it needs no execution session.
    ('POST', '/api/review-runs/{run_id}/sessions'): 'passage_conversation.ts:decidePoint',
    ('POST', '/api/settings/models/refresh'): 'model_catalog.ts:update',
    ('POST', '/api/source-drafts/{draft_id}/abandon'): 'source_editor.ts:abandon',
    ('POST', '/api/source-drafts/{draft_id}/finish'): 'source_editor.ts:preview',
    ('POST', '/api/source-drafts/{draft_id}/window'): 'viewport.ts:readWindow',
    # Edit source, then Finish and translate, derives the corrected source edition.
    ('POST', '/api/source-editions/{source_id}/derive'): 'source_editor.ts:preview',
    ('POST', '/api/source-editions/{source_id}/drafts/open'): 'places/source.ts:sourceDraft',
    (
        'POST',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/candidates/accept',
    ): 'phonetic_editing.ts:phoneticEditor',
    (
        'POST',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/draft/accept',
    ): 'phonetic_editing.ts:accept',
    (
        'POST',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/draft/recover',
    ): 'phonetic_editing.ts:load',
    (
        'POST',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/generate',
    ): 'phonetic_editing.ts:phoneticEditor',
    # Word boundaries shows the passage's word grouping and saves a corrected one.
    (
        'POST',
        '/api/sources/{version_id}/segments/{segment_id}/tokenize',
    ): 'workbench_text.ts:editWordBoundaries',
    ('PUT', '/api/account/library'): 'backups.ts:renderStatus',
    ('PUT', '/api/appearance/preferences'): 'appearance.ts:writeLayer',
    ('PUT', '/api/appearance/presets/{preset_id}'): 'appearance.ts:presetDialog',
    ('PUT', '/api/backups/preferences'): 'backups.ts:mount',
    ('PUT', '/api/editions/{edition_id}/editing-position'): 'viewport.ts:flush',
    ('PUT', '/api/editions/{edition_id}/reading-position'): 'viewport.ts:flush',
    ('PUT', '/api/editions/{edition_id}/segments/{segment_id}/draft'): 'drafts.ts:flush',
    ('PUT', '/api/golden-editions/{preparation_id}/reading'): 'golden_deck.ts:record',
    ('PUT', '/api/golden-editions/{preparation_id}/sources'): 'golden_edition.ts:drawSources',
    ('PUT', '/api/guideline-presets/{preset_id}'): 'policy_extras.ts:put',
    ('PUT', '/api/policies/{policy_id}'): 'policies.ts:show',
    ('PUT', '/api/policy-drafts/{draft_id}'): 'policy_drafts.ts:flush',
    ('PUT', '/api/projects/{project_id}/access'): 'management.ts:mountAccess',
    ('PUT', '/api/projects/{project_id}/annotations/{annotation_id}'): 'editorial.ts:save',
    ('PUT', '/api/projects/{project_id}/bibliography/{reference_id}'): 'editorial.ts:load',
    ('PUT', '/api/projects/{project_id}/glossary'): 'glossary_pane.ts:useForProject',
    ('PUT', '/api/projects/{project_id}/processing-priority'): 'management.ts:mount',
    # A person's sign-off decision on a passage is Mark Ready, which keeps its findings.
    ('PUT', '/api/projects/{project_id}/ready-decisions'): 'passage_ready.ts:once',
    ('PUT', '/api/projects/{project_id}/shared-policies'): 'policies.ts:fill',
    ('PUT', '/api/projects/{project_id}/witnesses/{witness_id}'): 'editorial.ts:put',
    ('PUT', '/api/projects/{project_id}/workspace'): 'workspace_preferences.ts:saveWorkspace',
    # A person decides each point in Review: Keep the wording or Ask the translator.
    ('PUT', '/api/review-runs/{run_id}/segments/{segment_id}/review'): 'passage_conversation.ts:decidePoint',
    ('PUT', '/api/settings/models'): 'model_catalog.ts:update',
    ('PUT', '/api/settings/{scope}/{key}'): 'dictionaries.ts:savePreferences',
    ('PUT', '/api/source-drafts/{draft_id}'): 'source_editor.ts:flush',
    ('PUT', '/api/source-drafts/{draft_id}/position'): 'viewport.ts:flush',
    ('PUT', '/api/source-editions/{source_id}/phonetic-exceptions'): 'phonetic_editing.ts:exceptions',
    # The editor saves through phonetic draft acceptance.
    ('PUT', '/api/source-editions/{source_id}/phonetics/{segment_id}'): 'phonetic_editing.ts:accept',
    (
        'PUT',
        '/api/source-editions/{source_id}/phonetics/{segment_id}/draft',
    ): 'phonetic_editing.ts:flushDraft',
    (
        'PUT',
        '/api/sources/{version_id}/segments/{segment_id}/formatting',
    ): 'workbench_text.ts:changeFormatting',
}

OWNER_EXCEPTIONS = {
    ('POST', '/api/account/editor-timing'): 'Browser timing in the hosted access log only.',
    ('GET', '/api/account/recovery'): "Recovery of the browser's account workspace.",
    ('PUT', '/api/account/recovery'): "Recovery of the browser's account workspace.",
    ('GET', '/api/health'): 'Service health check.',
    ('GET', '/api/schemas'): 'Native request schema catalogue.',
    ('GET', '/api/schemas/{name}'): 'Native request schema.',
    ('PUT', '/api/review-runs/{run_id}/sessions/{session_id}/usage'): 'AI session usage reporting.',
    ('POST', '/auth/agents'): 'Only a human can provision a named agent credential.',
    ('POST', '/auth/tokens'): 'Only a human can create a legacy agent credential.',
    ('GET', '/login'): 'Password sign-in page.',
    ('POST', '/auth/login'): 'Password sign-in.',
    (
        'POST',
        '/auth/logout',
    ): "Closes the browser's password session. Agents revoke their own credential through /auth/tokens.",
    (
        'POST',
        '/api/projects/{project_id}/ready',
    ): 'Only a person can grant project Ready (project_ready.ts:approve).',
    ('GET', '/openapi.json'): 'Native HTTP schema.',
    ('HEAD', '/openapi.json'): 'Native HTTP schema.',
    ('GET', '/{path:path}'): 'Browser application shell.',
    ('MOUNT', ''): 'Hosted routing into the native application.',
    ('MOUNT', '/assets'): 'Browser assets.',
    ('MOUNT', '/fonts'): 'Browser fonts.',
    ('MOUNT', '/icons'): 'Browser icons.',
}

# Commands implemented outside the native write table.
AGENT_OPERATIONS = {
    ('GET', '/auth/agents'): 'agent-credential-list',
    ('GET', '/auth/session'): 'connection-status',
    ('GET', '/api/artifacts/{ref}'): 'api-get --output',
    ('GET', '/api/projects/{project_id}/threads/{note_id}/voice'): 'api-get --output',
    ('GET', '/api/backups/{task_id}/download'): 'api-get --output',
    ('GET', '/api/projects/{project_id}/work-backup'): 'api-get --output',
    ('GET', '/api/completed-packages/{package_id}/files/{path:path}'): 'api-get --output',
    ('GET', '/api/projects/{project_id}/access'): 'project-collaborator-list',
    ('GET', '/api/publications/{publication_id}/outputs/{format_}'): 'api-get --output',
    ('GET', '/api/publications/{publication_id}/preview'): 'api-get --output',
    ('POST', '/api/completed-packages/import'): 'completed-import',
    ('POST', '/api/completed-packages/inspect'): 'completed-inspect',
    ('POST', '/api/completed-packages/validate'): 'completed-validate',
    ('POST', '/api/concordance/query'): 'concordance',
    ('POST', '/api/editions/{edition_id}/carry-forward'): 'carry-forward-run',
    ('POST', '/api/editions/{edition_id}/imported-acceptance'): 'imported-accept',
    ('POST', '/api/editions/{edition_id}/review-again'): 'review-again',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/commit'): 'commit',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/fix'): 'fix-passage',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/memory-suggestions'): 'use-memory-suggestion',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/options'): 'take-option',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/ready'): 'reopen-passage',
    ('POST', '/api/editions/{edition_id}/segments/{segment_id}/review'): 'review-passage',
    ('POST', '/api/jobs/{job_id}/control'): 'control',
    ('POST', '/api/projects/policy-setup'): 'prepare',
    ('POST', '/api/projects/{project_id}/concordance/records'): 'concordance-register-records',
    ('POST', '/api/projects/{project_id}/processing/resume'): 'processing-resume',
    ('POST', '/api/projects/{project_id}/start'): 'start',
    ('POST', '/api/publications/{publication_id}/reader'): 'publish-reader',
    ('POST', '/api/source-editions/{source_id}/phonetics/{segment_id}/generate'): 'phonetics-generate',
    ('PATCH', '/api/projects/{project_id}/pipeline'): 'pipeline',
    ('PUT', '/api/editions/{edition_id}/segments/{segment_id}/draft'): 'save-draft',
    ('PUT', '/api/projects/{project_id}/ready-decisions'): 'signoff-decisions',
}


def test_each_route_has_agent_and_human_coverage(route_apps):
    registered = {
        (method, route.path): route
        for app in route_apps
        for route in app.routes
        for method in getattr(route, 'methods', None) or {'MOUNT'}
    }
    human_records = HUMAN_CALLERS.keys() | OWNER_EXCEPTIONS.keys()
    assert len(human_records) == len(HUMAN_CALLERS) + len(OWNER_EXCEPTIONS)
    assert not (registered.keys() - human_records), sorted(registered.keys() - human_records)
    assert not (human_records - registered.keys()), sorted(human_records - registered.keys())

    named_writes = {(write.method, write.path): name for name, write in agent_cli._WRITES.items()}
    assert len(named_writes) == len(agent_cli._WRITES)
    named_review = {
        (method, path): name
        for name, (method, path, _, _) in agent_review.COMMANDS.items()
        if (method, path) not in OWNER_EXCEPTIONS
    }
    named = AGENT_OPERATIONS | named_writes | named_review
    assert len(named) == len(AGENT_OPERATIONS) + len(named_writes) + len(named_review)
    assert not (named.keys() - registered.keys())
    assert not (named.keys() & OWNER_EXCEPTIONS.keys())
    reads = {
        (method, path): 'api-get'
        for method, path in registered
        if method == 'GET' and path.startswith('/api/') and (method, path) not in OWNER_EXCEPTIONS
    }
    agent_routes = (reads | named).keys() | OWNER_EXCEPTIONS.keys()
    assert not (registered.keys() - agent_routes), sorted(registered.keys() - agent_routes)

    cli_help = agent_cli._parser().format_help()
    for command in set((reads | named).values()):
        assert re.search(rf'^    {re.escape(command.split()[0])}\s', cli_help, re.MULTILINE), command
    frontend = Path(__file__).resolve().parents[1] / 'frontend' / 'src'
    for name in set(HUMAN_CALLERS.values()):
        module, symbol = name.split(':')
        assert re.search(rf'\b{re.escape(symbol)}\b', (frontend / module).read_text()), name

    for write in agent_cli._WRITES.values():
        route = registered[write.method, write.path]
        assert set(write.arguments) == route.param_convertors.keys()
        if route.body_field:
            assert write.model == route.body_field.field_info.annotation.__name__
        operation_id = next((p for p in route.dependant.header_params if p.name == 'x_operation_id'), None)
        expected = None
        if operation_id is not None:
            expected = 'required' if operation_id.field_info.is_required() else 'optional'
        assert write.operation_id == expected
        assert set(write.query) == {
            p.name for p in route.dependant.query_params if not p.field_info.is_required()
        }
        assert set(write.required_query) == {
            p.name for p in route.dependant.query_params if p.field_info.is_required()
        }
