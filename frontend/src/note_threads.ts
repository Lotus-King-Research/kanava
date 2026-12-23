import {api, button, el, emptyState, input, operation, report, select} from './client';
import {passageLabel} from './labels';
import {motion} from './motion';
import {iconButton} from './navigation_icons';
import {PairDisclosure} from './surface_motion';
import {ThreadComposer, type ComposeHost} from './thread_composer';
import {noteTypes, type Note, type NoteTools} from './editorial';
import {ThreadView, noteThread, type Place, type ThreadNote, type ThreadOwner} from './thread_view';

export {closeReasonDialog, postHistory, type ThreadNote} from './thread_view';

interface Page {
  entries: ThreadNote[];
  total: number;
  next_before: number | null;
}
interface Comments {
  thread: ThreadNote;
  entries: ThreadNote[];
  next_after: number | null;
}
export interface ThreadHost extends Omit<ComposeHost, 'posted'> {
  allNotes: () => Promise<void>;
  navigate: (note: Note) => Promise<void>;
  references: () => Promise<void>;
  notes: NoteTools;
  currentPassage?: () => void | Promise<void>;
}
/** A note's state as every surface names it: Open, Resolved or Closed. */
const stateNames: Record<string, string> = {open: 'Open', completed: 'Resolved', closed: 'Closed'};

/** Marks the characters [start, end) of a node's text, across the spans its formatting splits it into. */
function markRange(node: HTMLElement, start: number, end: number) {
  const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT),
    parts: [Text, number, number][] = [];
  let offset = 0;
  for (let text = walker.nextNode() as Text | null; text; text = walker.nextNode() as Text | null) {
    const length = Array.from(text.data).length,
      from = Math.max(start - offset, 0),
      to = Math.min(end - offset, length);
    if (from < to) parts.push([text, from, to]);
    offset += length;
  }
  for (const [text, from, to] of parts) {
    const chars = Array.from(text.data);
    text.data = chars.slice(0, from).join('');
    text.after(
      el('mark', '', chars.slice(from, to).join('')),
      document.createTextNode(chars.slice(to).join(''))
    );
  }
}
export interface FoundText {
  annotation_id: string;
  field: string;
  start: number;
  end: number;
  text_sha256: string;
}

/** Notes: every note of the project, on its passages and on the whole project, as the same threads a passage's Review
 * tab shows, with the same composer. A thread on a passage links to it. Search, filters and pages are the list's own. */
