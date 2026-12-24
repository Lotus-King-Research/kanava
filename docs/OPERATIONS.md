# Operations

Running Kanava on one computer or as the hosted service, keeping its work backed up, and recovering it. Agent credentials are in [AGENT-ACCESS.md](AGENT-ACCESS.md).

## On one computer

`uv run kanava` serves one library at `http://127.0.0.1:8743`, on loopback only. The default library is `~/.local/share/kanava` (or `KANAVA_LIBRARY`); `--library PATH` and `--port N` choose others, which is also how a restored library is opened. For interface work, run `npm run dev` beside it: Vite serves on port 4173 and proxies to 8743. The window can be installed as an app from the browser ([PRODUCT.md](PRODUCT.md#the-window)).

The library is one SQLite database with its content-addressed artifacts. Original sources are never edited in place; drafts, revisions, reviews and history are kept immutably.

## Hosted mode

Hosted mode adds invite-only accounts around the same library application. Each account owns native library folders; humans use a secure cookie and agents use revocable bearer credentials. A person's sign-in is renewed by every use (at most hourly) and ends only after 30 days unused, by signing out, or by a password reset; a link followed from another site, which arrives without the SameSite=Strict cookie, loads once more from Kanava's own page to send it. The legacy tokens expire after 30 days. For recurring unattended work, named persistent grants and automatically discovered CLI profiles provide an explicit account and library connection across projects; see [AGENT-ACCESS.md](AGENT-ACCESS.md). Authentication covers every work endpoint, download and publication. Local mode keeps its API and storage keys. Only a person grants Ready. An agent may reopen a passage and its History record retains the agent attribution and credential ID when available; the history answers name it by its grant's label (`agent_label` on `ready_events`) while the grant's account can open the project. A shared project names another person's notes, revisions, decisions and Ready by username (`*_username` in the passage, versions, history and note answers): only the username, only of someone who can still open the project (null once they cannot), never an account id; your own and an agent's work carry none.

`python -m kanava serve --root /var/lib/kanava --origin https://translate.padma.io` starts hosted mode. The operator CLI is `python -m kanava.server_cli` (`--root`, default `KANAVA_SERVER_ROOT` or `/var/lib/kanava`):

| Command | Does |
| --- | --- |
| `add-user USER --password-file FILE`, `reset-password USER --password-file FILE`, `list-users` | Accounts. Passwords never appear in arguments or logs; there is no public signup or administration panel. |
| `issue-agent USER --label LABEL --library library --persistent --output FILE`, `list-agents USER`, `revoke-agent USER CREDENTIAL_ID` | Named agent grants ([AGENT-ACCESS.md](AGENT-ACCESS.md#establish-a-connection-once)). |
| `issue-token USER --output FILE` | A legacy 30-day token, used with `KANAVA_TOKEN_FILE=FILE kanava agent --no-profile --base-url …`. |
| `import-library USER LIBRARY` | Copy an existing local library, through a verified export and restore, into an account that has no library yet. |
| `concordance-sync USER --library library --github OWNER/REPO …` | Install or update a concordance corpus ([CONCORDANCE.md](CONCORDANCE.md)). |
| `backup --checkout DIR`, `restore --checkout DIR --destination DIR` | Private Git checkpoints and empty-server recovery (below). |
| `storage-rebuild LIBRARY [--schema 2/1] [--swap]` | Move a library between storage schemas (below). |

Browser recovery is scoped to the account. Pending work caches are mirrored into native immutable records every two seconds while connected, one record per changed draft, journal row or stored value, so a change sends only that record; failures appear in the bar's save state. Offline keystrokes remain on their originating browser until reconnection. Sign-out flushes normal saves and recovery. Local mode does not run the recovery mirror.

## Shared projects

Open **Settings › Project › Access** and add an existing Kanava username as a collaborator. The project appears in that user's selected library. Both users work on the same passages, drafts, editions, notes, and project workflows. Their reading position and workspace preferences are personal. The owner manages access, archives and restores projects and editions, deletes saved publications, and starts acceptance of imported English. Removing an editor takes effect on their next request.

The hosted API uses the same project and edition IDs for both accounts. With an owner session, use `GET /api/projects/PROJECT_ID/access` to list collaborators, `PUT /api/projects/PROJECT_ID/access` with `{"username":"USERNAME"}` to grant access, and `DELETE /api/projects/PROJECT_ID/access/ACCOUNT_ID` to remove it. A collaborator's access is bound to the libraries selected when it was granted. Named credentials for the editor's library can read shared passages and save drafts under the existing agent permissions.

The private server checkpoint preserves project access alongside account identities. A portable library backup contains the project's native work and history. Access belongs to the original hosted library.

## Deployment

Hosted sign-in allows ten failed password checks per client address and ten per username at that address in a rolling fifteen-minute window. A successful sign-in clears the shared address count and the count for the signed-in account on that address. Other usernames' counts on that address expire on their own.

Keep port 8743 unpublished and reachable only from trusted infrastructure on the private network. Standalone and Padma route public traffic through their edge proxies. `FORWARDED_ALLOW_IPS` defaults to `*` for private listeners. For a custom deployment, set it to the addresses or CIDRs of the proxies allowed to supply forwarding headers.

The edge must set `X-Forwarded-Proto` from the connection and put its verified client address last in `X-Forwarded-For`. Standalone Caddy sets the address itself. Padma's Nginx must append its actual peer address or replace the header with that address. When that peer is in Cloudflare's published networks, Kanava uses the visitor address from `CF-Connecting-IP`. Cloudflare must set this header from the visitor connection and Nginx must preserve it. Update the network list in `kanava/hosted.py` when Cloudflare changes it. [Cloudflare IP ranges](https://www.cloudflare.com/ips/)

### Deploy a fork

1. Fork the repository and enable Actions in the fork. Provision a dedicated Ubuntu 24.04 host reachable over SSH. Point your domain at the host and allow incoming HTTP and HTTPS on ports 80 and 443. Authorize a dedicated SSH key for root or for a user with passwordless sudo.
2. Set these **repository Actions secrets** in the fork.

   | Secret | Value |
   | --- | --- |
   | `KANAVA_DEPLOY_HOST` | SSH hostname or IP address |
   | `KANAVA_DEPLOY_ORIGIN` | Public HTTPS origin, for example `https://kanava.example.org` |
   | `KANAVA_DEPLOY_SSH_KEY` | Dedicated deployment private key |
   | `KANAVA_DEPLOY_KNOWN_HOSTS` | Server host-key entry, verified against the host console |
   | `KANAVA_DEPLOY_FIRST_USER`, `KANAVA_DEPLOY_FIRST_PASSWORD` | Account name and password (12–256 characters) to create on an empty installation |
   | `KANAVA_DEPLOY_USER`, `KANAVA_DEPLOY_PORT` | Optional SSH user and port. Defaults are `root` and `22`. |
   | `KANAVA_RESEND_API_KEY`, `KANAVA_RESEND_ALERTS_JSON` | Optional pair for [processing alerts](#processing-failure-email) |

3. Run **Deploy Kanava** on the fork’s `main`. The workflow sends that revision over SSH, installs Docker and Compose if needed, builds Kanava, and starts it behind Caddy with automatic HTTPS. It verifies the revision at your origin. Future pushes to `main` use the same path and retain the library volume.
4. Sign in at your configured origin. Deployment creates the initial account when the installation has no accounts. Use the operator CLI for later accounts, to create the first account manually, or to rotate a password.

   ```sh
   sudo docker compose --project-directory /etc/kanava-standalone exec -T kanava \
     python -m kanava.server_cli add-user YOUR_USER --password-file /dev/stdin < /path/to/private-password-file
   ```

Connect your own model providers using the [host provider instructions](#ai-providers-on-the-host) with `/etc/kanava-standalone/compose.yml`.

### Padma deployment

The service runs on s0. `s0-control-plane/kanava/` owns the release command, the Compose configuration, the HTTPS route and the backup service and timer; its installer puts the runtime Compose file at `/etc/kanava/compose.yml` behind the existing Nginx edge. Application data stays in `/var/lib/kanava`.

The container (`deploy/Dockerfile` in this repository) runs one non-root Python process (UID 10001) with the native workers, limited to 2 CPUs and 2 GiB of memory. Hosted workers run at most two model executions, and separately two reviews, at a time. Node and headless Chromium render PDF publications; the frontend is built once.

A merge to `main` triggers `.github/workflows/deploy.yml`. Padma sets `KANAVA_DEPLOY_MODE` to `managed` and configures its HTTPS origin using `KANAVA_DEPLOY_ORIGIN`. The workflow uses a dedicated key restricted to the installed Kanava release command. That command verifies the merged revision and uses the existing deployment lock and build. Superseded events skip the release. Control-plane reapplication uses the same command with current application main. The release sets `KANAVA_REVISION` in the running container to the full Git SHA. Kanava reports it in `X-Kanava-Revision` and as `revision` in authenticated `/api/health` (null if unset). The workflow requires HTTP 200 from `/login` and the matching header. Saved publication files keep their original rendering across deployments.

### Roll back a release

1. Branch from current `main` and revert the offending commit with `git revert BAD_SHA`. For a merge commit, use `git revert -m 1 BAD_MERGE_SHA`. Open a PR for the revert.
2. Before merging, prepare storage if the reverted code needs an older schema. Stop Kanava and its checkpoint job, take a verified backup and rebuild with the current release's storage tool. For a code-only rollback, keep using the current data root and volumes. [Storage schema conversion](#shared-artifact-storage)
3. If you need to recover data, stop writes and restore the latest compatible checkpoint to a new root. Verify the reverted release against the restored libraries before switching the app and checkpoint writer to that root or volume. Keep the displaced root for work newer than the checkpoint. [Empty-server recovery](#empty-server-recovery)
4. Merge the revert through the usual PR checks so Deploy Kanava releases the resulting `main` commit. Verify that `/login` returns HTTP 200 and `X-Kanava-Revision` matches that full SHA. Sign in and check an existing library opens and shows its saved work.

## AI providers on the host

The Processing place shows recent attempts under failed steps, with links to their retained output and error logs, and the authenticated `GET /api/jobs/{job_id}/steps-page` adds the CLI version, recovery window, inference events and provider request IDs when the CLI supplies them. If a translation reaches its deadline while a Codex transport retry is under way, Kanava gives the same invocation one bounded recovery window.

Each person connects Claude, Codex and Gemini in **Settings › AI models › Connections**; no shell on the host is needed. Kanava runs the provider CLI's own sign-in and shows the link and code it gives: Codex shows a one-time code to enter on its page, Claude and Gemini give a code to paste back. A sign-in lasts at most 15 minutes and is used only once its CLI confirms it, so a failed Reconnect leaves the working one in place. Connecting refreshes that provider's models and continues the work that waited for it. The operations are `GET` and `DELETE /api/settings/providers/{claude|codex|gemini}`, `GET`, `POST` and `DELETE …/sign-in` and `POST …/sign-in/code` ([agent commands](AGENT-ACCESS.md)).

Hosted, a connected sign-in belongs to that account alone, in `accounts/ACCOUNT/provider-sign-ins/` under the server root, readable only by the service user and outside every backup. An account without its own uses the server's, below. An account's own sign-in that lapses stops its work with a message; it never moves to the server's by itself, and **Disconnect** is how a person returns to it. On a personal computer there is one sign-in, the one your own CLIs hold, and Connect renews it.

- **Codex.** In the image, `KANAVA_CODEX_UPDATER` points to `/usr/local/bin/kanava-refresh-codex`. It uses a commit-pinned installer to fetch the latest Codex CLI at image build time, before hosted workers start, and nightly at 02:00 UTC. Each model execution uses the release checked during preflight. The server's ChatGPT sign-in is in `/var/lib/kanava/codex`.
- **Claude Code.** The image pins its version. The server's sign-in is in `/var/lib/kanava/claude`. A Claude slot can be saved while disconnected; work assigned to it stops until it is connected.
- **Antigravity.** Gemini reviews run only through the managed Antigravity CLI and its Google sign-in; Kanava has no Gemini API key. Hosted, install the verified binary as `antigravity/agy` under the server root. The server's sign-in is in `antigravity/home`, and counts once `antigravity/enabled` exists beside it. Locally, Kanava uses the `agy` on your `PATH`. Reviews that the retired Gemini API route left blocked on its key, billing or quota are retried through Antigravity; new sign-in or quota errors appear in job status.

## Processing failure email

After a translation batch exhausts its pinned attempts, the hosted worker queues one Resend alert for the run's retry cycle. Healthy work continues independently. An alert includes the failure code and a project link; the original processing evidence stays in the account. Processing and the authenticated job summary report delivery state.

Production release provisions alert delivery from the Kanava repository Actions secrets `KANAVA_RESEND_API_KEY` and `KANAVA_RESEND_ALERTS_JSON`. The key has sending-only access to the verified sender domain. The JSON contains `from` for the sender, `admin` for the approved superadmin address, and `recipients` mapping each native account ID to its approved address. Update the Actions secrets and run Deploy Kanava on main to rotate or reapply them. The release verifies the UID-10001 private bundle at `/run/secrets/kanava-resend/config.json` in the running container. The account and superadmin get separate messages unless the addresses match. The configuration stays outside native library backups.

For a separate hosted installation, set `KANAVA_RESEND_BUNDLE_FILE` to an owner-only JSON file with the same routing fields and a `key` field, or supply the routing as `resend-alerts.json` under the server root and mount the key at `/run/secrets/resend_api_key` (overridable with `KANAVA_RESEND_KEY_FILE`). The email loop makes at most three delivery attempts within twelve hours, preserving the same request and Resend idempotency key across restarts.

## Backups

**Settings › Library › Backups** (`GET /api/backups`, `PUT /api/backups/preferences`) controls automatic backups, their directory and interval, shows failures and retries, creates manual backups, downloads portable archives, and restores an archive into a new library. Backups are written outside the live library, by default every 60 minutes when the library has changed (15 minutes to a week), with no automatic deletion of older copies.

- **Automatic restore points.** The first automatic backup writes a baseline to `automatic.kanava-store` in the backup directory. Later ones reuse identical 64 KiB blocks and sections of the block index, and each restore point lists everything it needs, so recovering one never replays earlier changes. The worker still reads the whole library through a temporary SQLite snapshot for consistency and validation; allow space for it. An interrupted write commits neither a partial point nor its new blocks.
- **Manual backups and downloads** are standalone `.kanava` archives: SQLite's online backup of the database, every retained dictionary version, pending dictionary imports, pinned fonts and licences, and partial logs of unfinished model attempts. They are published atomically and never replace an existing file.
- **Restore** checks the declared schema and file list, hashes and sizes, SQLite integrity and relations, immutable references, source reconstruction, token ownership, query projections and dictionary and font dependencies before publishing. Unsafe paths, duplicate, encrypted, symlinked or undeclared entries are rejected; inputs are bounded to 64 GiB compressed and 256 GiB expanded. The restored library gets a new identity and is published atomically into a directory that does not exist yet. It keeps the archived automatic backup setting and interval and directs backups to its own sibling backup directory. Copied processing is paused, including jobs awaiting provider recovery. An enabled, unscheduled Final Edit waits for `POST /api/projects/{id}/processing/resume` or for someone to enable Final Edit in Processing settings or the agent CLI. Restoring never changes the original library. Open it with `--library PATH` (hosted: **Open restored library**).

Keep an independent copy of the store: shared blocks serve several restore points. Copy it while the worker is stopped, or with SQLite's online backup. Without the original library, the installed package lists and exports restore points by itself; then restore the exported archive from Backups:

```sh
python -m kanava.incremental_backups /backup/automatic.kanava-store
python -m kanava.incremental_backups /backup/automatic.kanava-store --point POINT_ID --output recovered.kanava
```

Export checks the point, its blocks and file hashes before publishing the archive. Native backups exclude passwords, sessions and credential secrets.

## Native hosted recovery

The complete server backup consists of its native library backups and the local server recovery manifest. The manifest pins one completed native restore point for each hosted library and preserves account identities and project access. Keep the pinned backup files with the manifest, preserving paths relative to the server root. For a live automatic store use SQLite's online backup API to copy it consistently.

```sh
python -m kanava.server_cli backup-native
python -m kanava.server_cli restore-native --destination /var/lib/kanava-rebuilt
```

The restore validates and stages every library and restores project access before publishing the new server root. The command accepts `--manifest FILE` as a separate server backup manifest. Reset account passwords and provision agent and provider credentials after recovery. Restored processing is paused.

### Retire hosted projects into backups

Capture a fixed recovery manifest after the projects to retire have stopped processing. Restore the manifest to an isolated server root and verify that it includes the projects and working history to retain. Keep the manifest and its referenced native files together.

Run the operator command with the fixed manifest and every project to keep. It rehearses the change on isolated database copies and audits the results.

```sh
python -m kanava.server_cli retire-projects --manifest /var/lib/kanava/pre-retirement.json \
  --expected-project-count COUNT --keep PROJECT_ID --keep PROJECT_ID
```

Repeat with `--apply` after verification. The command requires a current native checkpoint for each affected library and refuses to apply if the library changes during rehearsal. The retained projects keep their existing IDs, editions, and records. The Git backup branch retains each retired project's accepted-work bundle.

## Project archives in Git

The project checkpoint branch `project-work` holds one native `.kanava` per project and `projects.json` with the archive sizes and hashes. The archives preserve committed source editions, accepted translations and their original Ready decisions, completed notes, and selected policy and source dependencies. The full server backup carries working drafts, pending work, and the rest of the library history. A source-only project still has a source archive. Bundles preserve shared storage for retained artifacts. Git keeps earlier versions of each bundle.

Download a project archive through `GET /api/projects/PROJECT_ID/work-backup` and restore it into a new library with the existing Backups upload and restore operations. Hosted owners and their agents can download their own project archives. Publishers use `python -m kanava.server_cli backup-projects --checkout DIR` from the dedicated project checkpoint checkout. A checkpoint is successful after GitHub confirms the branch tip.

## Legacy private Git checkpoints

The legacy format checkpoints every hosted account's work as individual files to the private repository `Lotus-King-Research/kanava-backup`, through a repository-scoped writable key; a separate read-only key fetches the application source. The `kanava-backup` timer runs `server_cli backup` five minutes after the previous run finishes, in a dedicated disposable container with a 45-minute timeout and worker cleanup on cancellation. The checkout lock excludes concurrent manual and scheduled writers, and unpushed commits are retried even without new work. The export audits and reads one SQLite transaction and writes only changed files. Settings › Library › Backups also reports the checkpoint status.

A checkpoint counts only once its push succeeds; a failed push leaves the local commit for retry and reports failure. Work since the last successful checkpoint is the recovery window, and disconnected browser edits are not yet server backups.

The writer keeps its local commits and advances the private remote by fast-forward only. It starts from the actual remote tip, sends at most eight checkpoints per push, and retries smaller groups if a batch fails. A divergent remote stops the run; the next run resumes from the last accepted checkpoint. Large library indexes are split into pieces of at most 4 MiB, reassembled in byte order and checked against the original SHA-256 on restore. For unpublished checkpoints that already contain oversized indexes, the writer creates transport commits that carry the original commit ID in `Kanava-Source`, and records the mapping under `refs/kanava/transport/`; preserve those refs when moving the writer. A fresh recovery from the remote needs only the checked-out files.

If a table’s Git tree exceeds 32 MiB, the writer partitions that table in the published checkpoint into directories named for the first two hexadecimal digits of each row filename’s SHA-256. The server checkout stays flat. Restore accepts either layout and verifies the same manifest, row hashes and sizes. Use a current restore command for partitioned checkpoints.

## Empty-server recovery

1. Clone the private backup repository, then run `python -m kanava.server_cli restore --checkout /backup --destination /var/lib/kanava-rebuilt`.
2. The checkpoint contains `accounts.json`, per-library manifests, individual SQLite row JSON files, original content-addressed artifacts, fonts, dictionary objects and incomplete execution output. It carries each account's model choice, and contains no SQLite binary, passwords, login sessions, API tokens, SSH keys or provider sign-ins. Search indexes are rebuilt. Native validation verifies hashes, source and translation relations, projections and retained history before publishing the recovered folder.
3. Reset each account's password with the operator command, provision the named agent grants again, and re-establish Git authentication separately. People connect their providers again in Settings › Connections. Select the rebuilt root in the service configuration. Recovered jobs stay paused until resumed. A failed restore leaves the destination absent and never replaces an existing datastore.

The first hosted deployment's live verification, including a rebuild from a fresh private-Git clone into an empty datastore, is recorded in [history/evidence/hosted-accounts.json](https://github.com/Lotus-King-Research/kanava/blob/c348e3c06b2e07d3f0ec040699b29e22c74ca2fc/docs/history/evidence/hosted-accounts.json).

## Shared artifact storage

Schema 2 stores each repeated piece of a library's model inputs, prompts, review contexts and review pages once, as content-addressed nodes. Artifact hashes, records, receipts and history are unchanged, and every read is checked against the artifact's SHA-256. A library moves to schema 2, or back to schema 1, by rebuilding its database file in place:

1. While Kanava runs, in the Kanava container: `python -m kanava.server_cli storage-rebuild /var/lib/kanava/accounts/ACCOUNT_ID/library`. This copies the library into `storage-rebuild/` beside its database without blocking work. Run it again to catch up.
2. Stop Kanava, then run the same command with `--swap`. It takes the database exclusively (and refuses while anything still has it open), copies what was added since, runs the full native audit, checks that every table equals the original, and moves the rebuilt database into place in one atomic rename, so the library path always names a whole database. The previous database stays beside it as `kanava.sqlite3.schema<N>-TIME`. If a run is interrupted, run it again. The retry clears marked rebuild leftovers and reports any cleanup error. Once cleanup succeeds, it resumes the rebuild or reports `unchanged` if the library is already at the requested schema. A second rebuild of the same library is refused (`REBUILD_BUSY`) while one runs.
3. Start Kanava. Agent grants, sessions and settings are unaffected because the library directory stays the same.

To go back, repeat both steps with `--schema 1`. While nothing has been written since the swap, moving the kept original back into place also works. Git checkpoints of a schema-2 library use the `kanava-files-2` format: shared rows have no content file and each node is a `nodes/` file. Restore accepts both formats. The first automatic restore point after a swap is a full copy of the new, smaller database.
