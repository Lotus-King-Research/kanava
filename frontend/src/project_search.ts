import {api, button, el, input} from './client';
import {count} from './labels';
import {chips, scopes} from './find_bar';
export interface ProjectMatch {
  project_id: string;
  kind: 'source' | 'target' | 'annotations';
  side: string;
  doc_key: string;
  record_id: string;
  record_ref: string;
  text_sha256: string;
  text_version_id: string | null;
  source_edition_id?: string;
  translation_edition_id: string | null;
  segment_id: number | null;
  revision?: number;
  draft_sequence?: number | null;
  annotation_id?: string;
  annotation_revision?: number;
  field?: string;
  start: number;
  end: number;
  matched_text: string;
  preview: string;
  preview_start: number;
  text_length?: number;
  edition_name?: string;
  source_name?: string;
}
interface Results {
  entries: ProjectMatch[];
  matching_documents: number;
  generation: number;
  next: {after_key: string; after_start: number} | null;
}
export interface ProjectQuery {
  query: string;
  scope: string;
}

/** Where a match is: its kind, then its edition, source or note field, then its Passage (a note's own text is the note). */
export function matchPlace(match: ProjectMatch) {
  const kind =
    ({source: 'Tibetan', target: 'Translation', annotations: 'Note'} as Record<string, string>)[match.kind] ??
    match.kind;
  const field =
    match.field && match.field !== 'body'
      ? ((
          {
            raw_apparatus: 'Apparatus',
            anchor_text: 'Anchor',
            lemma: 'Lemma',
            original_marker: 'Marker',
            tags: 'Tags',
            variants: 'Variant readings',
            reference: 'Reference'
          } as Record<string, string>
        )[match.field] ?? match.field)
      : '';
  const owner = match.edition_name ?? match.source_name ?? field;
  if (match.kind === 'annotations' && !match.segment_id && !owner) return 'Project note';
  return [kind, owner, match.segment_id ? 'Passage ' + match.segment_id : ''].filter(Boolean).join(' · ');
}
const gap = /[\s་།]/u;
/** A match's excerpt in three parts, cut at a word or syllable; an ellipsis says the text goes on (cohesion C20). */
export function excerptParts(match: ProjectMatch) {
  const chars = Array.from(match.preview),
    start = Math.max(0, match.start - match.preview_start),
    end = Math.max(start, match.end - match.preview_start);
  const cutStart = match.preview_start > 0,
    cutEnd = match.text_length !== undefined && match.preview_start + chars.length < match.text_length;
  let from = 0,
    to = chars.length;
  if (cutStart) {
    const at = chars.slice(0, start).findIndex(c => gap.test(c));
    from = at >= 0 ? at + 1 : start;
  }
  if (cutEnd) {
    let at = -1;
    for (let i = chars.length - 1; i >= end && at < 0; i--) if (gap.test(chars[i])) at = i;
    to = at < 0 ? end : /\s/u.test(chars[at]) ? at : at + 1;
  }
  return {
    before: (cutStart ? '…' : '') + chars.slice(from, start).join('').trimStart(),
    matched: chars.slice(start, end).join(''),
    after: chars.slice(end, to).join('').trimEnd() + (cutEnd ? '…' : '')
  };
}
/** A match's excerpt as one line, as ⌘K lists it. */
export function excerptLine(match: ProjectMatch) {
  const {before, matched, after} = excerptParts(match);
  return before + matched + after;
}
/** A match's excerpt with the matched words marked. */
export function matchExcerpt(match: ProjectMatch, className: string) {
  const excerpt = el('div', className + (match.kind === 'source' ? ' tibetan' : '')),
    {before, matched, after} = excerptParts(match);
  excerpt.append(document.createTextNode(before), el('mark', '', matched), document.createTextNode(after));
  if (match.kind === 'source') excerpt.lang = 'bo';
  return excerpt;
}

/** Search the whole project (⌘⇧F): a place over the text that searches every edition, retained Tibetan text and note,
 * English in any case and Tibetan exactly (#404), with the same scopes as find in the text. Results answer as you type;
 * choosing one goes to it. */
