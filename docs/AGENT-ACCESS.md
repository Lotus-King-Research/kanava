# Agent access and API

Agents use the same backend operations as the app, through Kanava's HTTP API or the `kanava agent` CLI that wraps it. This document covers connecting to a hosted account, the API's conventions, the commands, and agents' dictionary permissions. What the workflow does is in [TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md); the review protocol for existing drafts is in [EXTERNAL-REVIEW.md](EXTERNAL-REVIEW.md); capabilities the agent interface does not expose yet are in the [API-first catalogue](API-FIRST-CATALOGUE.md).

Hosted Kanava separates a person's browser session from an agent's authorization. Signing in to Chrome supplies a cookie to that browser profile. It does not authenticate another browser, a remote process, or the agent CLI.

The supported unattended connection is a **named, revocable agent grant** and a saved CLI profile. The profile belongs to an account and one native library, and works across that library's existing and future projects. No project ID, book title, review script, or browser cookie is part of connection setup.

## Use an established connection

Run the installed CLI, including from a fresh shell outside a checkout:

```sh
kanava agent connection-list
kanava agent connection-status
kanava agent api-get /api/projects
```

The standard user-level executable installed by `uv tool install` is `~/.local/bin/kanava`. Use that absolute path when a remote execution tool does not include the user's executable directory in `PATH`. The installation is independent of an activated development virtual environment or a temporary task worktree.

`connection-status` authenticates to the configured server and verifies the expected account, library, and public credential ID. It reports safe metadata, including the credential-file path and lifetime, without returning the secret. A listed profile or existing file alone is not proof that authentication still works.

Normal workflow commands use the saved default automatically:

```sh
kanava agent status PROJECT_ID
kanava agent passage EDITION_ID SEGMENT_ID
kanava agent --profile padma review-runs PROJECT_ID
```

Use the existing native workflow commands and their exact revision and operation-ID guards for changes. `api-get` only reads relative `/api/` paths through the same authenticated transport. Only a person grants Ready. An agent may reopen a passage and its History record identifies the agent and any named hosted grant. Independent semantic review requires its own evidence.

## Establish a connection once

Install the reviewed application revision as a user-level tool. For example, from its checkout:

```sh
uv tool install --python 3.12 .
```

An authorized server operator creates the grant through the deployed native operator interface:

```sh
python -m kanava.server_cli --root /var/lib/kanava issue-agent USER \
  --label "Owner workstation agents" --library library --persistent \
  --output /protected/path/agent.token
```

The `--persistent` choice is explicit: this application credential has no automatic calendar expiry. It remains valid until revoked or invalidated by account controls. It is separate from the existing 30-day agent tokens and browser sessions, which end after 30 days unused. The server stores a hash of the secret and public lifecycle metadata, not a recoverable token value.

Provisioning creates a new file exclusively with mode `0600`; it does not overwrite an existing file or print the token. A failed output write revokes the newly issued credential. Transfer the file through an already authorized secure channel to its intended machine without displaying its contents. Do not put the token in chat, command arguments, a repository, or logs.

On that machine, import the explicit file into the managed connection:

```sh
kanava agent connection-add padma --base-url https://translate.padma.io \
  --token-file /protected/path/agent.token --default
kanava agent connection-status padma
```

Import first authenticates the grant against the selected HTTPS origin. It retains the verified account ID, fixed library, public credential ID, and lifetime. Only then does it install private credential storage and atomically publish the profile. Remove the temporary transfer copy after the installed profile has been verified.

The standard configuration is `~/.config/kanava/agent-connections.json`, with managed token files under `~/.config/kanava/credentials/`. The configuration contains metadata and relative secret-file references, not token values. Managed directories use mode `0700`; configuration and token files use `0600`. Unexpected ownership, unsafe file permissions, symlinks, and malformed token contents are rejected.

## Selection and destination rules

The CLI reads only the standard user configuration, or an explicit `KANAVA_CONFIG_DIR` / absolute `XDG_CONFIG_HOME` location. It never searches the current project for a credential.

