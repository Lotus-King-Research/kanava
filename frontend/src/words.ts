import {api, button, el, input, report, select} from './client';
import {dictionaryEntry} from './dictionaries';
import type {DictionaryMatches, MemoryEntry, SegmentState, Term} from './types';

export interface WordsSelection {text: string; side: 'source' | 'target'; start: number; end: number}
export interface WordsContext {
  editionId: string; segmentId: number; state: SegmentState; selection: WordsSelection | null;
  addTerm: (tibetan: string, english: string) => Promise<void>;
  catalogue: () => Promise<void>;
  open: (entry: MemoryEntry) => Promise<void>;
}

const characters = (text: string, start: number, end: number) => Array.from(text).slice(start, end).join('');
const bare = (text: string) => text.trim().replace(/[་།༎\s]+$/u, '');

/** What the saved alignment links a selection to on the other side, one run of adjacent words at a time. */
export function counterpart(state: SegmentState, side: 'source' | 'target', start: number, end: number) {
  const groups = state.draft ? (state.draft.alignment_valid ? state.draft.alignment ?? [] : []) : state.head?.alignment ?? [];
  const own = side === 'source' ? state.source_tokens?.tokens ?? [] : state.target_tokens, other = side === 'source' ? state.target_tokens : state.source_tokens?.tokens ?? [];
  const chosen = new Set(own.filter(t => t.kind !== 'whitespace' && t.start < end && t.end > start).map(t => t.token_id)), linked = new Set<number>();
  for (const group of groups) if ((side === 'source' ? group.source_token_ids : group.target_token_ids).some(id => chosen.has(id))) for (const id of side === 'source' ? group.target_token_ids : group.source_token_ids) linked.add(id);
  const text = side === 'source' ? state.draft?.text ?? state.head?.target_text ?? '' : state.segment.source_text, runs: string[] = [];
  let run: [number, number] | null = null;
  for (const token of other.filter(t => t.kind !== 'whitespace').sort((a, b) => a.start - b.start)) {
    if (linked.has(token.token_id)) run = run ? [run[0], token.end] : [token.start, token.end];
    else if (run) { runs.push(characters(text, ...run)); run = null; }
  }
  if (run) runs.push(characters(text, ...run));
  return runs.join(' … ');
}

/** Terms whose Tibetan, or chosen English, meets the selection. */
export function matchingTerms(terms: Term[], tibetan: string, english: string) {
  const bo = bare(tibetan), en = english.trim().toLocaleLowerCase();
  return terms.filter(term => bo && [term.headword, ...term.aliases].some(word => { const head = bare(word); return !!head && (head.includes(bo) || bo.includes(head)); })
    || en && [term.preferred, ...term.allowed].some(word => !!word && (word.toLocaleLowerCase().includes(en) || en.includes(word.toLocaleLowerCase()))));
}

export function termCard(term: Term, matched = false) {
  const card = el('article', 'words-term'); card.dataset.entry = term.entry_id; card.dataset.match = String(matched);
  const title = el('div', 'words-term-title'), headword = el('span', 'tibetan words-term-headword', term.headword); headword.lang = 'bo';
  title.append(headword, el('span', 'mapping-arrow', '→'), el('span', 'words-term-rendering', term.preferred || 'No rendering chosen'));
  if (term.mandatory) title.append(el('span', 'words-term-flag', 'Required'));
  card.append(title);
  const also = [...term.allowed.filter(Boolean), ...term.discouraged.filter(Boolean).map(word => `not “${word}”`)];
  if (also.length) card.append(el('p', 'words-term-also', also.join(' · ')));
  if (term.definition) card.append(el('p', 'words-term-definition', term.definition));
  return card;
}

function section(kind: string, label: string) {
  const node = el('section', `pane-section words-${kind}`), heading = el('div', 'pane-section-header');
  heading.append(el('h3', 'pane-section-label', label)); node.append(heading); node.setAttribute('aria-label', label);
  return {node, heading};
}
function answer(kind: string, label: string) {
  const node = el('div', `words-answer words-${kind}`), body = el('div', 'words-answer-body');
  node.append(el('h4', 'words-answer-label', label), body); return {node, body};
}

/** Instant answers for a selection: its counterpart and glossary terms, the offline dictionaries, and translation
 * memory. Dictionaries and memory are searched with the Tibetan side, so an English selection looks up the Tibetan it
 * is aligned with. The dictionary section also takes a typed query, in Tibetan or Wylie. */
