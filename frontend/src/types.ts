export interface ProcessingSettings {
  mode: 'group' | 'whole';
}
/** A setting a project saved before translation groups, kept as saved; it works as By translation group or Whole text. */
export interface RetainedProcessing {
  mode: 'segment' | 'batch' | 'whole';
  batch_size: number;
}
export interface AutoFixSettings {
  enabled: boolean;
  rounds: number;
}
export interface PassageFix {
  review_event_id: string | null;
  unavailable_reason: string | null;
  job_id: string | null;
  state: string | null;
  stage: string | null;
  error: string | null;
}
export interface Project {
  shared_by?: string;
  golden_preparation_id?: string;
  auto_fix?: AutoFixSettings;
  processing?: ProcessingSettings | RetainedProcessing;
  include_word_translation?: boolean;
  project_id: string;
  title: string;
  author: string;
  description: string;
  source_language: string;
  selected_source_edition_id: string;
  archived: boolean;
  entity_version: number;
}
export interface SourceEdition {
  source_edition_id: string;
  name: string;
  active_text_version_id: string;
  is_original: boolean;
  archived: boolean;
  entity_version: number;
}
export interface Edition {
  archived: boolean;
  entity_version: number;
  translation_edition_id: string;
  project_id: string;
  name: string;
  target_language: string;
  source_edition_id: string;
  text_version_id: string;
  purpose: string;
  parent_edition_id: string | null;
}
export interface ProjectDetail {
  shared_by?: string;
  golden_versions?: string[];
  processing_priority?: {enabled: boolean; version: number};
  project: Project;
  pipeline: import('./project_pipeline').PipelineState;
  source_editions: SourceEdition[];
  editions: Edition[];
}
export interface Token {
  token_id: number;
  start: number;
  end: number;
  text: string;
  kind: 'lexical' | 'punctuation' | 'whitespace';
}
export interface Alignment {
  source_token_ids: number[];
  target_token_ids: number[];
  kind: 'lexical' | 'punctuation' | 'source_implicit' | 'target_grammar' | 'transliteration';
  reason: string | null;
  transliteration_tag: string | null;
  transliteration_profile_ref: string | null;
}
export interface Mark {
  start: number;
  end: number;
  kind: 'bold' | 'italic' | 'link';
  href: string | null;
}
export interface Draft {
  sequence: number;
  base_revision: number;
  text: string;
  source_token_snapshot_id: string | null;
  alignment: Alignment[] | null;
  alignment_valid: boolean;
  marks: Mark[];
  diagnostics: {code: string; message: string}[];
  origin: string;
  provenance_ref: string | null;
}
export interface Pair {
  translation_issues?: {code: string; note: string; source_token_ids: number[]}[];
  pair_revision_id: string;
  revision: number;
  target_text: string;
  source_token_snapshot_id: string;
  alignment: Alignment[];
  policy_snapshot_ref: string;
  created_at: string;
  origin: string;
  request_id: string | null;
  target_token_snapshot_id: string;
  imported?: ImportedRevision;
}
/** The completed package an accepted revision's English came from (unchanged), and the model that aligned it. */
export interface ImportedRevision {
  package_id: string;
  source_revision: string;
  source_pair_id: string;
  alignment_model: string | null;
}
export interface SourceContent {
  kind: 'text' | 'image' | 'empty' | 'metadata' | 'graphic';
  external_pair_id: string;
  role: string;
  roles: string[];
  part: string | null;
  chapter: number | null;
  heading: string | null;
  assets: {path: string; sha256: string; alt: string}[];
}
export interface Segment {
  segment_id: number;
  text_version_id: string;
  source_text: string;
  source_content?: SourceContent;
  source_start: number;
  source_end: number;
  initial_formatting: string;
  type: string;
  boundary_uncertain: boolean;
  boundary_reason: string | null;
}
export type SourceJoin = [start: number, end: number];
export interface Row {
  marks?: Mark[];
  formatting?: string;
  formatting_revision?: number;
  findings?: number;
  source_joins?: SourceJoin[];
  segment: Segment;
  head: Pair | null;
  draft: Draft | null;
}
export interface Proposal {
  policy_outdated?: boolean;
  policy_change?: {parts: string[]; terms: string[]} | null;
  proposal_id: string;
  old_text: string;
  new_text: string;
  reason: string;
  state: string;
  start: number;
  end: number;
  created_at?: string;
  request_id?: string | null;
  base_revision?: number;
  /** Who took an accepted suggestion: an agent, or the person using Kanava. */ decided_by?:
    | 'agent'
    | 'human'
    | null;
  /** Another person who took or declined it in a shared project: their username, or null once they can no longer open
   * the project (#400). */ decided_by_username?: string | null;
}
/** Translation memory across a source checkpoint (carry_forward.py): where the English came from, and earlier English offered. */
export interface MemoryOrigin {
  kind: 'pair_revision' | 'draft';
  record_id: string;
  translation_edition_id: string;
  edition_name: string;
  text_version_id: string;
  segment_id: number;
  revision?: number;
  sequence?: number;
  origin: string;
  human_ready_revision?: number | null;
}
export interface CarriedRecord {
  record_id: string;
  current: boolean;
  provenance_ref: string;
  origin: MemoryOrigin;
  binding: Record<string, unknown>;
  checks: string[];
  carried: {alignment_groups?: number; marks?: number; translation_issues?: number};
  policy_current?: boolean | null;
  policy_current_when_carried?: boolean | null;
  actor: string;
  created_at: string;
}
export interface MemorySuggestion {
  record_id: string;
  record_ref: string;
  kind: 'pair_revision' | 'draft';
  target_text: string;
  translation_edition_id: string;
  edition_name: string;
  text_version_id: string;
  segment_id: number;
  revision: number | null;
  draft_sequence: number | null;
  origin: string | null;
  source_text: string;
  same_source: boolean;
  compatible_policy: boolean;
  current: boolean;
}
export interface PassageMemory {
  outcome: 'carried' | 'translate' | 'kept';
  reason: string;
  relation: string | null;
  parent_segment_ids: number[];
  report_ref: string;
  parent: {translation_edition_id: string; name: string; text_version_id: string};
  carried: {revision: CarriedRecord | null; draft: CarriedRecord | null};
  suggestions: MemorySuggestion[];
}
export interface SegmentState extends Row {
  fix?: PassageFix | null;
  /** A review of the accepted wording can be asked for, or one is on its way; null when it has one or reviews are off. */
  review_request?: 'available' | 'waiting' | null;
  validation_findings: {code: string; message: string}[];
  source_token_preference_version: number;
  preferred_source_snapshot_id: string | null;
  preferred_source_tokens: {token_snapshot_id: string; tokens: Token[]} | null;
  transliteration_profile_ref: string;
  source_tokens: {token_snapshot_id: string; tokens: Token[]} | null;
  target_tokens: Token[];
  ready: boolean;
  needs_policy_review: boolean /** When the current Ready decision was made. */;
  ready_at?: string | null /** Another person who made it, in a shared project (#400). */;
  ready_by_username?: string | null;
  proposals: Proposal[];
  marks: Mark[];
  reviews: {
    reviewer_kind: string;
    outcome: string /** A later review of the same kind replaced it: history, not owed. */;
    superseded?: boolean;
    policy_outdated?: boolean | null;
    /** Still current, though the guidelines were reworded since it was made. */
    policy_reworded?: boolean | null;
    policy_collections?: {name: string; revision: number}[];
    findings: {note: string}[];
  }[];
  formatting: string;
  formatting_revision: number;
  terminology_findings: {message: string}[];
  terms?: Term[];
  memory?: PassageMemory | null;
  ready_draft?: {status: 'ready' | 'checking' | 'needs_links'; alignment_request_id: string | null} | null;
  accept_on_ready?: boolean;
  word_draft_available?: boolean;
  points?: Point[];
  /** The other wordings the translator and the reviewer offer for the accepted wording (Options). */
  options?: PassageOption[];
}
/** A complete wording offered in place of the accepted one (passage_options.py): the translator's own, or the reviewer's
 * suggestion set into the passage. Each reason is a doubt or finding it answers. */