export class ThreadPane implements ThreadOwner {
  readonly seenAt = '';
  readonly openedAt = new Date().toISOString();
  private list = el('div', 'thread-list conv-threads');
  private summary = el('span', 'thread-summary muted');
  private paging = el('div', 'thread-paging');
  private search = input('', 'Search notes and replies…');
  private status = select(
    ['all', 'open', 'completed', 'closed'].map(value => ({
      value,
      label: value === 'all' ? 'All states' : stateNames[value]
    })),
    'all'
  );
  private scope = select(
    [
      {value: 'all', label: 'All project notes'},
      {value: 'project', label: 'Project-wide only'}
    ],
    'all'
  );
  private kind = select(
    [
      {value: 'all', label: 'Every kind'},
      ...(['editorial', 'research', 'pedurma'] as const).map(value => ({value, label: noteTypes[value]}))
    ],
    'all'
  );
  private views = new Map<string, ThreadView>();
  private notes = new Map<string, ThreadNote>();
  private comments = new Map<string, {key: string; entries: ThreadNote[]; nextAfter: number | null}>();
  private ticket = 0;
  private timer = 0;
  private debounce = 0;
  private alive = true;
  private filters = new PairDisclosure('note-filters-' + operation());
  private help = new PairDisclosure('note-help-' + operation());
  private loading = false;
  private next: number | null = null;
  private pressed = () => {};
  private composer: ThreadComposer;
  constructor(
    readonly root: HTMLElement,
    readonly host: ThreadHost
  ) {
    this.composer = new ThreadComposer({
      ...host,
      voice: !host.sourceAnchor,
      posted: () => this.refresh(),
      details: (type, body) => host.notes.edit(undefined, undefined, {type, body})
    });
    this.composer.root.classList.add('conv-start');
  }
  async mount() {
    this.root.classList.add('thread-pane', 'conversation');
    this.root.dataset.segment = String(this.host.segmentId ?? 'project');
    const top = el('div', 'thread-pane-rail'),
      context = el(
        'span',
        'thread-context',
        this.host.segmentId === null ? 'Project notes' : passageLabel(this.host.segmentId)
      ),
      actions = el('div', 'thread-pane-actions');
    actions.role = 'group';
    actions.setAttribute('aria-label', 'Notes navigation');
    const filter = iconButton('filter', 'Filter notes', async () => {
      if (this.filters.open && this.filters.node.contains(document.activeElement))
        filter.focus({preventScroll: true});
      filter.setAttribute('aria-expanded', String(!this.filters.open));
      await this.filters.set(!this.filters.open);
      if (this.filters.open) this.search.focus({preventScroll: true});
    });
    filter.setAttribute('aria-controls', this.filters.node.id);
    filter.setAttribute('aria-expanded', 'false');
    const info = iconButton('info', 'About notes', () => {
      info.setAttribute('aria-expanded', String(!this.help.open));
      return this.help.set(!this.help.open);
    });
    info.setAttribute('aria-controls', this.help.node.id);
    info.setAttribute('aria-expanded', 'false');
    // The sources notes cite, the project's bibliography and witnesses, are in References: beside the notes' own tools
    // (cohesion C12), as the Review tab has it beside its own.
    if (this.host.segmentId === null)
      actions.append(button('References', () => this.host.references(), 'quiet thread-references'));
    actions.append(filter, info);
    top.append(context, actions);
    this.search.type = 'search';
    this.search.setAttribute('aria-label', 'Search notes');
    this.status.setAttribute('aria-label', 'Note status filter');
    this.scope.setAttribute('aria-label', 'Show notes for');
    this.kind.setAttribute('aria-label', 'Note kind filter');
    this.filters.content.append(this.search, this.status, this.kind);
    if (this.host.segmentId === null) this.filters.content.append(this.scope);
    this.help.content.append(
      el(
        'p',
        '',
        "Notes lists the project's notes on every passage and on the whole project: editorial comments, research references and Pedurma apparatus. A note on a passage is the same note its Review tab shows."
      ),
      el(
        'p',
        '',
        'A new note is for no one until you send it to the translator, which replies to the note and saves any change as a draft.'
      ),
      el(
        'p',
        '',
        'Resolve a note when it is settled, or close it with a reason. Reopen it to take it up again.'
      )
    );
    this.summary.role = 'status';
    this.root.replaceChildren(
      top,
      this.help.node,
      this.filters.node,
      this.composer.root,
      this.summary,
      this.list,
      this.paging
    );
    this.pressed = () => filter.setAttribute('aria-pressed', String(this.filtered()));
    const changed = () => {
      this.pressed();
      this.ticket++;
      clearTimeout(this.debounce);
      this.list.inert = true;
      this.debounce = window.setTimeout(() => void this.refresh().catch(report), 180);
    };
    this.search.oninput = event => {
      if (!(event as InputEvent).isComposing) changed();
    };
    this.search.addEventListener('compositionend', changed);
    this.status.onchange = this.scope.onchange = this.kind.onchange = changed;
    await this.refresh();
    this.poll();
  }
  private poll() {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(async () => {
      if (!this.alive || !this.root.isConnected || this.root.closest('[hidden]')) return;
      try {
        if (!this.loading) await this.load(0, false);
      } catch {
        /* Keep current threads and drafts during a transient failure. */
      }
      this.poll();
    }, 1800);
  }
  async refresh() {
    await this.load(0, true);
  }
  async refreshNotes() {
    await this.load(0, false);
  }
  private async loadComments(note: ThreadNote) {
    const key = JSON.stringify([note.entity_version, note.reply_count, note.activity]);
    const cached = this.comments.get(note.annotation_id);
    if (cached?.key === key) return cached;
    if (!note.reply_count) return {key, entries: [], nextAfter: null};
    const entries: ThreadNote[] = [];
    let after = 0,
      next: number | null = null;
    do {
      const page = await api<Comments>(
        `/projects/${this.host.projectId}/threads/${note.annotation_id}/comments?after=${after}`
      );
      entries.push(...page.entries);
      next = page.next_after;
      after = next ?? 0;
    } while (after && entries.length < 200);
    return {key, entries, nextAfter: next};
  }
  private places(note: ThreadNote): Place[] {
    if (note.segment_id === null) return [];
    return [note.segment_id, ...(note.additional_segments ?? [])].map(segment => ({
      label: passageLabel(segment),
      title: note.edition_name ?? 'Open the passage',
      open: () => this.host.navigate({...note, segment_id: segment})
    }));
  }
  private thread(note: ThreadNote) {
    return noteThread(note, {
      comments: this.comments.get(note.annotation_id)?.entries ?? [],
      more: this.hasMoreComments(note.annotation_id),
      places: this.places(note)
    });
  }
  private async load(before = 0, reset = false) {
    const ticket = ++this.ticket;
    this.loading = true;
    const params = new URLSearchParams({
      edition_id: this.host.editionId,
      scope: this.host.segmentId === null ? this.scope.value : 'pair',
      state: this.status.value,
      query: this.search.value
    });
    if (this.kind.value !== 'all') params.set('type', this.kind.value);
    if (this.host.segmentId !== null) params.set('segment_id', String(this.host.segmentId));
    const wanted = before || reset ? 20 : Math.max(20, this.views.size);
    try {
      let cursor = before,
        page: Page;
      const entries: ThreadNote[] = [];
      do {
        params.set('before', String(cursor));
        page = await api<Page>(`/projects/${this.host.projectId}/threads?${params}`);
        if (ticket !== this.ticket || !this.alive || !this.root.isConnected) return;
        entries.push(...page.entries);
        cursor = page.next_before ?? 0;
      } while (cursor && entries.length < wanted);
      const comments = await Promise.all(entries.map(note => this.loadComments(note)));
      if (ticket !== this.ticket || !this.alive || !this.root.isConnected) return;
      entries.forEach((note, index) => {
        this.notes.set(note.annotation_id, note);
        this.comments.set(note.annotation_id, comments[index]);
      });
      if (!before) {
        const keep = new Set(entries.map(note => note.annotation_id));
        for (const [id, view] of this.views)
          if (!keep.has(id) && !(!reset && view.root.contains(document.activeElement))) {
            view.dispose();
            this.views.delete(id);
            this.notes.delete(id);
          }
      }
      for (const note of entries) {
        let view = this.views.get(note.annotation_id);
        if (!view) {
          view = new ThreadView(this, this.thread(note));
          this.views.set(note.annotation_id, view);
          view.root.dataset.note = note.annotation_id;
          this.list.append(view.root);
          view.root.animate(
            {opacity: [0, 1], transform: ['translateY(3px)', 'translateY(0)']},
            motion('fast')
          );
        } else view.update(this.thread(note));
      }
      // Reorder only when necessary: untouched reply composers keep native focus.
      if (!before) {
        let previous: HTMLElement | null = null;
        for (const note of entries) {
          const node = this.views.get(note.annotation_id)!.root;
          if (previous ? previous.nextElementSibling !== node : this.list.firstElementChild !== node) {
            if (previous) previous.after(node);
            else this.list.prepend(node);
          }
          previous = node;
        }
      }
      this.list.querySelector('.thread-empty')?.remove();
      // An empty list says why it is empty, once (cohesion C12): with a filter on, that nothing matches it; else that there
      // are none yet, with the composer's action.
      const none = !page.total && !this.views.size;
      if (none) {
        const empty = this.filtered()
          ? emptyState('No notes match this view.')
          : emptyState(
              this.host.segmentId === null
                ? 'No notes on this project yet.'
                : 'No notes on this passage yet.',
              button('Write a note', () => this.composer.focus())
            );
        empty.classList.add('thread-empty');
        this.list.append(empty);
      }
      this.summary.textContent = none ? '' : `${page.total} ${page.total === 1 ? 'note' : 'notes'}`;
      this.paging.replaceChildren();
      this.next = page.next_before;
      if (page.next_before !== null)
        this.paging.append(button('More notes', () => this.load(page.next_before!, false), 'quiet'));
      document.dispatchEvent(new Event('kanava:note-counts-refresh'));
    } finally {
      if (ticket === this.ticket) {
        this.loading = false;
        this.list.inert = false;
      }
    }
  }
  private filtered() {
    return (
      !!this.search.value ||
      this.status.value !== 'all' ||
      this.scope.value !== 'all' ||
      this.kind.value !== 'all'
    );
  }

