# Imported English acceptance: isolated live runs, 4 December 2026

The four owner packages from #24 ran through **Align and accept imported English** in fresh, isolated local libraries. Model calls were made only there. Nothing ran against translate.padma.io, and the protected reference library was not touched. Machine-readable results: [imported-acceptance-20261204.json](imported-acceptance-20261204.json). Screenshots: [imported-acceptance-20261204/](imported-acceptance-20261204/).

## Setup

- **Inputs.** `Blazing-Lamp-Kanava-49924adc.json`, `Tashi-Kanava-66308728.json`, `String-of-Pearls-Kanava-8d5b83a9.json` and `Dra-Thal-Gyur-Kanava-5479e972.json` from the owner's Downloads. Their sizes and SHA-256 hashes match issue #24's comments. Each was imported with `kanava agent --no-profile completed-import`, which reproduced production's state: every passage an uncommitted draft, with no words, phonetics, heads or jobs.
- **Libraries.** Library A (Blazing Lamp, Tashi, String of Pearls) and library B (Dra Thal Gyur, run in parallel to save time) were fresh directories, each served by `python -m kanava --library DIR` on loopback with the normal pipeline worker.
- **Model.** The catalogue's `alignment` role: `gpt-6.2-sol` at `max` reasoning (primary slot), through Codex CLI `0.171.0-alpha.13` signed in with ChatGPT. The Homebrew `codex` (0.162.0) is older than Kanava's 0.166.0 minimum, so the libraries used the Codex CLI bundled with the ChatGPT app. Usage counts against the ChatGPT plan, not API billing; costs below are API-equivalent estimates.
- **Code.** The runs used this branch before its final rebase onto `main`. Blazing Lamp started on the first commits and finished with the punctuation fix (`e045ba5` here). Tashi, String of Pearls and Dra Thal Gyur ran on the batch-budget commit (`7567f10` here), the operation as it stands. Later commits change only the editor's stage label, documentation and tests, except that the #232 follow-up gives each passage its own source window, where these runs used one window per batch, and never sends a draft changed during a run.
- **Settings.** Library execution timeout 1,800 s (production default 900 s), retry limit 2. Batch size and concurrency per run are in the table.

## Results

| Book (source commit) | Passages | Accepted | Left as drafts | English byte-identical | Source objects and pair IDs | Ready now possible (human) | Run |
| --- | ---: | ---: | --- | --- | --- | --- | --- |
| Blazing Lamp (`49924adc`) | 110 | **110** | none | yes | intact: 110 text | 110 of 110 | 8 per call, 2 at once; 1 h 48 min, including restarts |
| The Great Tantra Endowed with Auspicious Beauty (`66308728`) | 117 | **117** | none | yes | intact: 116 text, 1 image | 117 of 117 | 12 per call, 4 at once; 32 min |
| The String of Precious Pearls (`8d5b83a9`) | 674 | **674** | none | yes | intact: 547 text, 127 metadata | 674 of 674 | 20 per call, 4 at once; 1 h 44 min |
| Dra Thal Gyur (`5479e972`) | 2,667 | **2,667** | none | yes | intact: 2,648 text, 15 empty, 4 graphic | 2,667 of 2,667 | 28 per call, 4 at once; 5 h 20 min, after a first run of 96 passages at 16 per call (1 h 6 min) |

Every passage that failed validation in a batch was settled by its single-passage repair, so none was left as a draft for a validation reason, and none had changed after import. Each project's runs: one completed alignment run; Tashi and String of Pearls also show one run cancelled before it started (re-queued with larger batches), and Dra Thal Gyur one run cancelled after 96 passages for the same reason. Their accepted passages stayed accepted.

All four books:

- **English byte-identical.** Every passage's accepted text (or remaining draft) equals the imported draft captured before the run and the package's payload hash. Marks are unchanged.
- **Source objects and original pair IDs intact.** Each passage's source hash, object kind (text, image, empty, graphic), external pair ID and complete source-content record are unchanged, as are the package's pair-to-passage mappings and the original package export.
- **Imported notes keep their attribution.** Note counts, the `completed-package-import` actor, imported note IDs, states and exact bodies are unchanged.
- **Truthful provenance.** Every accepted revision is `origin: agent`, with no translation request or attempt. Its lineage names the package, source commit and original pair ID for the English, and the model execution for the alignment.
- **No AI review, no Ready.** Each project's only jobs are its alignment runs, and the evidence libraries contain no Ready marks. For each of the four books, the translation workflow now reports every passage translated and structurally valid, with phonetics, no uncommitted drafts, and AI review as the only blocker.
- **Ready is now possible, for a human.** On a disposable copy of each library (deleted afterwards), a human-actor Ready succeeded on three passages per book, including Tashi's image-only title. An agent was refused with `HUMAN_REVIEW_REQUIRED`.