export function selectionAnswers(context: WordsContext) {
  const {state, selection} = context, root = el('div', 'words-answers'); let alive = true;
  const other = selection ? counterpart(state, selection.side, selection.start, selection.end) : '';
  const tibetan = selection ? (selection.side === 'source' ? selection.text : other).trim() : '', english = selection ? (selection.side === 'target' ? selection.text : other).trim() : '';

  const chosen = section('selection', 'Selection'); root.append(chosen.node);
  if (!selection) chosen.node.append(el('p', 'muted words-hint', 'Select words in this passage, on either side, to see their counterpart, glossary terms and dictionary entries here.'));
  else {
    const add = button('Add to glossary', () => context.addTerm(tibetan, english), 'quiet words-add-term'); add.disabled = !tibetan; chosen.heading.append(add);
    const quote = el('blockquote', selection.side === 'source' ? 'selection-preview tibetan' : 'selection-preview', selection.text); if (selection.side === 'source') quote.lang = 'bo';
    const pair = answer('counterpart', selection.side === 'source' ? 'Translation' : 'Tibetan'), text = el('p', 'words-counterpart-text' + (other ? '' : ' muted') + (selection.side === 'target' && other ? ' tibetan' : ''), other || 'Not aligned yet');
    if (selection.side === 'target' && other) text.lang = 'bo'; pair.body.append(text);
    const glossary = answer('glossary', 'Glossary'), terms = matchingTerms(state.terms ?? [], tibetan, english);
    glossary.body.append(...(terms.length ? terms.map(term => termCard(term, true)) : [el('p', 'muted', 'No glossary term matches the selection.')]));
    chosen.node.append(quote, pair.node, glossary.node);
  }

  const dictionaries = section('dictionary', 'Dictionaries'), form = el('form', 'words-lookup');
  const query = input(tibetan, 'Tibetan or Wylie'); query.type = 'search'; query.setAttribute('aria-label', 'Dictionary query');
  const mode = select([{label: 'Headword', value: 'exact'}, {label: 'Part of a headword', value: 'partial'}, {label: 'In a definition', value: 'description'}], 'exact'); mode.setAttribute('aria-label', 'Lookup mode');
  const status = el('p', 'muted dictionary-status'), results = el('div', 'dictionary-results'); status.setAttribute('role', 'status');
  form.append(query, mode); dictionaries.heading.append(button('Manage', context.catalogue, 'quiet words-catalogue')); dictionaries.node.append(form, status, results); root.append(dictionaries.node);
  let serial = 0;
  const lookUp = async (offset = 0, fixed = '') => {
    const ticket = ++serial, text = query.value.trim(); if (!text) { status.textContent = ''; results.replaceChildren(); return; }
    results.setAttribute('aria-busy', 'true'); if (!offset) status.textContent = 'Looking up…';
    // A Padma headword ends with a tsheg, so an exact lookup without one gets a second try.
    const base = text.replace(/[།༎\s]+$/u, ''), candidates = fixed ? [fixed] : mode.value === 'exact' && /[ༀ-࿿]$/u.test(base) ? [base, base.endsWith('་') ? base.slice(0, -1) : base + '་'] : [text];
    let result: DictionaryMatches | null = null, used = candidates[0];
    for (const candidate of candidates) {
      result = await api<DictionaryMatches>('/dictionaries/lookup?' + new URLSearchParams({q: candidate, mode: mode.value, limit: '5', offset: String(offset)}));
      used = candidate; if (!alive || ticket !== serial) return; if (result.entries.length || result.state !== 'no_matches') break;
    }
    results.removeAttribute('aria-busy'); if (!result) return;
    results.querySelector('.words-more')?.remove(); if (!offset) results.replaceChildren();
    status.textContent = result.state === 'no_sources_selected' ? 'No dictionaries are selected.' : result.state === 'resources_missing' ? 'The selected dictionaries are not installed.'
      : `${result.matched.toLocaleString()} matching ${result.matched === 1 ? 'entry' : 'entries'} · query: ${result.normalized_query}`;
    for (const entry of result.entries) results.append(dictionaryEntry(entry));
    if (result.next_offset !== null) { const next = result.next_offset; results.append(button(`More entries · ${result.matched - next} more`, () => lookUp(next, used), 'quiet words-more')); }
  };
  const run = () => void lookUp().catch(error => { if (alive) status.textContent = 'The dictionaries could not be searched.'; report(error); });
  form.onsubmit = event => { event.preventDefault(); run(); }; mode.onchange = run;
  query.onkeydown = event => { if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); run(); } };
  if (tibetan) run(); else if (selection) status.textContent = 'Align this translation to look up its Tibetan, or type a query.';

  const memory = section('memory', 'Translation memory'), found = el('div', 'words-memory-results'); memory.node.append(found); root.append(memory.node);
  if (!tibetan) { found.append(el('p', 'muted', selection ? 'Align this translation to find its Tibetan in earlier work.' : 'Earlier translations of a selection appear here.')); }
  else void (async () => {
    found.append(el('p', 'muted', 'Searching…'));
    const data = await api<{entries: MemoryEntry[]}>('/memory?' + new URLSearchParams({q: tibetan, limit: '6'})); if (!alive) return;
    // This passage's own versions are in History.
    const entries = data.entries.filter(entry => !(entry.translation_edition_id === context.editionId && entry.segment_id === context.segmentId)).slice(0, 3);
    found.replaceChildren(...(entries.length ? [] : [el('p', 'muted', 'Not found in earlier translations.')]));
    for (const entry of entries) {
      const card = el('article', 'words-memory-entry'), source = el('p', 'tibetan words-memory-source', entry.source_text); source.lang = 'bo';
      card.append(el('p', 'words-memory-origin', `${entry.project_title} · ${entry.edition_name} · ${entry.segment_id}`), source, el('p', 'translation-preview words-memory-target', entry.target_text), button('Open origin', () => context.open(entry), 'quiet'));
      found.append(card);
    }
  })().catch(error => { if (alive) found.replaceChildren(el('p', 'muted', 'Translation memory could not be searched.')); report(error); });
  return {node: root, tibetan, english, dispose: () => { alive = false; }};
}

/** The glossary terms that apply to the passage, those meeting the selection first. */
export function passageTerms(terms: Term[], tibetan: string, english: string) {
  const {node} = section('terms', `Terms in this passage · ${terms.length}`);
  if (!terms.length) { node.append(el('p', 'muted', 'No glossary term applies to this passage.')); return node; }
  const matched = new Set(matchingTerms(terms, tibetan, english).map(term => term.entry_id));
  for (const term of [...terms].sort((a, b) => Number(matched.has(b.entry_id)) - Number(matched.has(a.entry_id)))) node.append(termCard(term, matched.has(term.entry_id)));
  return node;
}