export interface PassageOption {
  option_id: string;
  text: string;
  by: 'translator' | 'reviewer' | 'you';
  reasons: {kind: 'doubt' | 'finding'; index: number; code: string; note: string; review_event_id?: string}[];
}
/** One voice in a passage point (passage_points.py): a finding of a current review, the translator's own doubt, or a check. */
export interface PointVoice {
  kind: 'finding' | 'doubt' | 'check';
  who: 'reviewer' | 'you' | 'translator' | 'checks';
  outcome?: 'uncertain' | 'changes' | null;
  review_event_id?: string;
  index: number;
  code: string | null;
  note: string;
  suggestion?: string | null;
  proposal_id?: string | null;
  entry_id?: string | null;
  /** A glossary check's term and the rendering it is about (weak spots T9). */ headword?: string | null;
  form?: string | null;
  source_token_ids: number[];
  target_spans: {start: number; end: number}[];
  created_at?: string | null;
}
/** The answer recorded on a point: kept (by you, an agent or Ready) or asked of the translator. */
export interface PointAnswer {
  outcome: 'keep' | 'ask';
  reason: string;
  actor: 'local-user' | 'agent' /** Another person who answered, in a shared project (#400). */;
  actor_username?: string | null;
  created_at: string;
  note_id: string | null;
  ready_event_id: string | null;
  declined?: string[];
  resolved?: string[];
}
/** What the current review, the translator and the checks raise about the accepted wording, answered once. */
export interface Point {
  point_id: string;
  voices: PointVoice[];
  source_token_ids: number[];
  target_spans: {start: number; end: number}[];
  decision: PointAnswer | null;
}
/** A glossary term that applies to a passage's source. */
export interface Term {
  entry_id: string;
  collection_id: string;
  headword: string;
  preferred: string;
  aliases: string[];
  allowed: string[];
  discouraged: string[];
  definition: string;
  context: string;
  mandatory: boolean;
}
/** One appearance control. `name` is what it is called away from its group; `suffix` follows a number that has no CSS unit; a `keyword` choice is a CSS keyword, which a stylesheet takes unquoted. */
export interface Parameter {
  key: string;
  group: string;
  label: string;
  name: string;
  type: 'number' | 'color' | 'select';
  unit: string;
  suffix?: string;
  default: string | number;
  minimum: number;
  maximum: number;
  step: number;
  options: string[] | null;
  scope?: string[];
  css: string;
  keyword?: boolean;
  rule: string;
}
export type Values = Record<string, number | string>;
export interface Preferences {
  schema_version: number;
  values: Values;
  retired_values?: Values;
}
export interface Settings<T> {
  data: T;
  version: number;
}
export interface GlossaryEntry {
  entry_id: string;
  headword: string;
  preferred: string;
  language: string;
  aliases: string[];
  allowed: string[];
  discouraged: string[];
  definition: string;
  grammatical_forms?: string;
  related_entries?: string;
  status?: string;
  context: string;
  rationale: string;
  references: {
    title: string;
    author: string;
    url: string;
    locator: string;
    passage: string;
    passage_marks?: Mark[];
  }[];
  phonetic: string;
  mandatory: boolean;
  active: boolean;
  prose_marks?: Partial<Record<'definition' | 'context' | 'rationale', Mark[]>>;
}
export interface Guidelines {
  translation: string;
  terminology: string;
  style: string;
  context: string;
  prose_marks?: Partial<Record<'translation' | 'terminology' | 'style' | 'context', Mark[]>>;
}
export interface Policy {
  policy_id: string;
  name: string;
  scope: string;
  scope_id: string | null;
  revision: number;
  entries: GlossaryEntry[];
  guidelines: Guidelines;
  active: boolean;
  selected_only?: boolean;
}
export interface Annotation {
  annotation_id: string;
  entity_version: number;
  type: 'research' | 'editorial' | 'pedurma';
  body: string;
  anchor_text: string;
  anchor_status: string;
  state: string;
  lemma: string;
  variants: {witness: string; reading: string; locator: string}[];
}
export interface Job {
  id: string;
  run_id: string;
  kind: string;
  state: string;
  error: string | null;
  created_at: string;
  updated_at: string;
}
export interface ProcessingAttempt {
  attempt_id: string;
  status: string;
  transport?: string;
  stdout_ref?: string;
  stderr_ref?: string;
  response_ref?: string | null;
  capacity_wait_ms?: number | null;
  process_ms?: number | null;
  recovery_seconds?: number;
  completed_output_items?: {reasoning?: number; message?: number};
  inference_events?: {kind: string; upstream_request_id?: string; failure?: string}[];
}
export interface RunDetail {
  job: Job;
  editions?: string[];
  segment_id?: number;
  run: {
    current_stage: string;
    current_segment: number;
    total_segments: number;
    completed_segments: number;
    failed_segments: number;
    state: string;
    error: {code: string; message: string} | null;
  } | null;
  steps: {
    key: string;
    operation: string;
    state: string;
    error: {message: string} | null;
    attempt_ids: string[];
    attempts?: ProcessingAttempt[];
  }[];
  worker_error: string | null;
  alert?: {state: string; attempts: number; error: string | null; missing_account_address?: boolean} | null;
}
export interface Phonetic {
  phonetic_revision_id: string;
  text_version_id: string;
  segment_id: number;
  revision: number;
  output_text: string;
  unresolved_token_ids: number[];
  origin: string;
  profile_ref: string;
}
export interface MemoryEntry {
  record_id: string;
  record_ref: string;
  project_id: string;
  project_title: string;
  source_edition_id: string;
  text_version_id: string;
  segment_id: number;
  translation_edition_id: string;
  edition_name: string;
  target_language: string;
  source_text: string;
  target_text: string;
  kind: string;
  origin: string;
  revision: number | null;
  draft_sequence: number | null;
  current: boolean;
  ready: boolean;
  was_ready: boolean;
  match: string;
  score: number;
}
export interface CorpusEntry {
  kind: 'corpus';
  project_id: string;
  project_title: string;
  source_edition_id: string;
  source_edition_name: string;
  text_version_id: string;
  segment_id: number | null;
  source_start: number;
  source_end: number;
  source_text: string;
  matched_text: string;
}
export type ResearchAction =
  | 'keyword'
  | 'suggest_translation'
  | 'lookup_word'
  | 'find_examples'
  | 'explain_grammar';