### Nontext passages

Tashi's image-only title and Dra Thal Gyur's 19 source objects without text (15 empty annotation anchors, 4 unresolved graphics) carry English editorial placeholders, such as "[Unresolved source graphic …; no transcription supplied.]". With no source words to link, the model aligned them as target-only material with explicit reasons, for example: "These words are an editorial description of the image-only title, not a translation of retained source tokens." They validated and were accepted like every other passage. Keeping them as drafts instead would need a separate rule.

### Validation and terminology notices

Each accepted passage keeps the validator's review notices (for example `TARGET_GRAMMAR_REVIEW`, the model's reason for an English-only word) and the current glossary checks. They show in the passage conversation for the human reviewer and are acknowledged at Ready, as for any passage.

## Cost

API-equivalent at OpenAI's standard rates for `gpt-6.2-sol` ([pricing](https://developers.openai.com/api/docs/pricing), read 4 December 2026): $2.00 per million input tokens, $0.10 per million cached input tokens and $10.00 per million output tokens (reasoning tokens are output). Token counts are the CLI's own receipts in each library's usage ledger.

| Book | Model calls | Input tokens (cached) | Output tokens (reasoning) | Measured | Per passage | Production estimate |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Blazing Lamp | 26: 16 batch, 5 single-passage repairs, 3 abandoned by restarts (no usage reported) | 2,468,995 (155,008) | 560,870 (331,570) | $10.25 | $0.093 | **$5–6** |
| Tashi | 10 batch | 1,313,328 (30,976) | 314,615 (155,603) | $5.71 | $0.049 | **$6** |
| String of Pearls | 37: 34 batch, 3 single-passage repairs | 5,218,985 (275,200) | 1,147,232 (553,331) | $21.39 | $0.032 | **$21** |
| Dra Thal Gyur | 115: 105 batch, 6 single-passage repairs, 7 abandoned by restarts (no usage reported) | 15,363,218 (535,808) | 3,906,571 (1,681,821) | $68.77 | $0.026 | **$66** |

- **Production estimate.** The cost of a production run on the operation as it stands, with these batch sizes and no restarts. Blazing Lamp's measured cost includes two whole-batch repairs before the punctuation fix, 8-passage batches and calls lost to restarts, so its estimate uses Tashi's rate (similar passage length and policy). Dra Thal Gyur's uses its second run alone: $63.49 for 2,571 passages at 28 per call.
- **Time in production.** The hosted server shares two Codex slots across all accounts, so a production run takes about twice the four-at-once times above: roughly 1 h each for Blazing Lamp and Tashi, 3.5 h for String of Pearls and 11 h for Dra Thal Gyur. Other Codex work in the account waits meanwhile.
- **Timeout.** Production's default per-call timeout is 900 s. Here, median batch calls took 10–14 min; the longest took 14 min (Blazing Lamp, Tashi), 18 min (String of Pearls) and 24 min (Dra Thal Gyur, 28 per call). Before a production run, either raise the timeout to 1,800 s in Settings → Processing, or use smaller batches (8 for Blazing Lamp and Tashi, 12 for String of Pearls, 16 for Dra Thal Gyur), which costs more per passage.
- **Plan usage.** These runs used the owner's ChatGPT plan through Codex, so no API invoice; the figures show what the same tokens would cost on the API.

## What the runs taught

- **Whole-source alignment cannot fit the biggest book.** Dra Thal Gyur's source (468 KB) and policy (321 KB) exceed the model's context, so bulk runs send the exact neighbouring passages instead.
- **One-sided punctuation needs a reason.** The validator requires it and the translation prompt said so, but the alignment prompt did not. In Blazing Lamp's first hour, two whole batches failed this way and were repaired passage by passage. After the instruction was added, no whole batch failed: Tashi needed no repair calls, and String of Pearls three single passages.
- **Each call carries about 15k reasoning tokens however many passages it holds.** Splitting at a fixed 400 KB cut Dra Thal Gyur's batches to 8 passages, putting the book on course for about ten hours. Splitting by the CLI's own budget rule (which can use the model's extended window) let 28-passage batches through and roughly halved the cost per passage.
- **Restarts lose in-flight calls.** Moving the servers to new code three times during these runs abandoned some in-flight calls. Their usage is reported as unknown, and the measured costs include only reported usage.
