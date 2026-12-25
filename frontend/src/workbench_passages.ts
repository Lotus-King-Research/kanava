import {recoveryStorage} from './account';
import {api, ApiError, clientId, notify, notifyAction, notifyUndo, operation, report} from './client';
import {moveDrafts, pendingDrafts} from './drafts';
import {lastStep, moveHistory, type PassageStep, type Renumbering} from './edit_history';
import type {Workbench} from './main';
import {pairTool, toolReason} from './pair_controls';
import {SplitMarker, SplitPicker} from './passage_split';
import type {TextStatus} from './processing_status';
import {splitPlace, splitPlaces} from './split_places';
import {capture, extractMarks, readText, restoreSelection, textOffset} from './text';
import type {Edition, ProjectDetail, SegmentState} from './types';
import {type ReadingPosition, readIndexForOpening, type ViewWindow} from './viewport';
import {moveRecordings} from './voice_notes';

/** What the library answers to a split, a merge or an undo (passage_changes.py). */
interface Changed {
  kind: 'split' | 'merge' | 'undo';
  undid: 'split' | 'merge' | null;
  translation_edition_id: string;
  segment_ids: number[];
  earlier_segment_ids: number[];
}
interface Successor {
  translation_edition_id: string;
  segment_id: number | null;
  offset: number | null;
  same: boolean;
  changes: Renumbering[];
}
type Way = 'do' | 'undo' | 'redo';
interface Move extends Renumbering {
  way: Way;
  step: PassageStep | null;
}
/** The part of a passage's Tibetan that is selected. */
export interface ChosenPart {
  id: number;
  node: HTMLElement;
  start: number;
  end: number;
}
const wide = (numbers: number[]) =>
  numbers.length === 1
    ? `passage ${numbers[0]}`
    : numbers.length === 2
      ? `passages ${numbers[0]} and ${numbers[1]}`
      : `passages ${numbers[0]}–${numbers[numbers.length - 1]}`;
const cap = (text: string) => text[0].toUpperCase() + text.slice(1);
/** A passage's number after a change. One that was itself split or merged is the first of what it became. */
const renumber = (id: number, {before, after}: Renumbering) =>
  id < before[0] ? id : id > before[before.length - 1] ? id + after.length - before.length : after[0];
const typed = (node: Element | null) => !!node?.closest('input, textarea, select, [contenteditable="true"]');

/** Splitting and merging passages in Translate, and undoing either: one press on the text you are reading, with the
 * result in the same place. The rules are the library's (passage_changes.py); each change makes a new edition that
 * takes the open one's place, and this moves the page, its undo history and unsent work there. Its methods join the
 * Workbench class (main.ts), which holds the state they share; it is never made on its own. */
