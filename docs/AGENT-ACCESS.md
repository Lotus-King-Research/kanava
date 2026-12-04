# Persistent agent access

Hosted Kanava separates a person's browser session from an agent's authorization. Signing in to Chrome supplies a cookie to that browser profile. It does not authenticate another browser, a remote process, or the agent CLI.

The worker's Antigravity reviewer has its own Google sign-in. For local processing, sign in interactively with `agy` and set `KANAVA_AI_REVIEW_TRANSPORT=antigravity` in the Kanava service environment. Confirm access with `agy -p /model --model gemini-4-hydrogen-xhigh`.

For hosted processing, install the verified Antigravity binary as `antigravity/agy` under the persistent server root and use `antigravity/home` as the CLI home for the Kanava service user. Keep that directory private and use the CLI's Google OAuth flow there. Once the signed-in CLI confirms the model, create `antigravity/enabled` under the server root. AI review settings then show the managed transport. The worker resumes reviews blocked by the previous API's authentication, billing, or quota and retries their retained requests through Antigravity. New sign-in or quota errors appear in job status.

Large Antigravity review requests use ordered, read-only input files in an isolated temporary directory. The reviewer receives the exact paths and descriptions; only those reads and completion are allowed. Kanava verifies every input byte against the native reader's delivered messages before accepting a verdict. A reported inline input cutoff is recorded as `REVIEW_INPUT_TRUNCATED` and retried through files within the existing retry limit; a missing structured verdict is recorded as `REVIEW_OUTPUT_MISSING`.

File-based completions carry the full review JSON in one string field to preserve nested findings through the CLI. Kanava parses it against the original review schema before acceptance. Repeating the same native argument rejection ends the attempt with recorded diagnostics and the existing bounded retry policy. Confirmed input loss keeps file delivery selected for the same request after a worker restart or quota wait.

Batch reviews retain every valid, uniquely bound passage result. Missing, duplicated or malformed members produce a warning and are retried individually against their original requests; valid siblings are not sent again. A malformed batch envelope falls back to individual reviews. If a passage still returns format errors after the bounded attempts, the job waits and resumes automatically, with increasing delays from one to thirty minutes. Other work continues, pauses remain effective, and restart recovery retains the unfinished requests. Warnings and retry times are available through the existing `/api/jobs/JOB_ID/failures-page` feed and retained in job events and payloads. Explicit Retry or Resume clears the scheduled delay. An absent review never counts as completed coverage.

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

Use the existing native workflow commands and their exact revision and operation-ID guards for changes. `api-get` only reads relative `/api/` paths through the same authenticated transport. Account authorization never supplies permission to grant human Ready or counts as an independent semantic review.

## Reference dictionary permissions

**Organization glossary** means the governing terminology supplied in the effective policy. **Reference dictionaries** are the separately installed author dictionaries. Human lookup preferences remain independent of agent permissions.

In Dictionaries, set the Organization Reference dictionary allowlist. New project setup selects a subset for the project; Settings › Project › Processing can change that selection later. Both lists default to empty. Agent access is their intersection, so an organization revocation takes effect without rewriting project selections. These selections are user-controlled; agent credentials cannot change them.

The same operations are available through the native API: `PUT /api/settings/global/reference_dictionaries` and `PUT /api/settings/PROJECT_ID/reference_dictionaries`, with `{"expected_version": 0, "data": {"sources": ["lotus_king"]}}`. Project creation accepts `reference_dictionaries: ["lotus_king"]`. Version conflicts use the existing settings guard. `GET /api/dictionaries/access?project_id=PROJECT_ID` reports configured and effective selections.

Agent lookups require the exact project scope:

```sh
kanava agent api-get '/api/dictionaries/lookup?project_id=PROJECT_ID&q=chos&mode=exact&limit=20'
```

Research uses only permitted sources, regardless of human lookup preferences. Source filters cannot widen permissions; the glossary search endpoint applies the same restriction for agents. Dictionaries remain indexed locally; neither selection nor policy sends complete dictionary files. Queued research containing newly disallowed entries must be started again. Each model execution receives current permissions, including retries; retained execution prompts preserve what was delivered. Permission changes also invalidate affected policy/review evidence through the existing workflow.

