export interface Project { project_id: string; title: string; author: string; description: string; selected_source_edition_id: string; archived: boolean; entity_version: number }
export interface SourceEdition { source_edition_id: string; name: string; active_text_version_id: string; is_original: boolean; entity_version: number }
export interface Edition { translation_edition_id: string; project_id: string; name: string; target_language: string; source_edition_id: string; text_version_id: string; purpose: string; parent_edition_id: string | null }
export interface ProjectDetail { project: Project; source_editions: SourceEdition[]; editions: Edition[] }
export interface Token { token_id: number; start: number; end: number; text: string; kind: 'lexical' | 'punctuation' | 'whitespace' }
export interface Alignment { source_token_ids: number[]; target_token_ids: number[]; kind: 'lexical' | 'punctuation' | 'source_implicit' | 'target_grammar' | 'transliteration'; reason: string | null; transliteration_tag: string | null; transliteration_profile_ref: string | null }
export interface Mark { start: number; end: number; kind: 'bold' | 'italic' | 'link'; href: string | null }
export interface Draft { sequence: number; base_revision: number; text: string; source_token_snapshot_id: string | null; alignment: Alignment[] | null; alignment_valid: boolean; marks: Mark[]; diagnostics: {code: string; message: string}[]; origin: string; provenance_ref: string | null }
export interface Pair { pair_revision_id: string; revision: number; target_text: string; source_token_snapshot_id: string; alignment: Alignment[]; policy_snapshot_ref: string; created_at: string; origin: string; request_id: string | null; target_token_snapshot_id: string }
export interface Segment { segment_id: number; text_version_id: string; source_text: string; source_start: number; source_end: number; initial_formatting: string; type: string; boundary_uncertain: boolean; boundary_reason: string | null }
export interface Row { segment: Segment; head: Pair | null; draft: Draft | null }
export interface Proposal { proposal_id: string; old_text: string; new_text: string; reason: string; state: string; start: number; end: number }
export interface SegmentState extends Row { source_tokens: {token_snapshot_id: string; tokens: Token[]} | null; target_tokens: Token[]; ready: boolean; needs_policy_review: boolean; proposals: Proposal[]; marks: Mark[]; reviews: {reviewer_kind: string; outcome: string; findings: {note: string}[]}[]; formatting: string; formatting_revision: number; terminology_findings: {message: string}[] }
export interface Parameter { key: string; group: string; label: string; type: 'number' | 'color' | 'select'; unit: string; default: string | number; minimum: number; maximum: number; step: number; options: string[] | null; css: string; rule: string }
export type Values = Record<string, number | string>;
export interface Preferences { schema_version: number; values: Values; retired_values?: Values }
export interface Settings<T> { data: T; version: number }
export interface SourceVersion { version: { text_version_id: string; source_text: string }; manifest_ref: string | null; segment_count: number }
export interface GlossaryEntry { entry_id: string; headword: string; preferred: string; language: string; aliases: string[]; allowed: string[]; discouraged: string[]; definition: string; context: string; rationale: string; references: unknown[]; phonetic: string; mandatory: boolean; active: boolean }
export interface Guidelines { translation: string; terminology: string; style: string; context: string }
export interface Policy { policy_id: string; name: string; scope: string; scope_id: string | null; revision: number; entries: GlossaryEntry[]; guidelines: Guidelines; active: boolean }
export interface Annotation { annotation_id: string; entity_version: number; type: 'research' | 'editorial' | 'pedurma'; body: string; anchor_text: string; anchor_status: string; state: string; lemma: string; variants: {witness: string; reading: string; locator: string}[] }