| Choice | Resolution |
| --- | --- |
| Profile | Explicit `--profile`, then `KANAVA_PROFILE`, then the saved default |
| Server | Explicit `--base-url`, then `KANAVA_BASE_URL`, then the selected profile, then the local default |
| Profile credential | The selected profile's managed secret only |
| Legacy credential without a profile | `KANAVA_TOKEN_FILE`, otherwise `KANAVA_TOKEN` |

A selected profile pins the canonical scheme, hostname, and port. A different destination is rejected before opening or sending the credential. Remote authenticated requests require HTTPS, verify certificates, and do not follow redirects. URL credentials, non-root base paths, query strings, and fragments are rejected. Identity mismatch is an error, never permission to continue against a different account or library.

Ambient `KANAVA_TOKEN` or `KANAVA_TOKEN_FILE` values conflict with a selected profile and are rejected before either secret is read or sent. This prevents a stale environment credential being tested against an unrelated profile's server. Missing, malformed, rejected, or incompatible credentials do not trigger anonymous or alternate-account fallback.

For intentional local development, explicitly opt out of profiles:

```sh
kanava agent --no-profile --base-url http://127.0.0.1:8743 api-get /api/health
```

Clear credential and profile environment variables first if they were set. Legacy integrations can still explicitly use `KANAVA_TOKEN_FILE` with `--no-profile --base-url` at the credential's intended server. Such tokens retain their existing lifetime and lack the saved grant identity pin; use a named connection for persistent unattended work.

## Inspection, revocation, and replacement

These operations return public metadata only:

```sh
kanava agent connection-list
kanava agent connection-use padma
kanava agent connection-status padma
kanava agent agent-credential-list
kanava agent agent-credential-revoke CREDENTIAL_ID
python -m kanava.server_cli --root /var/lib/kanava list-agents USER
python -m kanava.server_cli --root /var/lib/kanava revoke-agent USER CREDENTIAL_ID
```

`agent-credential-list` uses `GET /auth/agents` to list public metadata for the authenticated account, including unexpired legacy tokens. `agent-credential-revoke` uses `DELETE /auth/agents/CREDENTIAL_ID` to revoke a credential in that account. The inventory includes the revocation time for revoked named grants. Revoking a legacy token removes it from the inventory. A person signed in to the hosted app sees the same inventory in Settings → Agent access, with when each was added and last used, and revokes it there.

The server checks account enablement and revocation on authenticated requests. Password reset invalidates the account's persistent grants and existing credentials. Revocation is deliberate and must not be undone by automatically issuing a new credential with operator privileges.

To disconnect this client and revoke its grant:

```sh
kanava agent connection-remove padma --revoke
```

Removal without `--revoke` removes local connection configuration only. It does not make other retained copies of the bearer invalid. With `--revoke`, a failed server request leaves the local connection available so revocation can be retried or completed through the operator interface.

`agent-token-revoke` uses `DELETE /auth/tokens` to revoke the bearer in use. For a legacy token, use `KANAVA_TOKEN_FILE` with `--no-profile --base-url` at its original HTTPS origin.

For planned replacement, provision a new named grant, import and verify it as a new profile, choose the new default, and then revoke the old public credential ID. This preserves a working connection until replacement succeeds and lets parallel agent processes finish or fail clearly. There is no shared, rotating refresh-token state to race between processes.

An authentication rejection means the selected credential is no longer accepted; it may be revoked, expired if using a legacy token, or blocked by account controls. Status must not invent a more specific cause. General network failures and authentication failures never justify replaying arbitrary writes.

## Scope and operational limits