When no Reference dictionaries are allowed, the policy states: “Use the Organization glossary and your own language knowledge. Do not consult any other dictionary or glossary.” This governs external consultation; it does not remove the model's learned language knowledge.

### Project pipeline

For a new fully automatic project, pass `--fully-automatic` to `kanava agent translate` or `prepare`.
It turns on Auto-translate, Auto-review, Auto-fix, and Final edit. Use `--auto-fix ROUNDS` to change
the correction limit. `prepare` keeps processing paused. The native `POST /api/projects` request
accepts `"fully_automatic": true`.

Translator, reviewer, and editor agents can use `kanava agent concordance --input query.json --compact` for the same source evidence. Include the project and the acting role. Complementary tests let an agent check a different cue in the same request. [Tibetan concordance](CONCORDANCE.md)

Read the project's switches with `kanava agent pipeline PROJECT_ID`. Set one with
`kanava agent pipeline PROJECT_ID --set final_edit on --operation-id UNIQUE_ID`.
The same operations are available at `GET/PATCH /api/projects/{project_id}/pipeline`.
The keys are `auto_translate`, `auto_review`, `auto_fix`, and `final_edit`.

Auto-translate governs automatic translation starts. The manual Translate untranslated passages
command can start a specific run. Auto-review schedules AI review of accepted text, including
outstanding reviews when switched on. Auto-fix uses the project's saved round limit and reviews
each correction before considering another round.
Switching Auto-review or Auto-fix on returns as soon as the switch is saved. Finding the passages
it takes up runs afterwards as a `backfill` job, a few passages per transaction, so saves never wait
behind it. The job is listed with the project's jobs and holds the translation-workflow report and
Final edit until it finishes. It continues after a restart. Switching off stops it; switching on
again checks every passage again without queuing the same work twice.
Saving a glossary, guidelines, a shared-collection choice or Reference dictionary permissions works
the same way: the change commits with a `backfill` job, and the AI reviews it calls for are queued
afterwards. Until that check finishes, the project's queued policy reviews wait, so a newer change can
still replace them. A newer change while a check is pending takes over the passages it had not reached.
Switching Auto-review off stops the check.
The project Processing mode and Batch size also govern automatic corrections and their
follow-up reviews. Batch groups up to the saved number of eligible passages from one
edition in a model request. Each passage keeps its revision, findings and round count.
Queued work uses the setting when it starts. A manual passage fix runs on that passage.

`GET /api/jobs/{job_id}/failures-page` includes provider failures observed while Codex
is still retrying. Entries with `phase: "inference"` report the provider wait without
declaring the whole attempt finished. Model-capacity rejections use `MODEL_AT_CAPACITY`;
they are separate from the account's usage allowance.
The configured timeout bounds generation and model-capacity waiting separately, so a
capacity rejection does not consume the generation window. Both waits remain bounded.

After an investigation settles a translator question without changing its English,
use `POST /api/editions/{edition_id}/segments/{segment_id}/translation-issues/resolve`
with the `TranslationIssueResolution` schema. Supply the exact revision, draft sequence,
current passing AI review, selected issue indexes, completed translator-AI evidence notes,
and the supported reading. The operation retains the original questions and evidence in
a completed source note, accepts a new revision with the remaining questions, and queues
a fresh review. It preserves the English, source, alignment, formatting and human Ready state.

Auto-fix uses the existing project `auto_fix.rounds` cap (1–5, default 3), available at creation and in project settings. Both correction requests and uncertain reviews use the same correction/review loop. A passing review or unchanged result can finish early. Reaching the cap retains the current translation and its findings and continues the workflow; it does not turn those findings into a pass or human Ready. Restart and repeated review events preserve the spent cap.

Final edit is off by default. Enabling it arms one whole-edition edit for each English Reader edition on the selected source. It waits for complete, aligned, accepted English and for translation, review and correction work on that source version to finish, including scheduled automatic retries. Paused work and stopped runs awaiting manual intervention leave Final Edit eligible when the English is complete.

