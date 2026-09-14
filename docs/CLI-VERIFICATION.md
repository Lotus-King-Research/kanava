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

The adapter uses an isolated temporary working directory, read-only sandboxing, disabled model tools and a one-shot schema-constrained response. It does not repoint HOME/CODEX_HOME or use bypass flags. CLI execution policy rules remain enabled. The CLI's account credentials remain outside Kanava.