export interface ResearchHistory {
  request_id: string;
  result_id: string | null;
  action: ResearchAction;
  selected_text: string;
  job_id: string | null;
  state: string;
  error: string | null;
  created_at: string;
}
export interface ResearchDetail {
  result: {
    research_result_id: string;
    action: ResearchAction;
    execution_ref: string | null;
    created_at: string;
    response: {
      title: string;
      sections: {heading: string; text: string; reference_ids: string[]}[];
      alternatives: string[];
      uncertainty: string[];
    } | null;
  };
  selection: {side: string; selected_text: string};
  references: {
    reference_id: string;
    kind: string;
    record_ref: string;
    content: MemoryEntry | CorpusEntry | Annotation | DictionaryEntry;
  }[];
  retrieval: {memory_matches: number; corpus_matches: number; memory_candidate_limit_reached: boolean};
  proposals: Proposal[];
}
export interface DictionaryEntry {
  entry_id: string;
  entry_number: number;
  source_label: string;
  source_title: string;
  headword: string;
  description: string;
  resource_id: string;
  catalog_id: string;
  data_revision: string;
  data_sha256: string;
  index_sha256: string;
  lookup_profile_ref: string;
  matched_text: string;
  match_field: string;
}
export interface DictionaryResource {
  resource_id: string;
  origin: string;
  data_revision: string;
  raw_sha256: string;
  index_sha256: string;
  entry_count: number;
  created_at: string;
  diagnostics: {code: string; message: string}[];
}
export interface DictionaryTask {
  task_id: string;
  state: string;
  action: string;
  stage: string;
  current_label: string | null;
  labels: string[];
  completed: Record<string, string>;
  failures: Record<string, {message: string}>;
  download_bytes: number;
  download_total: number;
  indexed_entries: number;
  error: {message: string} | null;
}
export interface DictionaryOverview {
  catalog_version: number;
  catalogs: {catalog_id: string; commit: string; created_at: string}[];
  catalog: {catalog_id: string; commit: string; created_at: string};
  sources: {
    label: string;
    title: string;
    filename: string;
    download_bytes: number;
    state: string;
    resource: DictionaryResource | null;
    versions: DictionaryResource[];
    binding_version: number;
    identical_catalog_sources: string[];
    error: {message: string} | null;
  }[];
  preferences: Settings<{schema_version: 1; selected_sources: string[] | null; mode: string}>;
  tasks: DictionaryTask[];
  worker_error: string | null;
}
export interface DictionaryMatches {
  query: string;
  normalized_query: string;
  state: string;
  entries: DictionaryEntry[];
  matched: number;
  source_counts: Record<string, number>;
  unavailable: {source_label: string; state: string; message: string}[];
  next_offset: number | null;
}