The server binds a named grant to its account and native library directory name. Switching the account's selected library in the browser does not retarget that agent connection. A named agent grant cannot change the account's selected library. To access a deliberately restored or different library, establish an explicit connection for that library. This binding does not detect an operator deliberately replacing the contents of that same directory; normal empty-server recovery excludes credentials and requires new provisioning. A project another account shared with this one is reachable with the same IDs. [Shared projects](OPERATIONS.md#shared-projects)

Hosted project owners and their agents can list, add, and remove collaborators on an owned project. Only a person can create agent credentials, sign in with a password, or recover the browser workspace. The hosted account database records collaborator and credential management with the authenticated actor, account ID, and the caller's public credential ID for agent requests.

Audit events retain `actor=agent`, the account ID, and the public credential ID. A device label identifies an authorized integration; it does not cryptographically bind a bearer to one physical machine or prove which model performed a review. Separate reviewer sessions and retained execution evidence remain required by the [native review protocol](EXTERNAL-REVIEW.md).

A persistent bearer avoids calendar expiry but increases the consequence of secret theft until revocation. Owner-only files are readable by processes running as that same OS user. Use a separate grant for each separately administered machine or service, and revoke grants for retired or compromised clients. This is Kanava's explicit machine-credential policy, not an OAuth implementation or a claim that unlimited OAuth access tokens are recommended.

Future agents using the installed CLI under the same OS account can reconnect without browser login or per-process token exports. The machine, remote execution connection, service, and valid credential must still be available. A cloud agent without access to that machine needs its own authorized connection; a Mac-local file cannot authenticate an unrelated cloud browser. A hosted OAuth/MCP adapter is a separate integration if that access pattern is required.

Native translation backups continue to exclude passwords, sessions, credential secrets, and credential hashes. An empty-server restore therefore requires deliberate credential provisioning again. Keep the persistent profile separate from translation libraries and project Git checkouts.

## API conventions

- **One API.** The app, the CLI and any future adapter call the same routes. `/openapi.json` describes them; `kanava agent schema` lists the native request models and `kanava agent schema NAME` returns one as a complete JSON Schema. The generated schemas are also under `schemas/` in the repository.
- **Writes** need an `X-Kanava-Client` header. The CLI sends `agent-cli`, which the audit records as `agent`; locally, other clients are recorded as the local user, and hosted requests take their actor from the credential.
- **Operation IDs.** Write commands pass operation IDs to the endpoints that take them. Retrying the same ID with the same input returns the original receipt (`GET /api/operations/OPERATION_ID`). The same ID with different input is rejected.
- **Guards.** Edits carry the exact state they were based on, such as `expected_sequence` and `expected_parent_revision` for a draft or `expected_version` for settings. A stale guard fails; the CLI never refreshes a guard for you.
- **Output.** CLI commands print JSON and exit nonzero on errors, an expired `wait`, and `blocked` or `revision_required` workflow states.

## Commands

| Group | Commands |
| --- | --- |
| Connection | `connection-add`, `connection-list`, `connection-use`, `connection-status`, `connection-remove` |
| Read | `api-get PATH [--output FILE]`, `schema [NAME]`, `status PROJECT`, `wait PROJECT --timeout S`, `passage EDITION PASSAGE`, `usage [PROJECT]` |
| Start and steer work | `translate`, `prepare`, `start`, `pipeline PROJECT [--set STAGE on/off]` (stages `auto_translate`, `auto_review`, `auto_fix`, `final_edit`, `prepare_signoff`), `control JOB pause/resume/retry/cancel`, `phonetics-generate SOURCE_EDITION SEGMENT` |
| Resume stopped project processing | `processing-resume PROJECT` |
| Projects and editions | `project-create`, `project-update`, `project-manage`, `project-process`, `project-priority`, `edition-create`, `edition-update`, `edition-duplicate`, `language-add`, `workspace-save` |
| Hosted project access | `project-collaborator-list PROJECT`, `project-collaborator-add PROJECT --input FILE` (`{"username":"COLLABORATOR"}`), `project-collaborator-remove PROJECT MEMBER` |
| Hosted account | `library-select --input FILE` (`{"name":"RESTORED_LIBRARY"}`), `agent-credential-list`, `agent-credential-revoke CREDENTIAL`, `agent-token-revoke` |
| Source editions | `source-edition-derive`, `source-edition-rename`, `source-draft-open`, `source-draft-save`, `source-draft-window`, `source-draft-position-save`, `source-draft-finish`, `source-draft-abandon` |
| Read and Translate | `reading-window`, `reading-position-save`, `editing-window`, `editing-position-save` |
| Change work | `fix-passage`, `accept-proposals`, `take-option`, `save-draft`, `commit`, `carry-forward`, `carry-forward-run`, `use-memory-suggestion` |
| Passages and words | `passage-tokenize`, `word-boundaries-correct`, `word-boundaries-adopt`, `passage-restore`, `passage-style-save`, `suggestions-decide`, `memory-reuse` |
| Reopen a passage | `reopen-passage EDITION PASSAGE --revision N --operation-id ID` |
| Review again under current instructions | `review-again EDITION --operation-id ID` |
| Ask for a review of one passage | `review-passage EDITION PASSAGE --operation-id ID` |
| Post a note or reply | `note-post PROJECT --input FILE` (`ThreadPost`, with `parent_id` for a reply) |
| Leave or listen to a voice note | `voice-upload PROJECT --file RECORDING` (MP4/AAC, WebM or Ogg, at most 16 MB) returns `voice_ref`; `note-post` then sends `voice: {ref, duration_ms, peaks}`. `api-get /api/projects/PROJECT/threads/NOTE/voice --output FILE` saves the recording |
| Edit, assign or close a note | `note-update PROJECT NOTE --input FILE` (`ThreadUpdate`) |
| Retry Translator work on a note | `note-retry PROJECT NOTE --input FILE` (`ThreadRetry`) |
| Editorial notes | `note-save`, `note-reattach`, `note-variant-draft`, `bibliography-save`, `witness-save` |
| Answer a passage point | `point-answer EDITION PASSAGE POINT --input FILE` (`PointDecision`) |
| Resolve translator questions | `translation-issues-resolve EDITION PASSAGE --input FILE` (`TranslationIssueResolution`) |
| Research | `research-start`, `research-pin` |
| Glossary and Guidelines | `collection-save`, `collection-restore`, `shared-collections-select`, `glossary-select`, `glossary-collection-create`, `glossary-table-save` |
| Import a collection | `collection-import-inspect`, `collection-import-preview`, `collection-import-accept` |
| Collection drafts | `collection-draft-save`, `collection-draft-apply`, `collection-draft-discard`, `collection-draft-copy`, `collection-draft-compare`, `collection-draft-merge`, `collection-checkpoint-recover` |
| Guidelines presets | `guideline-preset-save`, `guideline-preset-use`, `guideline-preset-import` |
| Phonetics | `phonetics-edit`, `phonetics-draft-save`, `phonetics-draft-accept`, `phonetics-draft-recover`, `phonetics-candidate-accept`, `phonetics-exceptions-save` |
| Golden Edition | `golden-edition-create`, `golden-edition-sources-save`, `golden-edition-control`, `golden-reading-save`, `golden-reading-add`, `golden-reading-change`, `golden-reading-remove`, `golden-reading-clear` |
| Completed and imported work | `completed-inspect`, `completed-validate`, `completed-import`, `completed-export`, `imported-status`, `imported-accept` ([COMPLETED-WORK.md](COMPLETED-WORK.md)) |
| Publication | `export PROJECT --input publication.json --format html/text/markdown/docx/pdf --operation-id ID --output FILE`, `publication-preview`, `publication-capture`, `publication-render`, `publication-task-create`, `publication-task-control`, `publication-delete`, `publish-reader` |
| Check publication problems | `publication-problems PROJECT --input FILE` (`PublicationRequest`) |
| Backups | `backup-preferences-save`, `backup-create`, `backup-retry`, `backup-import --file ARCHIVE`, `backup-restore` |
| Review of existing drafts | `review-start`, `review-runs`, `review-status`, `review-session`, `review-context`, `review-page`, `review-collect`, `review-reading`, `review-submit`, `review-correct`, `review-verify`, `review-record`, `review-terminology`, `review-usage` ([EXTERNAL-REVIEW.md](EXTERNAL-REVIEW.md)) |
| Project sign-off preparation | `signoff-decisions PROJECT --input FILE` |
| Concordance | `concordance --input query.json [--compact]`, `concordance-register-records`, `concordance-source-connect` ([CONCORDANCE.md](CONCORDANCE.md)) |
| Dictionaries | `dictionary-install`, `dictionary-refresh`, `dictionary-catalog-select`, `dictionary-version-select`, `dictionary-task-control`, `dictionary-import LABEL --file FILE --catalog-id ID --operation-id ID` |
| Appearance | `appearance-save`, `appearance-preset-create`, `appearance-preset-update`, `appearance-preset-apply`, `appearance-preset-import` |
| Library settings | `settings-save` |
| Save model assignments | `models-save --input FILE` (`SaveModels`) |
| Refresh the model catalogue | `models-refresh --input FILE` (`RefreshModels`) |
| Connect a model provider | `provider-connect claude/codex/gemini`, `provider-code PROVIDER --input FILE` (`ProviderCode`), `provider-connect-cancel PROVIDER`, `provider-disconnect PROVIDER` |

Use the version returned by `api-get /api/settings/models` as `expected_version` when saving assignments or refreshing the model catalogue. The model choice and the provider sign-ins belong to the account, not to one library.

`api-get /api/settings/providers/PROVIDER` says whether a provider is connected and whose sign-in is in use. After `provider-connect`, read `api-get /api/settings/providers/PROVIDER/sign-in` until its `state` is `waiting`: give the person its `url`, and its `code` when `method` is `enter`. When `method` is `paste`, put the code the page gives in a private file as `{"code": "…"}` for `provider-code`. The person signs in; an agent never enters their password.

New projects inherit the active shared glossary and guidelines collections in their own library before processing is queued. To choose a different set for future projects, use `settings-save global shared_policies` with the current version from `GET /api/settings/global/shared_policies` as `expected_version` and the collection IDs as `data`. An empty array restores automatic inheritance. Existing projects and explicit policy-file setup keep their own selections.

Read `processing_priority.version` from `GET /api/projects/PROJECT`. Send it as `expected_version` with `enabled: true` to `project-priority PROJECT --input FILE --operation-id ID` to give the project priority in its library. The project owner or the owner's agent can make that choice.

`kanava agent COMMAND --help` gives each command's arguments. Commands with `--input FILE` take the native request JSON, including any revision guards and operation ID fields in the schema. Supply `--operation-id ID` when the command takes the operation ID as an HTTP header. Use the same ID and input when retrying.

A saved connection uses its fixed library. `library-select` uses the native library switch for legacy credentials. Use the member ID returned by `project-collaborator-list` for `project-collaborator-remove`.

- `translate --url URL --policy FILE --operation-id ID` imports a Lotsawa House page and starts processing. `prepare` takes `--url URL` or `--text FILE` and leaves processing paused until `control JOB resume`. `start PROJECT --policy FILE --operation-id ID` runs an existing project's selected source and active editions.
- Replaying `translate` reports the existing job's current state. Use `control JOB resume` to resume a paused job. If another client changes the source's processing during `start` setup, the server returns a conflict. The installed policy revision's history links to the retained file.
- `--fully-automatic` switches every pipeline stage on. `--auto-fix [ROUNDS]` sets the correction limit (1–5, default 3).
- `--parallel 1–16` (default 4) sets concurrency, and `--processing group|whole` sends one translation group or the whole text per model turn ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#the-pipeline)).
- `--approach word|balanced|expressive` (`translate`, `prepare`; default balanced) sets how closely every automatic step keeps the English to the Tibetan's words, and a retry keeps the recorded approach. `project-manage` changes it later, and `status` reports it ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#translation-approach)).

Dictionary and corpus reads go through `api-get` with URL-encoded queries, for example `kanava agent api-get '/api/dictionaries/lookup?project_id=PROJECT_ID&q=chos&mode=exact&limit=20'`.

Use `kanava agent api-get PATH --output FILE` to download a response such as a saved publication or a backup with the selected connection. For `/api/artifacts/SHA256` the bytes must match the SHA-256 in the path before the CLI publishes the file.

## Publish a saved edition to Padma Reader

In Publish, open a saved Final Tibetan–English publication and choose **Publish to Padma Reader**. This creates a pull request in `Lotus-King-Research/Reader` containing both paired-text/2 Markdown files and their catalogue entry. The files are public on GitHub as soon as the branch is created. Reader lists the work after the pull request merges and deploys. [Reader publication workflow](https://github.com/Lotus-King-Research/Reader#publish-a-text)

The form uses a GitHub credential with Contents and Pull requests write access to Reader for that request only. The CLI uses the existing `gh` login for the same operation.

```sh
kanava agent publish-reader PUBLICATION_ID --operation-id READER_OPERATION_ID
```

Reuse the operation ID if the request times out. The same saved publication uses the same branch and pull request. `--restricted` enables Reader's authorization acknowledgement for the public files.

## Change work with guarded operations

To act on a review finding:

1. `passage EDITION SEGMENT` shows the accepted revision, the draft, the current review and its proposals.
2. `accept-proposals PROPOSAL_ID … --operation-id ID` applies only the chosen suggestions to the draft. `take-option EDITION SEGMENT OPTION_ID --operation-id ID --expected-sequence N --expected-parent-revision N` makes one of the passage's offered wordings (`passage` lists them under `options`) the draft, and `accepted` in place of the option ID takes the accepted wording back ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#options)). When no proposal or option fits, `save-draft EDITION SEGMENT --input draft.json` writes a native `DraftSave` (`client_id`, `operation_id`, exact `expected_sequence` and `expected_parent_revision`, `text`, and the intended marks, source snapshot and provenance). Stale writes fail instead of refreshing the base.
3. `commit EDITION SEGMENT --operation-id ID --expected-sequence N --expected-parent-revision N --reason TEXT` accepts the draft and queues a fresh AI review.

Each step takes its own operation ID for a safe retry. None of them chooses suggestions or grants Ready. `fix-passage` asks the AI translator for one correction instead.

## Prepare a project for one human sign-off

Enable preparation with `kanava agent pipeline PROJECT --set prepare_signoff on --operation-id ID`. Read `/api/projects/PROJECT/ready` with `api-get` to see the remaining work and the exact `input_ref` for each finding. Agent decisions use `kanava agent signoff-decisions PROJECT --input decisions.json` (schema `ProjectSignoffDecisions`). A `keep` decision requires a reason grounded in the current text and review evidence. Use `needs_work` for a finding with an unresolved question or correction. Edits and changed reviews invalidate the affected decisions. The human signs off the eligible project from the Library.

## Reference dictionary permissions

**Organization glossary** means the governing terminology supplied in the effective policy. **Reference dictionaries** are the separately installed author dictionaries. Human lookup preferences remain independent of agent permissions.

In Settings › Library › Dictionaries, set the Organization Reference dictionary allowlist. New project setup selects a subset for the project; Settings › Project › Processing can change that selection later. Both lists default to empty. Agent access is their intersection, so an organization revocation takes effect without rewriting project selections. These selections are user-controlled; agent credentials cannot change them.

The same operations are available through the native API: `PUT /api/settings/global/reference_dictionaries` and `PUT /api/settings/PROJECT_ID/reference_dictionaries`, with `{"expected_version": 0, "data": {"sources": ["lotus_king"]}}`. Project creation accepts `reference_dictionaries: ["lotus_king"]`. Version conflicts use the existing settings guard. `GET /api/dictionaries/access?project_id=PROJECT_ID` reports configured and effective selections.

Agent lookups require the exact project scope:

```sh
kanava agent api-get '/api/dictionaries/lookup?project_id=PROJECT_ID&q=chos&mode=exact&limit=20'
```

Research uses only permitted sources, regardless of human lookup preferences. Source filters cannot widen permissions; the glossary search endpoint applies the same restriction for agents. Dictionaries remain indexed locally; neither selection nor policy sends complete dictionary files. Queued research containing newly disallowed entries must be started again. Each model execution receives current permissions, including retries; retained execution prompts preserve what was delivered. Permission changes also invalidate affected policy/review evidence through the existing workflow.

When no Reference dictionaries are allowed, the policy states: “Use the Organization glossary and your own language knowledge. Do not consult any other dictionary or glossary.” This governs external consultation; it does not remove the model's learned language knowledge.

## Verification requirements

Test connection discovery from a fresh process outside the checkout with token and profile environment variables absent. Verify an authenticated read of the owner account and project inventory, then verify the wrong origin is rejected before a request. Backend tests cover restart, fixed-library routing, immediate revocation/password reset/account disable, agent attribution and human Ready denial. CLI tests isolate the configuration directory and environment so regression runs cannot load a real production profile.

Production verification should record safe status metadata, the installed and deployed revision, authenticated read results, and a before/after native-data comparison. It must not create a review run or modify translation text merely to prove authentication.
