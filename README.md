# Kanava

A local Tibetan translation workbench. A project holds one source text, its derived source editions, and independently editable translations. The product lineage is BuddhistCat → LopenLing → Pairs → Kanava.

For Kanava as it is on `main`, see the [living documentation](docs/README.md).

## Documentation

One living document per area:

| Area | Document |
| --- | --- |
| Product structure and UX: the bar, modes, places, Settings, the editor, inspector, Reader and Publish | [docs/PRODUCT.md](docs/PRODUCT.md) |
| Translation workflow: pipeline, Auto-fix, AI review, Ready for review and Ready, models | [docs/TRANSLATION-WORKFLOW.md](docs/TRANSLATION-WORKFLOW.md) |
| Agent access and API: connections, conventions, commands | [docs/AGENT-ACCESS.md](docs/AGENT-ACCESS.md) |
| Imported and completed work | [docs/COMPLETED-WORK.md](docs/COMPLETED-WORK.md) |
| Operations: local and hosted running, deployment, backups, recovery, storage | [docs/OPERATIONS.md](docs/OPERATIONS.md) |

References: the [external review protocol](docs/EXTERNAL-REVIEW.md), the [API-first catalogue](docs/API-FIRST-CATALOGUE.md), [Tibetan concordance](docs/CONCORDANCE.md) and [imported English acceptance](docs/IMPORTED-ACCEPTANCE.md). Dated review records are in [docs/history](docs/history/).

To host your own Kanava, [deploy a fork](docs/OPERATIONS.md#deploy-a-fork).

Kanava’s original code is available under the [MIT License](LICENSE).

## Run locally

Requires Python 3.12+, uv, and Node.js 20.19+ or 22.12+.

```sh
uv sync --extra dev
npm ci
npm run build
npx playwright install chromium
uv run kanava
```

Open [Kanava on this computer](http://127.0.0.1:8743). The default library is `~/.local/share/kanava`; use `uv run kanava --library /path/to/library --port 8743` to choose another library. The server binds to loopback only.

For interface development, run `uv run kanava` and `npm run dev` in separate terminals. Vite proxies local service requests from port 4173 to port 8743.

## Agent workflow

For hosted Kanava, establish a [persistent agent connection](docs/AGENT-ACCESS.md) once. The installed CLI then discovers the saved account and library profile in fresh sessions, across projects, without a browser login or per-command token exports. Start with `kanava agent connection-status` and `kanava agent api-get /api/projects`. Use `--no-profile` when intentionally working against a local server instead of a saved hosted default.

With Kanava running, the agent CLI uses the selected local or hosted HTTP API and writes the same native projects, policies, translations and reviews displayed by the interface:

```sh
kanava agent translate --url https://www.lotsawahouse.org/bo/... --policy /path/to/policy.json --operation-id unique-import-id
kanava agent prepare --text source.txt --policy policy.json --operation-id prepare-book
kanava agent start PROJECT_ID --policy /path/to/policy.json --operation-id unique-workflow-id
kanava agent status PROJECT_ID
kanava agent wait PROJECT_ID --timeout 60
kanava agent control JOB_ID pause
kanava agent passage EDITION_ID SEGMENT_ID
kanava agent schema DraftSave
kanava agent export PROJECT_ID --input publication.json --format pdf --operation-id export-book --output book.pdf
```

Supply a native `PolicyInput` JSON file containing the exact glossary and full guidelines; the CLI installs and selects it before processing. Every change takes an operation ID for a safe retry, and edits carry the exact revision they were based on. `ready_for_review` means the machine stages are complete without material defects requiring revision; it never grants human **Ready**. The [agent access document](docs/AGENT-ACCESS.md) lists every command and convention, the [translation workflow](docs/TRANSLATION-WORKFLOW.md) says what runs, and the [development mandate](AGENTS.md) applies to future changes.

## Verification

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npx biome ci --error-on-warnings
npm run test:unit
npx playwright install chromium
npm run test:e2e
```

`npx biome ci --error-on-warnings` checks the TypeScript and JavaScript format and lint rules (`biome.jsonc`); `npm run format` applies the format. `npm run test:unit` runs Vitest's unit tests of the frontend logic that runs without a browser (`tests/unit`), in Node.

PR CI gives the Python and browser shards and the Reader scale test six minutes each. The glossary scale test has eight minutes. The Playwright install has fifteen minutes and each test job thirty, so a hung setup step fails instead of holding the required check. The install takes the packages Playwright adds to the runner image (its fonts) from the Actions cache that the Playwright packages workflow saves on main, so it does not wait on an Ubuntu mirror; when a package is not cached it falls back to `playwright install --with-deps`. New tests enter the shards through normal discovery. Use the job timings to rebalance the suite as a shard approaches the budget.

Browser tests run an isolated temporary library containing explicitly labeled fixtures. They do not add fixture translations to the user's library. Generated JSON schemas are under `schemas/`; regenerate them and initial CSS with `uv run python scripts/export_contracts.py`.
