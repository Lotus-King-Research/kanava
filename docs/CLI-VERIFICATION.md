# Live CLI verification — 14 September 2026

A live source-word-tokenization request completed through Codex CLI 0.154.0, authenticated through its existing ChatGPT login. The command explicitly requested `gpt-6-astra` with `model_reasoning_effort="xhigh"`. No model API key or SDK was used.

- Attempt: `attempt_b2845bb7cc884f1085ed38d9e3768500`.
- Source: `བོད་ ཡིག།`; complete source supplied in the retained prompt.
- Validated result: `{"tokens":["བོད","་"," ","ཡིག","།"]}`.
- Context: new one-shot thread, bounded prompt/schema, no tool or compaction events, complete reported usage within the retained budget.
- Usage reported by the CLI: `[{"input_tokens": 14140, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 398, "reasoning_output_tokens": 362}]`.
- Effective model/reasoning fields remain null because the JSONL stream did not report them independently. Requested settings are retained separately.
- Prompt artifact: `8736a91c482ff037cf7634ea99144be19a2944b1a872f914cbb3f884cf7aa5b0`.
- Response schema artifact: `d8cb1115c8a7f54d4b48d003a68cca9f17218d8a2591b90bfe5d13120c5236d8`.
- Canonical validated response artifact: `05d06dfb40be81debf10e3afd4949de2f5a78015e6f3664837979557dd4745d6`.
- JSONL stdout artifact: `c8b240ac163bbfe816a4631cd6ef2d017594b06f586a1ec2d1a355763faea9b0`.
- Stderr artifact: `78c911484a5d69bb95ddcd99be7c043bd95b92b995db93c03a7106a93ea6966a`.

Artifacts are retained in the local `.kanava/live-check` SQLite library, excluded from Git. This verifies the transport and one small tokenization request, not the full translation/research/publication pipeline.

The adapter uses an isolated owned working directory retained until terminal execution evidence is committed, read-only sandboxing, disabled model tools and a one-shot schema-constrained response. It does not repoint HOME/CODEX_HOME or use bypass flags. CLI execution policy rules remain enabled. The CLI's account credentials remain outside Kanava.


## Live reference pipeline

The owner’s Lotsawa URL was imported through the normal GUI at 12:45:50 UTC. Its 6,843-scalar source was segmented into 146 exact units. Segmentation completed at 12:57:04 UTC on the first attempt (`attempt_4cd701cbeff74cb6bdf6941a4e2a9f77`). Source reconstruction and the immutable manifest passed validation. Source SHA-256: `286de7f30b5c72e141ba39091ec36953fbdbb8c680610b0a76d897f131bba011`.

At the retained 13:02:46 UTC checkpoint, the first two passages each had close/readable translation pairs, KVP phonetics and an AI review per pair. The four pairs passed token coverage and complete alignment validation. Four AI review records existed; zero human Ready marks existed. The run continued on passage 3. [Checkpoint and attempt identities](evidence/live-reference-checkpoint.json).

This verifies the complete machine-stage path for those two passages. It does not certify the remaining reference text, live selection research, publication, backup/restore or the whole product. Deterministic research/browser fixtures remain explicitly distinct from live CLI evidence.

## Reconnect and transport fallback

Passage 22 exposed an adapter defect: the CLI exited successfully after DNS failures and a WebSocket-to-HTTPS fallback, but Kanava treated each `error` notification as an unverifiable context event. The retained attempt includes seven reconnect notices, one transport fallback item, one final model message and one completed turn. The [official non-interactive documentation](https://learn.chatgpt.com/docs/non-interactive-mode) lists error events in the JSONL protocol; the specific recovery behavior here was observed in the retained local trace.

The corrected parser permits only the observed reconnect/fallback forms inside a single successfully completed turn. It still requires a new thread, exactly one turn start/completion, valid positive usage within the retained context budget, permitted text-only items, schema-valid output and agreement between the final stream message and response file. Unknown errors, compaction/tools, malformed items, multiple turns and trailing events fail. Terminal connection errors produce `NETWORK_UNAVAILABLE`, and the queue preserves completed prerequisites until resumed.

[Replay evidence](evidence/cli-reconnect-replay.json) pins the original stdout, response and schema hashes. Replaying the new validator accepted the stream and matching schema-valid response without modifying or applying the original failed execution record. The normal pipeline was resumed after restart with all 42 heads, the source manifest and 86 completed steps retained. [Resume evidence](evidence/cli-reconnect-resume.json). The captured regression fixture replaces the thread identity and generated translation with explicit test content.


## Full reference machine completion

The original run completed all 146 passages at 08:03:27 UTC on 15 September 2026. [Completion evidence](REFERENCE-COMPLETION.md) records 292 accepted pairs, 292 AI reviews, 146 KVP revisions and validation of all 585 consumed CLI executions and their whole-source prompts. Eight AI findings remain; no passages have human Ready marks. This supersedes the earlier progress checkpoints for machine completion, while linguistic, extraction and final publication acceptance remain open.