  /* What a thread asks of its list: the same operations as a passage's Review tab. */
  findNote(rootId: string, id: string) {
    if (rootId === id) return this.notes.get(id);
    return this.comments.get(rootId)?.entries.find(note => note.annotation_id === id);
  }
  hasMoreComments(id: string) {
    return this.comments.get(id)?.nextAfter != null;
  }
  async loadMoreComments(id: string) {
    const current = this.comments.get(id),
      note = this.notes.get(id);
    if (!current || current.nextAfter === null || !note) return;
    const page = await api<Comments>(
      `/projects/${this.host.projectId}/threads/${id}/comments?after=${current.nextAfter}`
    );
    if (!this.alive || this.comments.get(id) !== current) return;
    this.comments.set(id, {
      ...current,
      entries: [...current.entries, ...page.entries],
      nextAfter: page.next_after
    });
    this.views.get(id)?.update(this.thread(note));
  }
  async changeNote(stale: Note, patch: Record<string, unknown>, expectedRevision?: number) {
    const note = this.notes.get(stale.annotation_id) ?? stale;
    let changed = false;
    try {
      await this.host.prepare?.();
      await api(`/projects/${this.host.projectId}/threads/${note.annotation_id}`, 'PATCH', {
        operation_id: operation(),
        edition_id: note.translation_edition_id ?? this.host.editionId,
        expected_revision: expectedRevision ?? note.entity_version,
        ...patch
      });
      document.dispatchEvent(new Event('kanava:notes-changed'));
      changed = true;
    } catch (error) {
      report(error);
    }
    await this.refreshNotes();
    return changed;
  }
  async retryNote(stale: Note) {
    const note = this.notes.get(stale.annotation_id) ?? stale;
    try {
      await api(`/projects/${this.host.projectId}/threads/${note.annotation_id}/retry`, 'POST', {
        operation_id: operation(),
        edition_id: note.translation_edition_id ?? this.host.editionId,
        expected_revision: note.entity_version
      });
    } catch (error) {
      report(error);
    }
    await this.refreshNotes();
  }
  async pauseTask(job: string) {
    try {
      await api(`/jobs/${job}/control`, 'POST', {action: 'pause'});
    } catch (error) {
      report(error);
    }
    await this.refreshNotes();
  }

