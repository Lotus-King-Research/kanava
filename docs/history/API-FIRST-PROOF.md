# Native edition-to-translation proof

2 October 2026. The development text passed end-to-end verification. The second run was paused at the user’s request before any passage translation. This record is not final publication approval.

| Lotsawa House Tibetan source | Source edition extent | Native project | Result |
|---|---|---|---|
| [Patrul Rinpoche, Self-Liberating Meditation](https://www.lotsawahouse.org/bo/tibetan-masters/patrul-rinpoche/self-liberating-meditation) | Collected works vol. 8, pp. 319–338: 20 Tibetan pages | `project_1e68d08c578445b18279b8b84f556ed8` | Verified ready for review, 11:41 UTC. Both English editions: 340/340 accepted passages, valid alignments, current phonetics and AI reviews. |
| [Yukhok Chöying Rangdrol, How to Practice the Dzogchen Path](https://www.lotsawahouse.org/bo/tibetan-masters/yukhok-chatralwa/how-to-practice-dzogchen) | Collected works vol. 2, pp. 403–414: 12 Tibetan pages | `project_e2d1e995403f4e3792d78c93199ccfc9` | Fresh CLI import started 11:42 UTC, after the first proof passed. Paused at the user’s request before segmentation completed; 0 translated passages. |

The Tibetan pages supply the source. Published English translations were not translation input. Native import retains the fetched source and extraction provenance. Both projects use Kanava's ordinary source, close and readable editions, alignments, phonetics, policies, notes, reviews and history. Translation work uses HTTP/JSON CLI operations; the existing interface displays the same saved work.

## Exact standards

The reference is [Lotus-King-Translation's Tibetan text project template](https://github.com/Lotus-King-Translation/tibetan-text-project-template/tree/f6431c25c7c9fa852c404b8cd3e0e3cdeae1178f), commit `f6431c25c7c9fa852c404b8cd3e0e3cdeae1178f`.

- `expanded_tibetan_english_glossary.csv`: 222 entries, all 1,776 original cells preserved in the native glossary table. SHA-256 `6b9029f7f02494e947e6a1273da7916b358e4d0738b35f012ce4da662d3fbbaf`.
- Complete `tibetan_translation_standard_v2.md`: byte-exact guideline, SHA-256 `934f54616d1c55a6ecb0c594108397cca5b317dafc7c2c945972ffd1351b7760`.
- Native policy input: SHA-256 `b116524b63ca0499558595fb68255bd015cf732e7cbee737faaca08e9f647d80`. One selected canonical glossary and guideline collection per project; unrelated shared policies are excluded. Reference dictionaries remain a separate feature.
- Translation and review receive the complete policy content in a lossless compact representation. Pending terminology proposals remain pending; permitted provisional uses and unresolved readings are disclosed for human review.

## First proof evidence

The read-only verification passed all 27 checks, including unchanged readiness before/after the snapshot, exact source/manifest coverage, original policy retention, all glossary cells, full guidelines, both accepted editions and zero human Ready marks.

| Current edition | Pass reviews | Uncertain reviews | Revision required | Human Ready |
|---|---:|---:|---:|---:|
| Readable | 294 | 46 | 0 | 0 |
| Close | 297 | 43 | 0 | 0 |

Uncertainty notes and terminology-check notices remain visible. Machine completion does not erase these findings or confer human approval. A finite terminology audit covered all 680 original accepted heads; 32 native passage revisions and six source-bound editorial notes address the identified corrections and disclosures. Fresh review of relevant notes retains their exact revisions and cannot reuse a review made before a note changed.

Source SHA-256: `38f356ae0e758a9e9f0001f2a707d4420cc1162a447aa18821ceba4f3d87df4e`. Manifest: `4c217ffbdce507d8ea4ab9b5ccd7440fa69bf80729030773609d2d5062d01762`.

The first import occurred at 06:21 UTC; the retained canonical policy input was installed at 07:19 UTC while developing the workflow. The fresh second run installs that policy before native processing begins.

The [retained proof summary](evidence/api-first-patrul.json) records all 27 checks and exact counts. Local detailed evidence: its original `/tmp/kanava-workflow/patrul-proof-v2/report.json`, adjacent HTTP snapshots, and `/tmp/kanava-workflow/terminology-audit-4/coverage-union.json`. Durable source, policy, execution, revision and review records remain in the native Kanava library.

## Validation and limits

Final integration passed 562 backend tests, Ruff, the frontend build and three focused browser tests covering live updates, offscreen revisits, selection/focus and human draft protection. A subsequent automatic-resume cancellation guard passed three focused CLI checks. The broad browser baseline had 302 passes and two failures; its reader failure passed a focused rerun, while the publication-close timeout remains a recorded baseline limitation. No new full browser run is claimed.

The API-first development rule is in [AGENTS.md](../../AGENTS.md). Remaining capabilities and agent-interface work are in the [API-first catalogue](../API-FIRST-CATALOGUE.md). Further translation work is stopped at the user’s request; no second-text completion is claimed.
