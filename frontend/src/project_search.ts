import {api, button, el, input} from './client';
import {chips, scopes} from './find_bar';
export interface ProjectMatch {
  project_id: string; kind: 'source' | 'target' | 'annotations'; side: string;
  doc_key: string; record_id: string; record_ref: string; text_sha256: string;
  text_version_id: string | null; source_edition_id?: string; translation_edition_id: string | null;
  segment_id: number | null; revision?: number; draft_sequence?: number | null;
  annotation_id?: string; annotation_revision?: number; field?: string;
  start: number; end: number; matched_text: string; preview: string; preview_start: number;
  edition_name?: string; source_name?: string;
}
interface Results {entries: ProjectMatch[]; matching_documents: number; generation: number; next: {after_key: string; after_start: number} | null}
export interface ProjectQuery {query: string; scope: string}

/** Where a match is: its kind, then its edition, source or note field, then its passage. */
export function matchPlace(match: ProjectMatch) {
  const kind = ({source: 'Tibetan', target: 'Translation', annotations: 'Note'} as Record<string, string>)[match.kind] ?? match.kind;
  const field = match.field && ({body: 'Note', raw_apparatus: 'Apparatus', anchor_text: 'Anchor', lemma: 'Lemma', original_marker: 'Marker', tags: 'Tags', variants: 'Variant readings', reference: 'Reference'} as Record<string, string>)[match.field];
  return `${kind} · ${match.edition_name ?? match.source_name ?? field ?? match.field ?? 'Project note'}${match.segment_id ? ' · passage ' + match.segment_id : ''}`;
}
/** A match's excerpt with the matched words marked. */
export function matchExcerpt(match: ProjectMatch, className: string) {
  const excerpt = el('div', className + (match.kind === 'source' ? ' tibetan' : ''));
  const chars = Array.from(match.preview), start = match.start - match.preview_start, end = match.end - match.preview_start;
  excerpt.append(document.createTextNode(chars.slice(0, start).join('')), el('mark', '', chars.slice(start, end).join('')), document.createTextNode(chars.slice(end).join('')));
  if (match.kind === 'source') excerpt.lang = 'bo';
  return excerpt;
}

/** Search the whole project (⌘⇧F): a place over the text that searches every edition, retained Tibetan text and note
 * for exact text, with the same scopes as find in the text. Results answer as you type; choosing one goes to it. */
export class ProjectSearch {
  readonly field = input('', 'Tibetan, translation or note text…');
  private readonly results = el('div', 'project-search-results'); private readonly navigation = el('div', 'panel-actions'); private readonly status = el('p', 'muted project-search-status');
  private readonly choice; private flight = 0; private timer = 0; private alive = true;
  constructor(private projectId: string, private state: ProjectQuery, private navigate: (match: ProjectMatch) => Promise<void>, private change: (state: ProjectQuery) => void) {
    if (!scopes.some(([value]) => value === state.scope)) this.state = {...state, scope: 'all'};
    this.choice = chips('Search in', scopes, this.state.scope, scope => {this.state = {...this.state, scope}; this.change(this.state); void this.search().catch(() => {});});
  }
  mount(root: HTMLElement) {
    const form = el('div', 'project-search'), row = el('div', 'find-row');
    this.field.type = 'search'; this.field.autocomplete = 'off'; this.field.spellcheck = false; this.field.className = 'find-field'; this.field.value = this.state.query;
    this.field.setAttribute('aria-label', 'Search the whole project');
    this.results.setAttribute('role', 'list'); this.results.setAttribute('aria-label', 'Matches'); this.status.setAttribute('role', 'status');
    row.append(this.field, this.choice.group);
    form.append(row, el('p', 'muted project-search-hint', 'Matches exact text, including case and tsheg, in every edition, earlier Tibetan text and note.'), this.status, this.results, this.navigation);
    root.append(form);
    const typed = () => {clearTimeout(this.timer); this.timer = window.setTimeout(() => void this.search().catch(() => {}), 350);};
    this.field.addEventListener('input', event => {if (!(event as InputEvent).isComposing) typed();});
    this.field.addEventListener('compositionend', typed);
    this.field.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Enter') {event.preventDefault(); void this.search().catch(() => {});}
      if (event.key === 'ArrowDown') {const first = this.results.querySelector<HTMLElement>('button'); if (first) {event.preventDefault(); first.focus();}}
    });
    // ↓ moves into the results and ↑ / ↓ between them; ↑ from the first goes back to the field.
    this.results.addEventListener('keydown', event => {
      const items = [...this.results.querySelectorAll<HTMLElement>('button')], at = items.indexOf(document.activeElement as HTMLElement);
      if (at < 0 || !['ArrowDown', 'ArrowUp'].includes(event.key)) return; event.preventDefault();
      if (event.key === 'ArrowUp' && at === 0) this.field.focus(); else items[Math.min(items.length - 1, Math.max(0, at + (event.key === 'ArrowDown' ? 1 : -1)))].focus();
    });
    this.field.focus({preventScroll: true}); this.field.select();
    return this.search();
  }
  /** Shows words and a scope chosen elsewhere, such as Search the whole project from ⌘K while this place is open. */
  show(state: ProjectQuery) {
    this.state = {...state, scope: scopes.some(([value]) => value === state.scope) ? state.scope : 'all'}; this.field.value = this.state.query; this.choice.set(this.state.scope);
    this.field.focus({preventScroll: true}); return this.search();
  }
  dispose() {
    if (this.field.value !== this.state.query) {this.state = {...this.state, query: this.field.value}; this.change(this.state);}
    this.alive = false; clearTimeout(this.timer); this.flight++;
  }
  private async search(cursor?: Results['next'], generation?: number) {
    const ticket = ++this.flight, query = this.field.value; clearTimeout(this.timer);
    if (query !== this.state.query) {this.state = {...this.state, query}; this.change(this.state);}
    if (!query) {this.results.replaceChildren(); this.navigation.replaceChildren(); this.status.textContent = ''; return;}
    const params = new URLSearchParams({query, scope: this.state.scope});
    if (cursor) {params.set('after_key', cursor.after_key); params.set('after_start', String(cursor.after_start)); params.set('generation', String(generation));}
    this.status.textContent = 'Searching…';
    try {
      const page = await api<Results>(`/projects/${this.projectId}/search?${params}`);
      if (ticket !== this.flight || !this.alive) return;
      this.results.replaceChildren(); this.navigation.replaceChildren();
      this.status.textContent = `${page.matching_documents} matching text ${page.matching_documents === 1 ? 'record' : 'records'}`;
      for (const match of page.entries) {
        // Each result is a list item holding its button.
        const item = el('div', 'project-search-result'), card = button('', () => this.navigate(match), 'completion-search-hit'); item.setAttribute('role', 'listitem');
        card.append(el('small', 'muted', matchPlace(match)), matchExcerpt(match, 'completion-prose'));
        card.setAttribute('aria-label', `${match.kind} match at ${match.start}${match.segment_id ? ' in passage ' + match.segment_id : ''}`); item.append(card); this.results.append(item);
      }
      if (!page.entries.length) this.results.append(el('p', 'muted project-search-empty', `No matches for “${query}”. Check spelling and tsheg.`));
      if (cursor) this.navigation.append(button('First search page', () => this.search(), 'quiet'));
      if (page.next) this.navigation.append(button('More search matches', () => this.search(page.next, page.generation), 'quiet'));
    } catch (error) {if (ticket === this.flight) this.status.textContent = error instanceof Error ? error.message : 'Search did not complete.'; throw error;}
  }
}