export class WorkbenchPassages {
  /** Whether passages can be split and merged now; otherwise why not. */
  passageChangeBar(this: Workbench): string {
    const project = this.project,
      edition = this.edition;
    if (!project || !edition || this.view !== 'editor') return 'Open Translate first';
    if (project.project.archived || edition.archived) return 'Restore the project first';
    const source = project.source_editions.find(item => item.source_edition_id === edition.source_edition_id);
    return !source ||
      source.archived ||
      source.source_edition_id !== project.project.selected_source_edition_id ||
      source.active_text_version_id !== edition.text_version_id
      ? 'Only passages of the Tibetan now in use can be split or merged'
      : '';
  }
  canChangePassages(this: Workbench) {
    return (
      !this.publishing && !this.fullscreen && !this.top.inert && !this.changing && !this.passageChangeBar()
    );
  }
  splitBar(this: Workbench, id: number): string {
    const segment = this.sessions.get(id)?.row.segment;
    return (
      this.passageChangeBar() ||
      (segment?.source_content
        ? 'This passage keeps the layout of the original'
        : segment && !splitPlaces(segment.source_text).length
          ? 'Too short to split'
          : '')
    );
  }
  mergeBar(this: Workbench, first: number): string {
    const fixed = (id: number) =>
      !!this.sessions.get(id)?.row.segment.source_content || !!this.viewport?.fixedBoundaries(id);
    return (
      this.passageChangeBar() ||
      (first < 1
        ? 'This is the first passage'
        : this.viewport && first >= this.viewport.total
          ? 'This is the last passage'
          : fixed(first) || fixed(first + 1)
            ? 'A passage that keeps the layout of the original can’t be merged'
            : '')
    );
  }
  /** Split and Merge among a passage's tools. */
  changeTools(this: Workbench, id: number) {
    const tool = (
      kind: 'split' | 'merge',
      label: string,
      key: string,
      reason: () => string,
      act: () => unknown
    ) => {
      const control = pairTool(kind, label, async () => {
        const why = reason();
        if (why) notify(`${why}.`);
        else await act();
      });
      control.dataset.shortcut = key;
      const sync = () => toolReason(control, label, reason());
      control.addEventListener('pointerenter', sync);
      control.addEventListener('focus', sync);
      toolReason(control, label);
      return control;
    };
    return [
      tool(
        'split',
        'Split passage',
        'S',
        () => this.splitBar(id),
        () => this.startSplit(id)
      ),
      tool(
        'merge',
        `Merge with passage ${id + 1}`,
        'M',
        () => this.mergeBar(id),
        () => this.mergePassages([id, id + 1])
      )
    ];
  }
  /** The Tibetan in the live selection, passage by passage. */
  chosenTibetan(this: Workbench): ChosenPart[] {
    const selection = getSelection();
    if (!selection?.rangeCount || selection.isCollapsed || this.view !== 'editor') return [];
    const range = selection.getRangeAt(0),
      parts: ChosenPart[] = [];
    for (const node of this.scroll.querySelectorAll<HTMLElement>('.segment-row [data-side="source"]')) {
      if (!range.intersectsNode(node)) continue;
      const length = Array.from(node.textContent ?? '').length,
        start = node.contains(range.startContainer)
          ? textOffset(node, range.startContainer, range.startOffset)
          : 0,
        end = node.contains(range.endContainer)
          ? textOffset(node, range.endContainer, range.endOffset)
          : length;
      if (end > start)
        parts.push({
          id: Number(node.closest<HTMLElement>('.segment-row')!.dataset.segment),
          node,
          start,
          end
        });
    }
    return parts;
  }
  /** What the selected Tibetan can become: its passage divided where the selection ends, or its passages merged. */
  selectionChange(this: Workbench, parts: ChosenPart[]): PassageStep | null {
    if (!parts.length || !this.canChangePassages()) return null;
    const ids = parts.map(part => part.id);
    if (parts.length === 1) {
      const [part] = parts,
        offset = this.splitBar(part.id) ? null : splitPlace(readText(part.node), part);
      return offset === null ? null : {kind: 'split', segment_id: part.id, offset};
    }
    return ids.every((id, at) => !at || (id === ids[at - 1] + 1 && !this.mergeBar(id - 1)))
      ? {kind: 'merge', segment_ids: ids}
      : null;
  }
  /** Shows where the bubble's Split would divide the passage, while the pointer rests on it. */
  previewSplit(this: Workbench, step: PassageStep | null) {
    this.splitMarker?.remove();
    this.splitMarker = step?.kind === 'split' ? this.markSplit(step.segment_id, step.offset) : null;
  }
  markSplit(this: Workbench, id: number, offset: number) {
    const source = this.scroll.querySelector<HTMLElement>(
        `.pair-row[data-segment="${id}"] [data-side="source"]`
      ),
      wrap = source?.closest<HTMLElement>('.source-wrap');
    if (!source || !wrap) return null;
    const marker = new SplitMarker(source, wrap);
    marker.show(offset);
    return marker;
  }
  closeSplit(this: Workbench) {
    this.splitting?.close(false);
    this.splitting = null;
    this.previewSplit(null);
  }
  /** Split from a tool, a key or a command: at the selection when there is one in the passage, else where you point. */
  async startSplit(this: Workbench, id: number) {
    const why = this.splitBar(id);
    if (why) return notify(`${why}.`);
    if (!this.canChangePassages()) return;
    const parts = this.chosenTibetan(),
      chosen = parts.length === 1 && parts[0].id === id ? this.selectionChange(parts) : null;
    if (chosen) return this.applyStep(chosen);
    this.closeSplit();
    this.bubble.hide();
    if (this.boundary) await this.closeWordBoundaries();
    if (!this.scroll.querySelector(`.pair-row[data-segment="${id}"]`)) await this.viewport?.jump(id);
    if (this.active !== id) void this.activate(id).catch(report);
    const source = this.scroll.querySelector<HTMLElement>(
        `.pair-row[data-segment="${id}"] [data-side="source"]`
      ),
      wrap = source?.closest<HTMLElement>('.source-wrap');
    if (!source || !wrap || !this.canChangePassages()) return;
    const box = source.getBoundingClientRect(),
      view = this.scroll.getBoundingClientRect();
    if (box.top < view.top || box.top > view.bottom - 40)
      await this.viewport?.reveal(id, 'source', false, true);
    const picker: SplitPicker = new SplitPicker(
      source,
      wrap,
      id,
      readText(source),
      offset => {
        this.splitting = null;
        void this.applyStep({kind: 'split', segment_id: id, offset}).catch(report);
      },
      focused => {
        if (this.splitting === picker) this.splitting = null;
        if (focused) this.passageLevel(id, false);
      }
    );
    this.splitting = picker;
  }
  async mergePassages(this: Workbench, ids: number[]) {
    const why = ids
      .slice(1)
      .map(id => this.mergeBar(id - 1))
      .find(Boolean);
    if (why) return notify(`${why}.`);
    if (this.canChangePassages()) await this.applyStep({kind: 'merge', segment_ids: ids});
  }
  /** Makes a split or a merge, or makes one again that was undone. */
  async applyStep(this: Workbench, step: PassageStep, way: 'do' | 'redo' = 'do') {
    const path = step.kind === 'split' ? 'split' : 'merge',
      body =
        step.kind === 'split'
          ? {segment_id: step.segment_id, offset: step.offset}
          : {segment_ids: step.segment_ids};
    await this.changePassages(path, body, way, step);
  }
  /** Takes back the last split or merge that still stands, whoever made it. */
  async undoPassageChange(this: Workbench) {
    const change = this.project?.passage_change,
      eid = this.edition?.translation_edition_id;
    if (!change || !eid) return;
    const last = lastStep(eid),
      own =
        last?.kind === change.kind &&
        (last.kind === 'split' ? last.segment_id : last.segment_ids[0]) === change.before[0];
    await this.changePassages('undo', {}, 'undo', own ? last : null, change.after);
  }
  async changePassages(
    this: Workbench,
    path: 'split' | 'merge' | 'undo',
    body: object,
    way: Way,
    step: PassageStep | null,
    rows: number[] = step?.kind === 'split' ? [step.segment_id] : (step?.segment_ids ?? [])
  ) {
    if (!this.canChangePassages()) return;
    this.closeSplit();
    this.bubble.hide();
    if (this.boundary) await this.closeWordBoundaries();
    await this.flush();
    if (!this.canChangePassages()) return;
    const from = this.edition!.translation_edition_id;
    // The line, and the passages concerned, stay marked until the result takes their place.
    if (step?.kind === 'split' && way !== 'undo')
      this.splitMarker = this.markSplit(step.segment_id, step.offset);
    const marked = rows.flatMap(id => [
      ...this.scroll.querySelectorAll<HTMLElement>(`.pair-row[data-segment="${id}"]`)
    ]);
    for (const row of marked) row.dataset.changing = 'true';
    // A request whose answer was lost is the same request when it is made again.
    const key = JSON.stringify([from, path, body]);
    if (this.changeAttempt?.key !== key) this.changeAttempt = {key, id: operation()};
    try {
      await this.whileChanging(async () => {
        const result = await api<Changed>(`/editions/${from}/segments/${path}`, 'POST', {
          operation_id: this.changeAttempt!.id,
          ...body
        });
        this.changeAttempt = null;
        const change = {before: result.earlier_segment_ids, after: result.segment_ids};
        if (!(await this.moveTo(result.translation_edition_id, [{...change, way, step}], true)))
          throw new Error('The passages changed again meanwhile.');
        this.sayChange(result);
      });
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) this.changeAttempt = null;
      if (error instanceof ApiError && error.code === 'DRAFT_CONFLICT') {
        notifyAction(error.message, 'Open Edit source', () => this.openFullscreen('source'), 12000);
        return;
      }
      if (error instanceof ApiError && error.code === 'EDITION_CONTINUED') void this.followPassages();
      throw error;
    } finally {
      this.previewSplit(null);
      for (const row of marked) delete row.dataset.changing;
    }
  }
  /** Holds everything else that saves or moves until the passages are where they will be. */
  async whileChanging(this: Workbench, work: () => Promise<void>) {
    const inert = this.scroll.inert,
      focus = this.keepFocus(),
      flight = (async () => {
        this.scroll.inert = true;
        try {
          await work();
        } finally {
          this.scroll.inert = inert;
        }
      })();
    this.changeFocus = focus;
    this.changing = flight.catch(() => {});
    try {
      await flight;
    } catch (error) {
      if (focus.node?.isConnected) focus.node.focus({preventScroll: true});
      throw error;
    } finally {
      this.changing = null;
    }
  }
  keepFocus(this: Workbench) {
    const node = document.activeElement as HTMLElement | null,
      target = node?.matches('.target-text') && this.scroll.contains(node) ? node : null;
    return {
      node,
      id: target ? Number(target.closest<HTMLElement>('.segment-row')?.dataset.segment) : null,
      range: target ? capture(target) : null,
      level: !!node?.matches('.pair-row')
    };
  }
  sayChange(this: Workbench, {kind, undid, earlier_segment_ids: before, segment_ids: after}: Changed) {
    this.changeNotice?.remove();
    this.changeNotice = null;
    if (kind === 'undo') {
      notify(
        undid === 'split'
          ? `Split undone. ${cap(wide(after))} is whole again.`
          : `Merge undone. ${cap(wide(after))} are back.`
      );
      return;
    }
    const check = kind === 'split' ? 'Check the English in both.' : 'Check its English.';
    this.changeNotice = notifyUndo(
      `${cap(wide(before))} ${before.length > 1 ? 'are' : 'is'} now ${wide(after)}. ${check}`,
      () => this.undoPassageChange()
    );
  }
  /** Moves the page to the edition that goes on for the open one, in place: what is on screen stays where it is, with
   * its text, undo history, unsent notes and caret. */
  async moveTo(this: Workbench, to: string, moves: Move[], own: boolean): Promise<boolean> {
    const from = this.edition,
      projectId = this.project?.project.project_id,
      viewport = this.viewport;
    if (!from || !projectId || !viewport) return false;
    const old = from.translation_edition_id,
      now = (id: number) => moves.reduce((number, move) => renumber(number, move), id),
      same = (id: number) => {
        let number = id;
        for (const move of moves) {
          if (move.before.includes(number)) return false;
          number = renumber(number, move);
        }
        return true;
      },
      last = moves[moves.length - 1],
      view = this.view;
    const project = await api<ProjectDetail>(`/projects/${projectId}`),
      edition = project.editions.find(item => item.translation_edition_id === to);
    if (!edition) return false;
    const library = this.appearance.libraryId,
      wanted = own ? last.after[0] : this.active && now(this.active),
      ids = [...new Set([...last.after, ...viewport.mountedIds().map(now)])].slice(0, 120),
      index = (query: string, status: string) =>
        readIndexForOpening(edition, library, view, query, this.searchScope, status);
    let opening = index(this.searchQuery, this.passageFilter);
    const [found, shown, status, counts, state] = await Promise.all([
      opening.read,
      api<ViewWindow>(`/editions/${to}/${view === 'editor' ? 'editing' : 'reading'}-window`, 'POST', {
        segment_ids: ids
      }),
      api<TextStatus>(
        `/projects/${projectId}/status?text_version_id=${encodeURIComponent(edition.text_version_id)}`
      ),
      api<{counts: {segment_id: number; total: number; open: number}[]}>(`/editions/${to}/note-counts`),
      wanted ? api<SegmentState>(`/editions/${to}/segments/${wanted}`) : undefined
    ]);
    // A find that would hide the result gives way to it.
    const hidden =
      own && this.searching && last.after.some(id => !found.items.some(item => item.segment_id === id));
    if (hidden) {
      opening = index('', 'all');
      await opening.read;
    }
    await moveDrafts(library, old, to, now);
    await this.moveKept(old, to, now, same);
    const recoveries = await pendingDrafts();
    if (this.edition !== from || this.viewport !== viewport) return false;
    // From here to the end of the new page nothing waits, so nothing in between is ever drawn.
    const unsaved = [...this.sessions].flatMap(([id, session]) =>
      session.dirty && same(id)
        ? [{id: now(id), text: readText(session.node), marks: extractMarks(session.node)}]
        : []
    );
    const focus = own ? this.changeFocus : this.keepFocus(),
      position = this.stillPosition(edition, last, now, own);
    for (const move of moves) moveHistory(old, to, move, move.way, move.step);
    if (hidden) {
      this.searchQuery = '';
      this.passageFilter = 'all';
      this.findOpen = false;
    }
    this.project = project;
    this.edition = edition;
    this.active = wanted || null;
    this.activeState = null;
    this.inspected = null;
    this.selected = null;
    this.editingSelection = null;
    this.readyViewComplete = null;
    this.status = status;
    this.statusSignature = '';
    this.noteCounts = new Map(counts.counts.map(item => [item.segment_id, item]));
    this.noteCountEdition = to;
    this.noteCountAt = Date.now();
    this.publication?.follow(project, edition);
    this.rememberView();
    this.renderHeader();
    await this.loadRows(this.searchQuery, opening, {recoveries, position, windows: [shown]});
    for (const {id, text, marks} of unsaved) {
      const session = this.sessions.get(id);
      if (!session) continue;
      session.recover({
        key: '',
        editionId: to,
        segmentId: id,
        text,
        marks,
        source: null,
        baseRevision: session.revision,
        sequence: session.sequence,
        savedAt: Date.now()
      });
      session.node.parentElement?.querySelector(`.recovery[data-recovery-key*="${clientId}"]`)?.remove();
    }
    if (wanted && state) void this.activate(wanted, true, state).catch(report);
    this.scroll.inert = this.top.inert;
    this.returnFocusTo(focus, now, same, own ? last.after[0] : null);
    for (const id of last.after) {
      const row = this.scroll.querySelector<HTMLElement>(`.segment-row[data-segment="${id}"]`);
      if (!row) continue;
      row.dataset.changed = 'true';
      setTimeout(() => delete row.dataset.changed, 2400);
    }
    if (!this.restoring && !this.jumping) this.remember();
    return true;
  }
  /** Where the page stands after a change: the passages that changed keep their height on screen. */
  stillPosition(
    this: Workbench,
    edition: Edition,
    last: Renumbering,
    now: (id: number) => number,
    own: boolean
  ) {
    const at = (position: ReadingPosition | null | undefined, segment_id: number) =>
      position && {...position, text_version_id: edition.text_version_id, segment_id};
    if (!own) {
      const place = this.viewport!.location();
      return at(place, place ? now(place.segment_id) : 1);
    }
    const line = this.viewport!.anchor(last.before[0]);
    if (line) return at(line, last.after[0]);
    return (
      at(this.viewport!.location(), last.after[0]) && {
        ...at(this.viewport!.location(), last.after[0])!,
        side: 'source' as const,
        offset: 0,
        inset: 120
      }
    );
  }
  returnFocusTo(
    this: Workbench,
    focus: ReturnType<WorkbenchPassages['keepFocus']>,
    now: (id: number) => number,
    same: (id: number) => boolean,
    changed: number | null
  ) {
    const id = focus.id && now(focus.id),
      node = id ? this.sessions.get(id)?.node : undefined;
    if (node) {
      node.focus({preventScroll: true});
      const end = Array.from(readText(node)).length;
      restoreSelection(node, focus.range && same(focus.id!) ? focus.range : {start: end, end, text: ''});
    } else if (changed && !(typed(focus.node) && focus.node?.isConnected)) this.passageLevel(changed, false);
    else if (focus.level && this.active) this.passageLevel(this.active, false);
    else if (changed && focus.node?.isConnected) focus.node.focus({preventScroll: true});
  }
  /** Notes, recordings and word groupings not sent yet stay with their passage. */
  async moveKept(
    this: Workbench,
    from: string,
    to: string,
    now: (id: number) => number,
    same: (id: number) => boolean
  ) {
    const place = new RegExp(`:${from}:(\\d+|project):`),
      moved = (key: string) =>
        key.includes(`:${clientId}`) && place.test(key)
          ? key.replace(place, (_, id: string) => `:${to}:${id === 'project' ? id : now(Number(id))}:`)
          : null;
    for (const start of ['kanava-thread:', 'kanava-word-boundaries:'])
      for (const key of recoveryStorage.keys(start)) {
        const next = moved(key),
          id = Number(place.exec(key)?.[1]);
        // A word grouping belongs to a passage as it was.
        if (!next || (start !== 'kanava-thread:' && !same(id))) continue;
        try {
          let value = recoveryStorage.getItem(key)!;
          // Words a note points at may be in the other part now: it stays a note on the passage.
          if (id && !same(id)) value = JSON.stringify({...JSON.parse(value), anchor: null});
          recoveryStorage.setItem(next, value);
          recoveryStorage.removeItem(key);
        } catch {
          /* It stays where it was. */
        }
      }
    await moveRecordings(key => (key.startsWith('kanava-thread:') ? moved(key) : null));
  }
  /** The passages were split or merged in another window, or by someone else: goes on where they are now. */
  async followPassages(this: Workbench) {
    const edition = this.edition,
      eid = edition?.translation_edition_id;
    if (!eid || this.changing || this.following || this.settledEdition === eid) return;
    const busy = () =>
      this.changing ||
      this.splitting ||
      this.fullscreen ||
      this.sourceEditor ||
      this.boundary?.wanted ||
      this.undoFlight ||
      this.edition !== edition ||
      this.scroll.dataset.mounted !== 'true' ||
      !!document.querySelector('dialog[open]') ||
      (!!document.activeElement?.closest('.inspector') && typed(document.activeElement)) ||
      [...this.sessions.values()].some(session => session.composing);
    if (busy()) return;
    this.following = true;
    try {
      const active = this.active,
        next = await api<Successor>(`/editions/${eid}/successor${active ? `?segment_id=${active}` : ''}`);
      if (next.translation_edition_id === eid) {
        this.settledEdition = eid;
        return;
      }
      if (busy()) return;
      this.changeFocus = this.keepFocus();
      const flight = this.moveTo(
        next.translation_edition_id,
        next.changes.map(change => ({...change, way: 'do' as const, step: null})),
        false
      );
      this.changing = flight.then(
        () => {},
        () => {}
      );
      let done = false;
      try {
        done = await flight;
      } finally {
        this.changing = null;
      }
      if (!done) return;
      this.changeNotice?.remove();
      this.changeNotice = null;
      notify(
        'Passages were split or merged in another window.' +
          (active && next.segment_id && next.segment_id !== active
            ? ` Passage ${active} is now passage ${next.segment_id}.`
            : '')
      );
    } finally {
      this.following = false;
    }
  }
  /** Where an edition, and a passage of it, are now: links, history and notes may name one that was left behind. */
  async editionNow(
    this: Workbench,
    project: ProjectDetail,
    id: string,
    segment?: number | null
  ): Promise<{edition: Edition; segment: number | null} | null> {
    const find = (edition: string) =>
        project.editions.find(item => item.translation_edition_id === edition && !item.archived),
      open = find(id);
    if (open) return {edition: open, segment: segment ?? null};
    const next = await api<Successor>(
        `/editions/${id}/successor${segment ? `?segment_id=${segment}` : ''}`
      ).catch(() => null),
      edition = next && find(next.translation_edition_id);
    return edition ? {edition, segment: next.segment_id} : null;
  }
}