  /** Brings a note into view, as when search found it, and marks the words search matched: filters clear and pages load until it is there. */
  async reveal(id: string, found?: FoundText) {
    let view = this.views.get(id);
    if (!view && this.filtered()) {
      this.search.value = '';
      this.status.value = this.scope.value = this.kind.value = 'all';
      this.pressed();
      await this.refresh();
      view = this.views.get(id);
    }
    for (let pages = 0; !view && this.next !== null && pages < 50; pages++) {
      await this.load(this.next, false);
      view = this.views.get(id);
    }
    if (!view) throw new Error('This note is no longer in Notes. Search again.');
    view.root.scrollIntoView({block: 'center'});
    view.root.dataset.found = 'true';
    if (!found) return;
    const node = view.field(found.annotation_id, found.field);
    if (!node) throw new Error('The matched note text is no longer shown. Search again.');
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(node.textContent ?? ''));
    if (
      [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2, '0')).join('') !==
      found.text_sha256
    )
      throw new Error('The note changed after search. Search again.');
    markRange(node, found.start, found.end);
    node.querySelector('mark')?.scrollIntoView({block: 'center'});
  }
  dispose() {
    this.alive = false;
    this.ticket++;
    clearTimeout(this.timer);
    clearTimeout(this.debounce);
    this.filters.dispose();
    this.help.dispose();
    for (const view of this.views.values()) view.dispose();
  }
}