export class ProjectSearch {
  readonly field = input('', 'Tibetan, translation or note text…');
  private readonly results = el('div', 'project-search-results');
  private readonly navigation = el('div', 'panel-actions');
  private readonly status = el('p', 'muted project-search-status');
  private readonly choice;
  private flight = 0;
  private timer = 0;
  private alive = true;
  /** The passages and notes matched on the pages read so far, from the first: a passage once, whether its Tibetan or any
   * edition's translation matched (#421). */
  private seen = {passages: new Set<string>(), notes: new Set<string>()};
  constructor(
    private projectId: string,
    private state: ProjectQuery,
    private navigate: (match: ProjectMatch) => Promise<void>,
    private change: (state: ProjectQuery) => void
  ) {
    if (!scopes.some(([value]) => value === state.scope)) this.state = {...state, scope: 'all'};
    this.choice = chips('Search in', scopes, this.state.scope, scope => {
      this.state = {...this.state, scope};
      this.change(this.state);
      void this.search().catch(() => {});
    });
  }
  mount(root: HTMLElement) {
    const form = el('div', 'project-search'),
      row = el('div', 'find-row');
    this.field.type = 'search';
    this.field.autocomplete = 'off';
    this.field.spellcheck = false;
    this.field.className = 'find-field';
    this.field.value = this.state.query;
    this.field.setAttribute('aria-label', 'Search the whole project');
    this.results.setAttribute('role', 'list');
    this.results.setAttribute('aria-label', 'Matches');
    this.status.setAttribute('role', 'status');
    row.append(this.field, this.choice.group);
    form.append(
      row,
      el(
        'p',
        'muted project-search-hint',
        'Matches English in any case and Tibetan exactly, tsheg included, in every edition, earlier Tibetan text and note.'
      ),
      this.status,
      this.results,
      this.navigation
    );
    root.append(form);
    const typed = () => {
      clearTimeout(this.timer);
      this.timer = window.setTimeout(() => void this.search().catch(() => {}), 350);
    };
    this.field.addEventListener('input', event => {
      if (!(event as InputEvent).isComposing) typed();
    });
    this.field.addEventListener('compositionend', typed);
    this.field.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        void this.search().catch(() => {});
      }
      if (event.key === 'ArrowDown') {
        const first = this.results.querySelector<HTMLElement>('button');
        if (first) {
          event.preventDefault();
          first.focus();
        }
      }
    });
    // ↓ moves into the results and ↑ / ↓ between them; ↑ from the first goes back to the field.
    this.results.addEventListener('keydown', event => {
      const items = [...this.results.querySelectorAll<HTMLElement>('button')],
        at = items.indexOf(document.activeElement as HTMLElement);
      if (at < 0 || !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      if (event.key === 'ArrowUp' && at === 0) this.field.focus();
      else items[Math.min(items.length - 1, Math.max(0, at + (event.key === 'ArrowDown' ? 1 : -1)))].focus();
    });
    this.field.focus({preventScroll: true});
    this.field.select();
    return this.search();
  }
  /** Shows words and a scope chosen elsewhere, such as Search the whole project from ⌘K while this place is open. */
  show(state: ProjectQuery) {
    this.state = {...state, scope: scopes.some(([value]) => value === state.scope) ? state.scope : 'all'};
    this.field.value = this.state.query;
    this.choice.set(this.state.scope);
    this.field.focus({preventScroll: true});
    return this.search();
  }
  dispose() {
    if (this.field.value !== this.state.query) {
      this.state = {...this.state, query: this.field.value};
      this.change(this.state);
    }
    this.alive = false;
    clearTimeout(this.timer);
    this.flight++;
  }
  private async search(cursor?: Results['next'], generation?: number) {
    const ticket = ++this.flight,
      query = this.field.value;
    clearTimeout(this.timer);
    if (query !== this.state.query) {
      this.state = {...this.state, query};
      this.change(this.state);
    }
    if (!query) {
      this.results.replaceChildren();
      this.navigation.replaceChildren();
      this.status.textContent = '';
      return;
    }
    const params = new URLSearchParams({query, scope: this.state.scope});
    if (cursor) {
      params.set('after_key', cursor.after_key);
      params.set('after_start', String(cursor.after_start));
      params.set('generation', String(generation));
    }
    this.status.textContent = 'Searching…';
    try {
      const page = await api<Results>(`/projects/${this.projectId}/search?${params}`);
      if (ticket !== this.flight || !this.alive) return;
      this.results.replaceChildren();
      this.navigation.replaceChildren();
      // In the app's words (cohesion C20), each passage once (#421): its Tibetan and every edition's translation are one
      // passage; a note is a note. Until the last page is read the count is of the pages read, and says so.
      if (!cursor) this.seen = {passages: new Set(), notes: new Set()};
      for (const match of page.entries) {
        if (match.kind === 'annotations') this.seen.notes.add(match.annotation_id ?? match.doc_key);
        else
          this.seen.passages.add(
            match.segment_id !== null ? `${match.text_version_id}:${match.segment_id}` : match.doc_key
          );
      }
      const found = [
        this.seen.passages.size && count(this.seen.passages.size, 'passage'),
        this.seen.notes.size && count(this.seen.notes.size, 'note')
      ].filter(Boolean);
      const one = this.seen.passages.size + this.seen.notes.size === 1;
      this.status.textContent = found.length
        ? `${page.next ? 'At least ' : ''}${found.join(' and ')} ${one ? 'matches' : 'match'}`
        : '';
      const repeated = new Map<string, number>();
      for (const match of page.entries) repeated.set(match.doc_key, (repeated.get(match.doc_key) ?? 0) + 1);
      const nth = new Map<string, number>();
      for (const match of page.entries) {
        // Each result is a list item holding its button, named by where it is and what it says; a text matching more than
        // once on the page says which match.
        const item = el('div', 'project-search-result'),
          card = button('', () => this.navigate(match), 'completion-search-hit');
        item.setAttribute('role', 'listitem');
        card.append(el('small', 'muted', matchPlace(match)), matchExcerpt(match, 'completion-prose'));
        const which = (nth.get(match.doc_key) ?? 0) + 1;
        nth.set(match.doc_key, which);
        card.setAttribute(
          'aria-label',
          `${matchPlace(match)}${repeated.get(match.doc_key)! > 1 ? ` · match ${which}` : ''}: ${excerptLine(match)}`
        );
        item.append(card);
        this.results.append(item);
      }
      if (!page.entries.length)
        this.results.append(
          el(
            'p',
            'muted project-search-empty',
            `No matches for “${query}”. English is matched in any case and Tibetan exactly, tsheg included.`
          )
        );
      if (cursor) this.navigation.append(button('First search page', () => this.search(), 'quiet'));
      if (page.next)
        this.navigation.append(
          button('More search matches', () => this.search(page.next, page.generation), 'quiet')
        );
    } catch (error) {
      if (ticket === this.flight)
        this.status.textContent = error instanceof Error ? error.message : 'Search did not complete.';
      throw error;
    }
  }
}