The editor works from the current saved English for every passage, including titles and marked text. Review findings, policy conflicts and open comments travel as evidence. A query becomes a Note, and the editor can improve the rest of the same passage while carrying the queried wording forward. Suggestions apply to their exact saved text through the native proposal operations. Formatting on surviving marked wording carries through. Processing history retains the exact input, model request and result. Switching off and back on arms a new final-edit pass.

If earlier processing resumes during a final edit, the worker waits for it to settle and rechecks the edition before publishing suggestions. Comment changes still invalidate an in-flight edit or its unaccepted suggestions; the worker resumes with current evidence. Technical retry recovery remains separate from the project correction cap.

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

The `--persistent` choice is explicit: this application credential has no automatic calendar expiry. It remains valid until revoked or invalidated by account controls. It is separate from the existing 30-day agent tokens and seven-day browser sessions. The server stores a hash of the secret and public lifecycle metadata, not a recoverable token value.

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
python -m kanava.server_cli --root /var/lib/kanava list-agents USER
python -m kanava.server_cli --root /var/lib/kanava revoke-agent USER CREDENTIAL_ID
```

The server checks account enablement and revocation on authenticated requests. Password reset invalidates the account's persistent grants and existing credentials. Revocation is deliberate and must not be undone by automatically issuing a new credential with operator privileges.

To disconnect this client and revoke its grant:

```sh
kanava agent connection-remove padma --revoke
```

Removal without `--revoke` removes local connection configuration only. It does not make other retained copies of the bearer invalid. With `--revoke`, a failed server request leaves the local connection available so revocation can be retried or completed through the operator interface.

For planned replacement, provision a new named grant, import and verify it as a new profile, choose the new default, and then revoke the old public credential ID. This preserves a working connection until replacement succeeds and lets parallel agent processes finish or fail clearly. There is no shared, rotating refresh-token state to race between processes.

An authentication rejection means the selected credential is no longer accepted; it may be revoked, expired if using a legacy token, or blocked by account controls. Status must not invent a more specific cause. General network failures and authentication failures never justify replaying arbitrary writes.

## Scope and operational limits

The server binds a named grant to its account and native library directory name. Switching the account's selected library in the browser does not retarget that agent connection. A named agent grant cannot change the account's selected library or mint further grants. To access a deliberately restored or different library, establish an explicit connection for that library. This binding does not detect an operator deliberately replacing the contents of that same directory; normal empty-server recovery excludes credentials and requires new provisioning.

Audit events retain `actor=agent`, the account ID, and the public credential ID. A device label identifies an authorized integration; it does not cryptographically bind a bearer to one physical machine or prove which model performed a review. Separate reviewer sessions and retained execution evidence remain required by the [native review protocol](EXTERNAL-REVIEW.md).

A persistent bearer avoids calendar expiry but increases the consequence of secret theft until revocation. Owner-only files are readable by processes running as that same OS user. Use a separate grant for each separately administered machine or service, and revoke grants for retired or compromised clients. This is Kanava's explicit machine-credential policy, not an OAuth implementation or a claim that unlimited OAuth access tokens are recommended.

Future agents using the installed CLI under the same OS account can reconnect without browser login or per-process token exports. The machine, remote execution connection, service, and valid credential must still be available. A cloud agent without access to that machine needs its own authorized connection; a Mac-local file cannot authenticate an unrelated cloud browser. A hosted OAuth/MCP adapter is a separate integration if that access pattern is required.

Native translation backups continue to exclude passwords, sessions, credential secrets, and credential hashes. An empty-server restore therefore requires deliberate credential provisioning again. Keep the persistent profile separate from translation libraries and project Git checkouts.

## Verification requirements

Test connection discovery from a fresh process outside the checkout with token and profile environment variables absent. Verify an authenticated read of the owner account and project inventory, then verify the wrong origin is rejected before a request. Backend tests cover restart, fixed-library routing, immediate revocation/password reset/account disable, agent attribution and human Ready denial. CLI tests isolate the configuration directory and environment so regression runs cannot load a real production profile.

Production verification should record safe status metadata, the installed and deployed revision, authenticated read results, and a before/after native-data comparison. It must not create a review run or modify translation text merely to prove authentication.
