# Hosted Kanava

Hosted mode adds invite-only accounts around the existing library application. Each account owns native library folders; humans use secure cookies and agents use revocable 30-day bearer tokens. Authentication covers every work endpoint, download and publication. The original local mode retains its API and storage keys. Account identity is retained alongside the existing human/agent attribution, and agent credentials cannot grant human Ready authority.

`python -m kanava serve --root /var/lib/kanava --origin https://translate.padma.io` starts hosted mode. `python -m kanava.server_cli --help` lists operator commands. Create or reset accounts with `--password-file`; passwords never appear in arguments or logs. `issue-token USER --output FILE` writes an agent token with mode 0600. Use `KANAVA_TOKEN_FILE=FILE kanava agent --base-url https://translate.padma.io ...` with the existing workflow commands. Operator commands require server access; there is no public signup or administration panel.

Browser recovery is scoped to the account, including the glossary worker. Pending work caches are mirrored into native immutable records every two seconds while connected; failures appear in the existing save indicator. Offline keystrokes remain on their originating browser until reconnection. Sign-out flushes normal saves and recovery. Local mode does not run the recovery mirror.

## Deployment

`s0-control-plane/kanava/compose.yml` starts one non-root Python process with the existing native workers, a shared limit of two Codex processes, 2 CPUs and 2 GiB RAM. Node and headless Chromium preserve PDF publication; the frontend is built once. Codex is pinned to 0.160.0 and retains the existing ChatGPT-only authentication/model policy. Its writable credentials directory is `/var/lib/kanava/codex`, excluded from work backups. Install or refresh that login through the CLI before running AI work.

`s0-control-plane/kanava/` owns the pinned application revision, Compose configuration, HTTPS route and backup service/timer. A merge to its `main` deploys through the existing restricted CI path; Kanava has no separate deployment polling loop. Its installer uses the existing Nginx edge and installs the runtime Compose file at `/etc/kanava/compose.yml`. Application data stays in `/var/lib/kanava`. A repository-scoped writable key accesses only `Lotus-King-Research/kanava-backup`; a separate read-only key fetches the application source. The backup timer runs every five minutes, prevents overlapping runs, and retries unpushed commits even without new work. The native Backups view also reports the private Git checkpoint status. Hosted backup/restore paths stay inside the owning account; restoring a portable archive offers Open restored library.

## Empty-server recovery

1. Clone the private backup repo, then run `python -m kanava.server_cli restore --checkout /backup --destination /var/lib/kanava-rebuilt`.
2. The backup contains `accounts.json`, per-library manifests, individual SQLite row JSON files, original content-addressed JSON/text/binary artifacts, fonts, dictionary objects and incomplete execution output. It contains no SQLite binary, passwords, login sessions, API tokens, SSH keys or Codex credentials. Disposable search indexes are rebuilt. Native validation verifies hashes, source/translation relations, projections and retained history before publishing the recovered folder.
3. Reset each account password using the operator command; re-establish Codex and Git authentication separately. Select the rebuilt root in the service configuration. Recovered jobs remain paused until explicitly resumed. A failed restore leaves the destination absent and never replaces an existing datastore.

Git checkpoints are successful only after push succeeds. A failed push leaves the local commit available for retry and reports failure. Work since the last successful off-server checkpoint is the recovery window; disconnected browser edits are not yet server backups. Default-library and restored-library assets are both exported.

Live verification is retained in `docs/evidence/hosted-accounts.json`: HTTPS browser login and reader, browser recovery, actual Codex execution, Chromium PDF rendering, and a fresh private-Git clone rebuilt into an empty datastore. Both editions retained all 340 reviewed passages, the exact 222-entry glossary and guidelines; human Ready remained zero and the second project remained paused.
