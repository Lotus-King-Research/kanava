# Complete reference machine run

The original Lotsawa House reference run completed at **08:03:27 UTC on 15 September 2026**. The source remains exactly 6,843 Unicode scalars with SHA-256 `286de7f30b5c72e141ba39091ec36953fbdbb8c680610b0a76d897f131bba011`. All 146 passages have independent Word translation and Readable translation pairs. No replacement import or fixture was used.

[The retained-data audit](evidence/reference-completion.json) verifies all artifact hashes, authority edges, manifest reconstruction, source and target token coverage, and complete pair alignment contracts. It confirms 292 revision-one translation heads, 292 attributed AI reviews and 146 KVP revisions with exact output/token coverage and no unresolved phonetic tokens. All 585 consumed model steps completed: one segmentation, 146 tokenizations, 146 two-edition translations and 292 reviews. Earlier retries remain retained; a completed run does not mean every historical attempt succeeded.

Every consumed execution used the CLI, requested `gpt-6-astra` and `xhigh`, retained the whole source in its prompt, and passed the adapter's context verification. Effective model/reasoning identity was not independently reported by the CLI and is not inferred from the requested flags. No model API integration was used.

AI reviews report 284 passes, seven uncertain readings and one requested terminology change: eight findings altogether. The run is now `awaiting_human_review`. There are **zero human Ready marks**, zero supplied policy collections/drafts and one pending mapping proposal. The user's unspecified style remains empty. No execution attempts remain unclosed.

This establishes complete machine processing and retained-data integrity. It does not certify linguistic correctness, extraction/headings/notes, human review, final publication or the complete application. Those acceptance gates remain open in [the implementation ledger](IMPLEMENTATION.md).
