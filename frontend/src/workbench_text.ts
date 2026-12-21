import type {Workbench} from './main';
import {recoveryStorage} from './account';
import {threadComposing} from './thread_composer';
import {clearAlignmentHighlight, highlightAlignment} from './alignment_selection';
import {FindBar, type Find} from './find_bar';
import {segmentationStatus} from './processing_status';
import {boundaryRecovery, wordBoundaries} from './token_boundaries';
import {FloatingPanel} from './floating_panel';
import {pairTool, readyState, toolbarKey} from './pair_controls';
import {glyph, PassageStatus, passageStyles, stageOf, styleTags} from './passage_state';
import {optionsKey} from './passage_options';
import {PairDisclosure} from './surface_motion';
import {
  type layouts,
  type readIndexForOpening,
  TextViewport,
  type ReadingIndex,
  type ViewUnit
} from './viewport';
import {renderSourceText, sourceHeader, sourceObject} from './source_content';
import {api, button, clientId, dialog, el, field, input, notify, operation, report} from './client';
import {findRanges, markCurrent, markFinds} from './find_marks';
import {DraftSession, pendingDrafts, forgetPending, undoPassage} from './drafts';
import {capture, extractMarks, readText, renderText, restoreSelection} from './text';
import type {Draft, Row, SegmentState} from './types';

/** A choice this window keeps across a reload, where session storage is available. */
const remembered = (key: string) => {
  try {
    return sessionStorage.getItem(key) === 'on';
  } catch {
    return false;
  }
};
/** Keys at passage level (navigation mode): Esc from the text lifts you there. */
const passageKeys = 'J K ArrowDown ArrowUp Enter R F W N H / [ ]';
export interface PassageMergeSelection {
  editionId: string;
  ids: number[];
  operationId: string;
  bar: HTMLElement;
  message: HTMLElement;
  apply: HTMLButtonElement;
  cancel: HTMLButtonElement;
}
/** The glossary terms Words shows; another window can change them without touching the passage (#335). */
export const termsKey = (state: SegmentState | null) => JSON.stringify(state?.terms ?? []);
/** What a rendered tab depends on in a passage's state. */
export const stateKey = (state: SegmentState | null) =>
  state
    ? [
        state.segment.segment_id,
        state.head?.revision ?? 0,
        state.draft?.sequence ?? 0,
        state.ready,
        state.source_tokens?.token_snapshot_id ?? ''
      ].join(':')
    : '';

/** The text in Translate and Read, as Workbench shows it: its rows, editing, find, Contents, focus mode and formatting.
 * Its methods join the Workbench class (main.ts), which holds the state they share; it is never made on its own. */
export class WorkbenchText {
  renderFind(this: Workbench) {
    const trigger = this.top.querySelector<HTMLElement>('[data-command="find"]');
    if (!this.project || !this.edition || this.sourceEditor || !(this.findOpen || this.searching)) {
      this.findBar?.node.remove();
      trigger?.setAttribute('aria-expanded', 'false');
      return;
    }
    if (!this.findBar)
      this.findBar = new FindBar(
        this.findState,
        next => void this.applyFind(next).catch(report),
        () => void this.closeFind().catch(report),
        (query, scope) => void this.searchProject(query, scope).catch(report),
        this.commands.shortcut('find.project'),
        direction => void this.stepFind(direction).catch(report)
      );
    else this.findBar.set(this.findState);
    if (this.findBar.node.parentElement !== this.top) this.top.append(this.findBar.node);
    if (this.viewport) this.findBar.counts(this.viewport.counts);
    this.markFind();
    trigger?.setAttribute('aria-expanded', 'true');
  }
  findTotal(this: Workbench) {
    return (this.viewport?.items ?? []).reduce((sum, item) => sum + (item.matches ?? 0), 0);
  }
  markFind(this: Workbench) {
    const total = this.findTotal();
    if (this.findAt > total) this.findAt = 0;
    markFinds(this.scroll, this.searchQuery, this.searchScope);
    if (!this.searchQuery) markCurrent(null);
    this.findBar?.matches(this.findAt, total);
  }
  async stepFind(this: Workbench, direction: number) {
    const viewport = this.viewport,
      total = this.findTotal();
    if (!viewport || !total) return;
    this.findAt =
      ((((this.findAt ? this.findAt - 1 + direction : direction > 0 ? 0 : total - 1) % total) + total) %
        total) +
      1;
    let left = this.findAt - 1;
    const item = viewport.items.find(entry => {
      const here = entry.matches ?? 0;
      if (left < here) return true;
      left -= here;
      return false;
    });
    if (!item) return;
    if (!this.scroll.querySelector(`[data-segment="${item.segment_id}"]`))
      await viewport.jump(item.segment_id);
    const row = this.scroll.querySelector(`[data-segment="${item.segment_id}"]`),
      range = row ? (findRanges(row, this.searchQuery, this.searchScope)[left] ?? null) : null;
    markCurrent(range);
    this.markFind();
    if (range) {
      const box = range.getBoundingClientRect(),
        view = this.scroll.getBoundingClientRect();
      if (box.top < view.top + 48 || box.bottom > view.bottom - 48)
        this.scroll.scrollBy({top: box.top - view.top - view.height / 3});
    }
  }
  openFind(this: Workbench) {
    this.findOpen = true;
    this.renderFind();
    this.findBar?.focus();
  }
  async closeFind(this: Workbench) {
    const searching = this.searching;
    this.findOpen = false;
    this.findBar?.node.remove();
    this.findBar = null;
    if (searching) await this.applyFind({...this.findState, query: '', filter: 'all'});
    else this.renderFind();
    if (this.active && this.view === 'editor') this.passageLevel(this.active);
    else this.enterRegion(this.scroll);
  }
  async applyFind(this: Workbench, next: Find) {
    this.readyViewComplete = null;
    if (next.query !== this.searchQuery || next.scope !== this.searchScope) {
      this.findAt = 0;
      markCurrent(null);
    }
    this.searchQuery = next.query;
    this.searchScope = next.scope;
    this.passageFilter = next.filter;
    this.rememberView();
    this.active = null;
    this.activeState = null;
    if (this.inspectorMotion.open) await this.renderPanel();
    await this.loadRows();
    this.renderFind();
  }
  async clearFind(this: Workbench) {
    this.findOpen = false;
    await this.applyFind({...this.findState, query: '', filter: 'all'});
  }
  /** Search the whole project (⌘⇧F) opens its place with the words given, else the words being found in the text, else the last search. */
  async searchProject(this: Workbench, query?: string, scope?: string) {
    if (!this.project || !this.edition || this.sourceEditor) return;
    const find = !!this.searchQuery && query === undefined;
    this.projectQuery = {
      query: query ?? (find ? this.searchQuery : this.projectQuery.query),
      scope: scope ?? (find ? this.searchScope : this.projectQuery.scope)
    };
    if (this.fullscreen?.name === 'search' && this.projectSearch) {
      await this.projectSearch.show(this.projectQuery).catch(() => {});
      return;
    }
    await this.openFullscreen('search');
  }
  /** No passage matches: say so, confirm the good news when a filter is empty, and offer the way back. */
  emptyState(this: Workbench, total: number, counts: Record<string, number>) {
    const box = el('div', 'empty-state'),
      query = this.searchQuery,
      filter = this.passageFilter,
      actions = el('div', 'panel-actions');
    const where =
        ({source: 'the Tibetan', target: 'the translation', annotations: 'notes'} as Record<string, string>)[
          this.searchScope
        ] ?? 'the Tibetan, the translation and notes',
      matching = (counts.not_ready ?? 0) + (counts.ready ?? 0);
    const good: Record<string, [string, string]> = {
      untranslated: ['Every passage has a translation.', `None of the ${total} passages is waiting for one.`],
      draft: ['No drafts.', 'Every translation is an accepted revision.'],
      alignment: ['No passages need alignment.', `All ${total} are aligned.`],
      ai_findings: ['No findings.', ''],
      policy_updates: [
        'No changed instructions.',
        'Every passage was translated and approved under the current glossary, guidelines and dictionaries.'
      ],
      not_ready: ['Every passage is Ready.', `All ${total} are marked Ready.`],
      ready: ['No passage is Ready yet.', 'Mark one Ready from its Review tab, or with R at passage level.']
    };
    let title: string, detail: string;
    if (!query) [title, detail] = good[filter] ?? ['No passages match.', ''];
    else if (!matching)
      [title, detail] = [
        `No passage contains “${query}”.`,
        `Searched ${where}: English in any case, Tibetan exactly, tsheg included.`
      ];
    else
      [title, detail] = [
        good[filter]?.[0] ?? 'No passages match.',
        `Among the ${matching} ${matching === 1 ? 'passage' : 'passages'} that contain “${query}”.`
      ];
    actions.append(button('Show all passages', () => this.clearFind(), 'primary'));
    if (query && matching && filter !== 'all')
      actions.append(
        button(
          `Show the ${matching} with “${query}”`,
          () => this.applyFind({...this.findState, filter: 'all'}),
          'quiet'
        )
      );
    else if (query) actions.append(button('Project search', () => this.searchProject(), 'quiet'));
    box.setAttribute('role', 'status');
    box.append(el('p', 'empty-title', title), el('p', 'muted', detail), actions);
    return box;
  }
  // Formatting, text size and small helpers for commands.
  formattable(this: Workbench) {
    return (
      this.view === 'editor' &&
      !this.sourceEditor &&
      !!this.editingSelection &&
      this.editingSelection.range.start !== this.editingSelection.range.end
    );
  }
  updateBubble(this: Workbench) {
    const selection = getSelection(),
      anchor =
        selection?.anchorNode instanceof HTMLElement
          ? selection.anchorNode
          : selection?.anchorNode?.parentElement;
    const node = anchor?.closest<HTMLElement>('.target-text[contenteditable="true"]');
    // A selection in a passage's Tibetan offers a note; one in its translation offers formatting too.
    const source = !node ? anchor?.closest<HTMLElement>('.segment-row [data-side="source"]') : null;
    if (
      !selection ||
      selection.isCollapsed ||
      !selection.rangeCount ||
      this.view !== 'editor' ||
      this.sourceEditor ||
      [...this.sessions.values()].some(session => session.composing) ||
      (node
        ? document.activeElement !== node || !node.contains(selection.focusNode)
        : !source || !this.scroll.contains(source) || !source.contains(selection.focusNode))
    ) {
      this.bubble.hide();
      return;
    }
    const rect = selection.getRangeAt(0).getBoundingClientRect(),
      bounds = this.scroll.getBoundingClientRect();
    if (!rect.width || rect.bottom < bounds.top || rect.top > bounds.bottom) {
      this.bubble.hide();
      return;
    }
    this.bubble.show(rect, !!node);
  }
  /** Everyday adjustments act on the text at once, at the layer each value comes from, and say what they did. */
  step(this: Workbench, keys: readonly (readonly [string, number])[], direction: number) {
    for (const [key, step] of keys) {
      const parameter = this.appearance.parameters.find(item => item.key === key);
      if (!parameter) continue;
      this.appearance.adjust(
        key,
        direction
          ? Math.round((Number(this.appearance.current(key)) + step * direction) * 100) / 100
          : Number(parameter.default)
      );
    }
  }
  textSize(this: Workbench, direction: number) {
    this.step(
      [
        ['bo-size', 2],
        ['target-size', 1],
        ['phonetic-size', 1]
      ],
      direction
    );
    this.showHud(
      `Text · Tibetan ${this.appearance.current('bo-size')} px · translation ${this.appearance.current('target-size')} px`
    );
  }
  lineSpacing(this: Workbench, direction: number) {
    this.step(
      [
        ['bo-leading', 0.05],
        ['target-leading', 0.05],
        ['phonetic-leading', 0.05]
      ],
      direction
    );
    this.showHud(
      `Line spacing · Tibetan ${this.appearance.current('bo-leading')} · translation ${this.appearance.current('target-leading')}`
    );
  }
  measureStep(this: Workbench, direction: number) {
    this.step([['target-width', 40]], direction);
    this.showHud(`Translation measure · ${this.appearance.current('target-width')} px`);
  }
  // Focus mode (stage 6, ⌘.): the bar and the rail step aside, the inspector closes and the text keeps the window.
  // The active passage is held on one line, about two fifths down, and the other passages are dimmed; in the
  // Reader the passage on that line is the held one. The window's top edge brings the bar back, as does a save
  // that needs attention, and Esc leaves once nothing else is open to close.
  focusLine(this: Workbench) {
    return Math.round(this.scroll.clientHeight * 0.38);
  }
  async setFocus(this: Workbench, on: boolean) {
    if (on === this.focusMode) return;
    if (on) await this.closePanel(false);
    const apply = () => {
      this.focusMode = on;
      this.root.toggleAttribute('data-focus', on);
      this.layout.focus = on;
      this.rail.open(false);
      this.layout.update();
    };
    if (this.viewport) this.viewport.relayout(apply);
    else apply();
    try {
      if (on) sessionStorage.setItem('kanava-focus', 'on');
      else sessionStorage.removeItem('kanava-focus');
    } catch {
      /* Focus mode lasts for this page. */
    }
    this.syncChecks();
    if (!on) {
      this.scroll.querySelectorAll('[data-held]').forEach(node => node.removeAttribute('data-held'));
      return;
    }
    this.showHud(`Focus mode · Esc or ${this.commands.shortcut('focus')} to leave`);
    this.holdFocus();
  }
  /** Holds the active passage on the focus line, or makes the passage on that line the active one. */
  holdFocus(this: Workbench) {
    const viewport = this.viewport;
    if (!viewport) return;
    if (this.view === 'reader') {
      this.markHeld();
      return;
    }
    const id =
      this.active && viewport.contains(this.active)
        ? this.active
        : (viewport.heldAt(this.focusLine()) ?? viewport.mountedIds()[0]);
    if (id === this.active) void viewport.hold(id, this.focusLine());
    else if (id) void this.activate(id).catch(report);
  }
  markHeld(this: Workbench) {
    if (!this.focusMode || this.view !== 'reader' || !this.viewport) return;
    const id = String(this.viewport.heldAt(this.focusLine()));
    for (const node of this.scroll.querySelectorAll<HTMLElement>('.reading-unit'))
      node.toggleAttribute('data-held', node.dataset.segment === id);
  }
  showHud(this: Workbench, text: string) {
    this.hud.textContent = text;
    this.hud.dataset.shown = 'true';
    clearTimeout(this.hudTimer);
    this.hudTimer = window.setTimeout(() => delete this.hud.dataset.shown, 1400);
  }
  async setStyle(this: Workbench, value: string) {
    const id = this.active,
      eid = this.edition?.translation_edition_id,
      row = id ? this.sessions.get(id)?.row : undefined,
      control = id
        ? this.scroll.querySelector<HTMLButtonElement>(`.pair-row[data-segment="${id}"] .style-action`)
        : null;
    if (id && eid && row && control) await this.changeFormatting(value, control, row, eid);
  }
  formatSelection(this: Workbench, command: 'bold' | 'italic' | 'link') {
    const selection = this.editingSelection;
    if (!selection || selection.eid !== this.edition?.translation_edition_id || this.view !== 'editor')
      return;
    const session = this.sessions.get(selection.id);
    if (!session || session.composing || session.conflicted || readText(session.node) !== selection.text)
      return;
    this.active = selection.id;
    session.node.focus({preventScroll: true});
    restoreSelection(session.node, selection.range);
    if (command === 'link') this.linkDialog();
    else session.format(command);
    this.syncToolbar();
    requestAnimationFrame(() => this.updateBubble());
  }
  async loadRows(
    this: Workbench,
    query = this.searchQuery,
    opening?: ReturnType<typeof readIndexForOpening>
  ) {
    clearAlignmentHighlight();
    if (!this.edition) return;
    await this.flush();
    // A fresh index includes the rail counts. A prefetched opening can predate the change.
    if (!opening) clearTimeout(this.railTimer);
    const sequence = ++this.loadSequence;
    this.readyViewComplete = null;
    this.disposeBoundaries();
    this.viewport?.dispose();
    this.viewport = null;
    this.sessions.clear();
    this.phonetics.clear();
    delete this.scroll.dataset.mounted;
    this.scroll.replaceChildren(el('p', 'muted', 'Loading text…'));
    // The text block's width is settled before the viewport measures a row.
    this.layout.view = this.view === 'editor' ? 'pairs' : 'reader';
    this.layout.update();
    this.recoveries = await pendingDrafts();
    if (sequence !== this.loadSequence) return;
    const viewportEdition = this.edition.translation_edition_id;
    const viewport = new TextViewport(
      this.scroll,
      this.edition,
      this.appearance.libraryId,
      async (id, pane) => {
        await this.activate(id, !pane);
        if (pane)
          await this.openInspector(pane === 'notes' ? 'review' : pane === 'history' ? 'history' : 'words');
      },
      position => this.switchView('editor', position),
      this.view === 'editor'
        ? {
            mount: (row, unit) => this.renderRow(row, unit),
            update: (row, unit) => {
              const session = this.sessions.get(row.segment.segment_id);
              session?.receive(row);
              const article = session?.node.closest<HTMLElement>('.segment-row');
              if (article && session) {
                const ready =
                  unit.ready &&
                  session.revision === (row.head?.revision ?? 0) &&
                  session.sequence === (row.draft?.sequence ?? 0) &&
                  !session.dirty;
                session.review(ready);
                article.dataset.ready = String(ready);
                article.dataset.findings = String(row.findings ?? 0);
                readyState(article.querySelector('.ready-action'), ready);
                this.syncPairControls(article);
                if (
                  (row.formatting_revision ?? 0) >= (session.row.formatting_revision ?? 0) &&
                  row.formatting !== session.row.formatting
                ) {
                  session.row.formatting = row.formatting;
                  session.row.formatting_revision = row.formatting_revision;
                  this.formatRow(article, row.formatting ?? row.segment.initial_formatting);
                }
              }
              const phonetic = this.scroll.querySelector<HTMLElement>(
                `[data-phonetic-segment="${row.segment.segment_id}"]`
              );
              if (phonetic && !getSelection()?.containsNode(phonetic, true))
                phonetic.textContent = unit.phonetic_text ?? '';
              return session?.row ?? row;
            },
            retain: id => {
              const session = this.sessions.get(id);
              return (
                !!session &&
                (this.active === id ||
                  (this.boundary?.id === id && this.boundary.wanted) ||
                  session.dirty ||
                  session.composing ||
                  session.conflicted)
              );
            },
            release: id => {
              if (this.boundary?.id === id) this.disposeBoundaries();
              this.sessions.get(id)?.dispose();
              this.sessions.delete(id);
            }
          }
        : undefined,
      async () => {
        if (this.viewport !== viewport) return;
        const position = viewport.location();
        await this.flush();
        if (this.viewport !== viewport) return;
        if (this.passageFilter !== 'all') {
          const {query, scope, filter: status} = this.findState,
            readyChanges = this.readyChanges;
          const index = await api<ReadingIndex>(
            `/editions/${viewportEdition}/reading-index?${new URLSearchParams({query, scope, status})}`
          );
          if (
            this.viewport !== viewport ||
            this.searchQuery !== query ||
            this.searchScope !== scope ||
            this.passageFilter !== status ||
            this.readyChanges !== readyChanges
          )
            return;
          if (this.pendingPassageEdits()) {
            this.scheduleFilterRefresh();
            return;
          }
          if (viewport.replaceIndex(index)) {
            if (index.items.some(item => item.statuses?.includes('not_ready'))) this.readyViewComplete = null;
            this.renderFind();
            this.syncInspector();
            await viewport.refreshMounted();
            return;
          }
        }
        await this.loadRows();
        if (position && this.viewport?.contains(position.segment_id))
          await this.viewport.jump(position.segment_id, position);
      }
    );
    void this.refreshNoteCounts(true).catch(report);
    viewport.emptyState = (total, counts) => this.emptyState(total, counts);
    viewport.bare = true;
    viewport.onRender = () => {
      this.rail.update();
      this.markHeld();
      if (this.searchQuery) markFinds(this.scroll, this.searchQuery, this.searchScope);
    };
    // The Reader's estimate knows whether each passage's state line is in the flow before it measures one.
    if (this.view === 'reader') this.scroll.dataset.review = String(this.reviewShown);
    else delete this.scroll.dataset.review;
    this.viewport = viewport;
    await viewport.mount(query, this.searchScope, this.passageFilter, opening);
    if (sequence !== this.loadSequence) {
      viewport.dispose();
      return;
    }
    viewport.setSegmentationStatus(segmentationStatus(this.status?.source_status));
    this.scroll.dataset.mounted = 'true';
    this.syncToolbar();
    this.renderFind();
    this.railControls();
    await this.refreshRail();
    if (this.focusMode) this.holdFocus();
    else if (remembered('kanava-focus')) await this.setFocus(true);
  }
  /** The rail's map covers the whole text: the view's own passages when nothing is found, otherwise every passage fetched apart. */
  async refreshRail(this: Workbench, fresh = false) {
    const edition = this.edition,
      viewport = this.viewport;
    if (!edition || !viewport) return;
    if (!this.searching) {
      // The view's index was read as it opened. After a change, the edition's count of reviews made under earlier
      // instructions is read again on its own (a guidelines save or Review again changes it; weak spots T6).
      const earlier = !fresh
        ? viewport.reviewedBefore
        : await api<ReadingIndex>(
            `/editions/${edition.translation_edition_id}/reading-index?query=&scope=all&status=all&items=false`
          ).then(index => ({count: index.reviewed_before ?? 0, changes: index.policy_changes ?? []}));
      if (this.edition !== edition || this.viewport !== viewport || this.searching) return;
      this.railText = {
        edition: edition.translation_edition_id,
        items: [...viewport.items],
        total: viewport.total,
        earlier
      };
    } else {
      const index = await api<ReadingIndex>(
        `/editions/${edition.translation_edition_id}/reading-index?query=&scope=all&status=all`
      );
      if (this.edition !== edition) return;
      this.railText = {
        edition: edition.translation_edition_id,
        items: index.items,
        total: index.total,
        earlier: {count: index.reviewed_before ?? 0, changes: index.policy_changes ?? []}
      };
    }
    this.rail.set(this.railText.items, this.railText.total, this.railText.earlier);
  }
  /** After a change of state the map is read again, once things settle. */
  scheduleRailRefresh(this: Workbench) {
    clearTimeout(this.railTimer);
    this.railTimer = window.setTimeout(() => void this.refreshRail(true).catch(() => {}), 1200);
  }
  /** The rail's toggle: a column collapses to its strip; a strip collapsed by choice returns to its column where one fits,
   * and otherwise opens or closes over the text. */
  toggleRail(this: Workbench) {
    if (this.layout.rail === 'column') {
      this.rail.open(false);
      this.layout.railCollapsed = true;
      return;
    }
    if (this.layout.railCollapsed && this.layout.railFits) {
      this.rail.open(false);
      this.layout.railCollapsed = false;
      return;
    }
    this.rail.open(this.rail.node.dataset.open !== 'true');
  }
  openRail(this: Workbench) {
    // Contents shows the rail: a column collapsed by choice comes back where it fits.
    if (this.layout.rail === 'strip' && this.layout.railCollapsed && this.layout.railFits)
      this.layout.railCollapsed = false;
    else if (this.layout.rail === 'strip') this.rail.open(true);
    const target =
      this.rail.node.querySelector<HTMLElement>('.rail-heading[aria-current]') ??
      this.rail.node.querySelector<HTMLElement>('.rail-heading') ??
      this.rail.node.querySelector<HTMLElement>('.rail-map');
    target?.focus({preventScroll: true});
  }
  /** In Read mode the rail holds the reading layout and whether review state shows. */
  /** The rail is the same in every mode: Read's options are in the menu and in Search. */
  railControls(this: Workbench) {
    this.rail.controls(null);
  }
  canMergePassages(this: Workbench) {
    const project = this.project,
      edition = this.edition;
    if (
      !project ||
      !edition ||
      this.view !== 'editor' ||
      this.publishing ||
      this.fullscreen ||
      this.top.inert
    )
      return false;
    const source = project.source_editions.find(item => item.source_edition_id === edition.source_edition_id);
    return (
      !project.project.archived &&
      !edition.archived &&
      !!source &&
      !source.archived &&
      source.source_edition_id === project.project.selected_source_edition_id &&
      source.active_text_version_id === edition.text_version_id
    );
  }
  startPassageMerge(this: Workbench) {
    if (!this.canMergePassages()) return;
    if (!this.passageMerge) {
      const bar = el('div', 'passage-merge-bar'),
        message = el('span'),
        apply = button('Merge passages', () => this.mergeSelectedPassages(), 'primary'),
        cancel = button('Cancel', () => this.stopPassageMerge(), 'quiet');
      bar.setAttribute('role', 'group');
      bar.setAttribute('aria-label', 'Merge passages');
      message.setAttribute('role', 'status');
      bar.append(message, apply, cancel);
      this.passageMerge = {
        editionId: this.edition!.translation_edition_id,
        ids: [],
        operationId: operation(),
        bar,
        message,
        apply,
        cancel
      };
    }
    this.showPassageMerge();
    const first =
      this.scroll.querySelector<HTMLElement>('.pair-row.active .segment-number:not(:disabled)') ??
      this.scroll.querySelector<HTMLElement>('.pair-row .segment-number:not(:disabled)');
    (first ?? this.passageMerge?.cancel)?.focus({preventScroll: true});
  }
  stopPassageMerge(this: Workbench) {
    this.passageMerge?.bar.remove();
    this.passageMerge = null;
    for (const row of this.scroll.querySelectorAll<HTMLElement>('.pair-row')) this.syncPassageMergeRow(row);
  }
  showPassageMerge(this: Workbench) {
    const selection = this.passageMerge;
    if (!selection) return;
    if (selection.editionId !== this.edition?.translation_edition_id || !this.canMergePassages()) {
      this.stopPassageMerge();
      return;
    }
    const [first, second] = selection.ids;
    selection.apply.disabled = selection.cancel.disabled || !second;
    selection.message.textContent = second
      ? `Passages ${first} and ${second} selected.`
      : first
        ? `Passage ${first} selected. Select its neighbour.`
        : 'Select two adjacent passages by number.';
    if (!selection.bar.isConnected) this.top.append(selection.bar);
    for (const row of this.scroll.querySelectorAll<HTMLElement>('.pair-row')) this.syncPassageMergeRow(row);
  }
  syncPassageMergeRow(this: Workbench, row: HTMLElement) {
    const number = row.querySelector<HTMLButtonElement>('.segment-number');
    if (!number) return;
    const selection = this.passageMerge?.editionId === row.dataset.edition ? this.passageMerge : null;
    const id = Number(row.dataset.segment);
    const selected = selection?.ids.includes(id) ?? false;
    row.classList.toggle('merge-selected', selected);
    number.disabled = !!selection && !!this.sessions.get(id)?.row.segment.source_content;
    number.tabIndex = selection ? 0 : -1;
    if (selection) number.setAttribute('aria-pressed', String(selected));
    else number.removeAttribute('aria-pressed');
  }
  selectPassageForMerge(this: Workbench, id: number) {
    const selection = this.passageMerge;
    if (!selection || selection.cancel.disabled) return;
    const ids = selection.ids;
    if (ids.includes(id)) selection.ids = ids.filter(value => value !== id);
    else if (ids.length === 2) return notify('Deselect a passage first.');
    else if (ids.length === 1 && Math.abs(ids[0] - id) !== 1) return notify('Select two adjacent passages.');
    else selection.ids = [...ids, id].sort((a, b) => a - b);
    selection.operationId = operation();
    this.showPassageMerge();
    if (selection.ids.length === 2) selection.apply.focus({preventScroll: true});
  }
  async mergeSelectedPassages(this: Workbench) {
    const selection = this.passageMerge,
      projectId = this.project?.project.project_id;
    if (!selection || !projectId || selection.ids.length !== 2 || selection.cancel.disabled) return;
    selection.apply.disabled = selection.cancel.disabled = true;
    this.scroll.inert = true;
    try {
      await this.flush();
      if (this.passageMerge !== selection) return;
      const result = await api<{translation_edition_id: string; segment_id: number}>(
        `/editions/${selection.editionId}/segments/merge`,
        'POST',
        {operation_id: selection.operationId, segment_ids: selection.ids}
      );
      if (this.passageMerge !== selection) return;
      await this.jump(async () => {
        await this.openProject(projectId, {
          project: projectId,
          edition: result.translation_edition_id,
          view: 'editor'
        });
        if (this.edition?.translation_edition_id !== result.translation_edition_id) return;
        if (!this.viewport?.contains(result.segment_id) && this.searching) await this.clearFind();
        await this.viewport?.jump(result.segment_id);
        await this.activate(result.segment_id);
      });
      if (this.edition?.translation_edition_id === result.translation_edition_id) {
        this.scroll.inert = false;
        this.passageLevel(result.segment_id, false);
        notify('Passages merged. The earlier edition is available in the edition menu.');
      }
    } finally {
      this.scroll.inert = this.top.inert;
      if (this.passageMerge === selection) {
        selection.cancel.disabled = false;
        this.showPassageMerge();
      }
    }
  }
  renderRow(this: Workbench, row: Row, unit: ViewUnit) {
    const eid = this.edition!.translation_edition_id;
    const article = el('article', 'segment-row pair-row');
    article.classList.toggle('active', this.active === row.segment.segment_id);
    article.dataset.segment = String(row.segment.segment_id);
    article.dataset.edition = eid;
    article.dataset.kind = row.segment.type;
    article.dataset.ready = String(unit.ready);
    article.dataset.findings = String(row.findings ?? 0);
    article.setAttribute('aria-label', `Passage ${row.segment.segment_id}`);
    article.setAttribute('aria-keyshortcuts', passageKeys);
    // A row takes focus only at passage level, from the keyboard, and keeps it through a dialog or the pane; a press never lands on it.
    article.addEventListener('pointerdown', () => article.removeAttribute('tabindex'), {capture: true});
    // The gutter carries the passage's number and state. Its controls serve the pointer; the translation is the passage's one tab stop.
    const rail = el('div', 'segment-rail'),
      heading = el('div', 'rail-line'),
      marks = el('div', 'passage-marks');
    const number = button(
      String(row.segment.segment_id).padStart(2, '0'),
      () =>
        this.passageMerge
          ? this.selectPassageForMerge(row.segment.segment_id)
          : this.activate(row.segment.segment_id),
      'segment-number'
    );
    number.setAttribute('aria-label', `Select passage ${row.segment.segment_id}`);
    number.tabIndex = -1;
    const state = glyph('translated');
    state.classList.add('passage-state');
    state.setAttribute('role', 'img');
    heading.append(number, state);
    marks.append(el('span', 'style-tag'));
    rail.append(heading, marks);
    const source = el('div', 'source-text tibetan');
    source.lang = 'bo';
    source.dataset.side = 'source';
    if (row.source_joins?.length)
      renderSourceText(source, Array.from(row.segment.source_text), row.source_joins);
    else source.textContent = row.segment.source_text;
    source.addEventListener('mouseup', () => void this.activate(row.segment.segment_id).catch(report));
    const targetWrap = el('div', 'target-wrap');
    const target = el('div', 'target-text editable');
    target.lang = this.edition!.target_language;
    target.dataset.side = 'target';
    target.dataset.placeholder = 'No translation yet.';
    target.setAttribute('aria-label', `Translation passage ${row.segment.segment_id}`);
    const status = el('span', 'save-status'); // A draft that only repeats the accepted revision is not a Draft stage (the Reader's rule: unit.draft_ref).
    const passage = new PassageStatus(
      state,
      status,
      stageOf(unit.ready, !!unit.draft_ref, !!row.head),
      row.draft?.alignment_valid ?? true
    );
    {
      target.contentEditable = 'true';
      target.role = 'textbox';
      target.ariaMultiLine = 'true';
      const session = new DraftSession(
        eid,
        row,
        target,
        passage,
        () => {
          if (this.active === row.segment.segment_id) this.activeState = null;
          article.dataset.ready = 'false';
          readyState(article.querySelector('.ready-action'), false);
        },
        this.appearance.libraryId
      );
      this.sessions.set(row.segment.segment_id, session);
      target.addEventListener('input', () => {
        article.dataset.ready = 'false';
        readyState(article.querySelector('.ready-action'), false);
        clearAlignmentHighlight();
        if (this.active === row.segment.segment_id && this.inspectorMotion.open) {
          const text = readText(target);
          this.inspectorContext.textContent = text || 'Not translated yet';
          if (this.tab === 'options') this.optionsPanel?.sync();
          // Update the first draft's button when the text becomes nonempty or is cleared.
          if (
            !session.head &&
            this.edition?.purpose === 'readable' &&
            this.project?.pipeline.word_matching === false &&
            this.readyButton.disabled !== (text.trim() === '')
          )
            this.syncInspector();
        }
        const editor =
          this.active === row.segment.segment_id && this.tab === 'words' && this.inspectorMotion.open
            ? this.inspectorBody.querySelector<HTMLElement>('.alignment-editor')
            : null;
        if (
          editor &&
          !editor.querySelector('.alignment-stale') &&
          readText(target) !== (this.activeState?.draft?.text ?? this.activeState?.head?.target_text ?? '')
        ) {
          editor.replaceChildren(
            el('p', 'finding alignment-stale', 'The translation changed since its words were linked.'),
            button('Update alignment', () => this.refreshMapping(row.segment.segment_id), 'primary')
          );
        }
      });
      target.addEventListener(
        'kanava:undo',
        event => void this.undoEdition((event as CustomEvent<boolean>).detail).catch(report)
      );
      target.addEventListener(
        'kanava:next-passage',
        () => void this.moveEditor(row.segment.segment_id, 1).catch(report)
      );
      target.addEventListener('keydown', event => this.editorKey(event, row.segment.segment_id));
      target.addEventListener('focus', () => {
        if (this.active !== row.segment.segment_id || !this.activeState)
          void this.activate(row.segment.segment_id).catch(report);
      });
      const actions = el('div', 'row-actions'),
        tools = el('div', 'pair-tools');
      tools.setAttribute('role', 'toolbar');
      tools.setAttribute('aria-label', `Passage ${row.segment.segment_id} tools`);
      tools.setAttribute('aria-keyshortcuts', 'Control+Alt+P Meta+Alt+P');
      // The ring says whether the passage is Ready and opens the inspector's first tab, Options, which holds the
      // wordings offered and Mark Ready; R marks it from here.
      const ready = pairTool('ready', 'Not Ready', () =>
        this.openTab('options', row.segment.segment_id, eid, '', false)
      );
      readyState(ready, unit.ready);
      const map = pairTool('alignment', 'Alignment', () =>
        this.toggleTab('words', row.segment.segment_id, eid, 'alignment')
      );
      // The tooltips teach the chords that do the same for the active passage.
      ready.dataset.shortcut = this.commands.shortcut('tab.options');
      map.dataset.shortcut = this.commands.shortcut('alignment');
      map.setAttribute('aria-expanded', 'false');
      map.setAttribute('aria-controls', 'passage-inspector');
      const boundaries = pairTool('boundaries', 'Word boundaries', () =>
        this.editWordBoundaries(row.segment.segment_id, eid)
      );
      boundaries.setAttribute('aria-expanded', 'false');
      boundaries.setAttribute('aria-controls', `word-boundaries-${eid}-${row.segment.segment_id}`);
      const style = pairTool('style', 'Passage style', () => this.styleMenu(style, session.row, eid));
      style.removeAttribute('aria-pressed');
      style.setAttribute('aria-haspopup', 'menu');
      style.setAttribute('aria-expanded', 'false');
      const annotations = pairTool('annotations', 'Review', () =>
        this.toggleTab('review', row.segment.segment_id, eid)
      );
      annotations.setAttribute('aria-expanded', 'false');
      annotations.setAttribute('aria-controls', 'passage-inspector');
      const versions = pairTool('versions', 'History', () =>
        this.toggleTab('history', row.segment.segment_id, eid)
      );
      versions.setAttribute('aria-expanded', 'false');
      versions.setAttribute('aria-controls', 'passage-inspector');
      tools.append(boundaries, map, annotations, versions, ready, style);
      tools.addEventListener('keydown', event => toolbarKey(event, tools, target));
      actions.append(status, tools);
      const conflict = button(
        'Resolve save conflict',
        async () => {
          if (session.failed) {
            await session.flush();
            conflict.hidden = !session.failed && !session.conflicted;
            return;
          }
          const modal = dialog('Resolve saved and local text', true);
          const local = el('div', 'translation-preview editable');
          local.contentEditable = 'true';
          local.role = 'textbox';
          local.ariaMultiLine = 'true';
          local.setAttribute('aria-label', 'Text to keep');
          renderText(local, readText(target), extractMarks(target));
          const state = await api<SegmentState>(`/editions/${eid}/segments/${row.segment.segment_id}`);
          modal.append(
            el('h3', '', 'Saved text'),
            el('div', 'translation-preview', state.draft?.text ?? state.head?.target_text ?? ''),
            el('h3', '', 'Local draft · edit to merge'),
            local,
            button(
              'Keep this text as a new draft',
              async () => {
                session.rebase(state);
                renderText(target, readText(local), extractMarks(local));
                session.changed();
                await session.flush();
                conflict.hidden = !session.conflicted;
                if (!session.conflicted) modal.close();
              },
              'primary'
            )
          );
        },
        'recovery'
      );
      conflict.hidden = true;
      target.addEventListener('kanava:save-conflict', () => {
        conflict.textContent = session.failed ? 'Retry save' : 'Resolve save conflict';
        conflict.hidden = false;
      });
      targetWrap.append(target, actions, conflict);
      const recoveries = this.recoveries.filter(
        p =>
          p.editionId === eid &&
          p.segmentId === row.segment.segment_id &&
          (!p.library || p.library === this.appearance.libraryId)
      );
      for (const pending of recoveries) {
        const differs =
          pending.attempt ||
          pending.text !== (row.draft?.text ?? row.head?.target_text ?? '') ||
          JSON.stringify(pending.marks ?? []) !== JSON.stringify(row.draft?.marks ?? row.marks ?? []) ||
          JSON.stringify(pending.alignment ?? null) !==
            JSON.stringify(row.draft ? row.draft.alignment : (row.head?.alignment ?? null));
        if (!differs) continue;
        const label =
          'Review recovered local draft' +
          (recoveries.length > 1
            ? pending.client === clientId
              ? ' · this window'
              : ' · another window'
            : '');
        const recover = button(
          label,
          () => {
            const modal = dialog('Recover local draft', true);
            modal.append(
              el('h3', '', 'Current saved text'),
              el('div', 'translation-preview', readText(target)),
              el('h3', '', 'Local recovery copy'),
              el('div', 'translation-preview', pending.text),
              button(
                'Restore as a new draft',
                async () => {
                  session.conflicted = false;
                  session.recover(pending);
                  await session.flush();
                  if (session.conflicted)
                    throw new Error(
                      'The saved text changed. Resolve the draft conflict before completing recovery.'
                    );
                  await forgetPending(pending);
                  recover.remove();
                  modal.close();
                },
                'primary'
              )
            );
          },
          'recovery'
        );
        recover.dataset.recoveryKey = pending.key;
        targetWrap.append(recover);
      }
    }
    const header = sourceHeader(row.segment.source_content);
    if (header) article.append(header);
    const sourceWrap = el('div', 'source-wrap');
    sourceWrap.append(sourceObject(source, row.segment.source_content));
    if (this.hasGoldenEvidence())
      sourceWrap.append(
        button(
          'Source readings',
          () => this.openSourceEvidence(row.segment.segment_id, row.segment.source_text),
          'quiet golden-source-link'
        )
      );
    article.append(rail, sourceWrap, targetWrap);
    this.syncPairControls(article);
    this.syncPassageMergeRow(article);
    if (row.segment.boundary_uncertain)
      article.title = row.segment.boundary_reason ?? 'Uncertain source boundary';
    this.formatRow(article, row.formatting ?? row.segment.initial_formatting);
    return article;
  }
  linkDialog(this: Workbench) {
    const session = this.active ? this.sessions.get(this.active) : null;
    if (!session || session.composing) return;
    const selected = capture(session.node);
    if (!selected || selected.start === selected.end) {
      notify('Select translation text to link.');
      return;
    }
    const modal = dialog('Edit text link');
    const url = input('', 'https://');
    modal.append(
      field('Link URL', url),
      button(
        'Apply link',
        async () => {
          if (!/^(https?:|mailto:)/i.test(url.value)) throw new Error('Use an http, https or mailto link.');
          modal.close();
          session.node.focus({preventScroll: true});
          restoreSelection(session.node, selected);
          session.format('createLink', url.value);
        },
        'primary'
      ),
      button(
        'Remove link',
        () => {
          modal.close();
          session.node.focus({preventScroll: true});
          restoreSelection(session.node, selected);
          session.format('unlink');
        },
        'quiet'
      )
    );
    url.focus();
  }
  async undoEdition(this: Workbench, redo = false) {
    if (this.undoFlight) await this.undoFlight;
    if (!this.edition || [...this.sessions.values()].some(session => session.composing || session.conflicted))
      return;
    const id = undoPassage(this.edition.translation_edition_id, redo);
    if (id === null) return;
    this.undoFlight = (async () => {
      await this.viewport?.jump(id);
      this.sessions.get(id)?.undo(redo);
      await this.activate(id);
    })();
    try {
      await this.undoFlight;
    } finally {
      this.undoFlight = null;
    }
  }
  async moveFinding(this: Workbench, direction: number) {
    const edition = this.edition,
      viewport = this.viewport;
    if (!edition || !viewport) return;
    const from = this.active ?? viewport.visibleRange()?.first ?? 0;
    const result = await api<{segment_id: number | null; remaining: number}>(
      `/editions/${edition.translation_edition_id}/unresolved?after=${from}&direction=${direction}&query=&scope=all&status=ai_findings`
    );
    if (this.edition !== edition) return;
    if (result.segment_id === null) {
      notify(
        result.remaining
          ? `No ${direction > 0 ? 'later' : 'earlier'} passage with findings.`
          : 'No passage has findings to review.'
      );
      return;
    }
    await this.goToPassage(
      result.segment_id,
      document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row')
    );
  }
  async moveUnresolved(this: Workbench, direction: number, level = false, afterReady?: number) {
    if (
      !this.edition ||
      !this.viewport ||
      this.unresolvedFlight ||
      [...this.sessions.values()].some(s => s.composing)
    )
      return;
    return this.jump(() => this.nextUnresolved(direction, level, afterReady));
  }
  pendingPassageEdits(this: Workbench) {
    return (
      threadComposing() ||
      [...this.sessions.values()].some(session => session.dirty || session.composing || session.conflicted)
    );
  }
  async nextUnresolved(this: Workbench, direction: number, level: boolean, afterReady?: number) {
    if (!this.edition || !this.viewport) return;
    const original = this.viewport,
      automatic = afterReady !== undefined;
    const eid = this.edition.translation_edition_id,
      query = this.searchQuery,
      scope = this.searchScope,
      status = this.passageFilter;
    const focused = document.activeElement?.closest<HTMLElement>('[data-segment]');
    const from =
      afterReady ??
      (focused && this.scroll.contains(focused) ? Number(focused.dataset.segment) : this.viewport.segmentId);
    const activation = this.activationIntent,
      view = this.view;
    const current = () =>
      this.edition?.translation_edition_id === eid &&
      this.view === view &&
      this.searchQuery === query &&
      this.searchScope === scope &&
      this.passageFilter === status &&
      (!automatic ||
        (this.active === afterReady &&
          this.activationIntent === activation &&
          !this.fullscreen &&
          !this.publishing &&
          !this.pendingPassageEdits()));
    this.unresolvedFlight = true;
    try {
      // Mark Ready has already flushed the work. Yield to any fresh typing while it was saving.
      if (!automatic) await this.flush();
      if (!current()) return;
      const wrap = automatic ? '&wrap=true' + (status !== 'all' ? '&include_index=true' : '') : '';
      const result = await api<{segment_id: number | null; remaining: number; index?: ReadingIndex}>(
        `/editions/${eid}/unresolved?after=${from}&direction=${direction}&query=${encodeURIComponent(query)}&scope=${scope}&status=${status}${wrap}`
      );
      if (!current()) return;
      let prepared: SegmentState | undefined;
      if (automatic) {
        if (this.viewport !== original) return;
        if (result.segment_id !== null) {
          const next = result.segment_id;
          [prepared] = await Promise.all([
            api<SegmentState>(`/editions/${eid}/segments/${next}`),
            original.contains(next) || result.index ? original.prepare(next) : undefined
          ]);
        }
        if (!current() || this.viewport !== original) return;
        if (result.index && original.replaceIndex(result.index, result.segment_id ?? undefined))
          this.renderFind();
        else if (status !== 'all') return;
        if (result.segment_id === null) {
          if (!result.remaining) {
            this.readyViewComplete = original;
            this.syncInspector();
          }
          return true;
        }
      }
      if (result.segment_id === null) {
        if (afterReady === undefined)
          notify(
            result.remaining
              ? `No ${direction > 0 ? 'later' : 'earlier'} unresolved passage in these results.`
              : 'No unresolved passages in these results.'
          );
        return;
      }
      if (!this.viewport?.contains(result.segment_id)) await this.loadRows();
      const viewport = this.viewport;
      if (!current() || !viewport?.contains(result.segment_id)) return;
      if (!automatic) await viewport.jump(result.segment_id);
      else if (!this.focusMode || view !== 'editor')
        await viewport.reveal(
          result.segment_id,
          view === 'reader' && viewport.readingLayout === 'source' ? 'source' : 'target',
          false,
          true
        );
      if (!current() || this.viewport !== viewport) return;
      if (automatic) {
        void this.activate(result.segment_id, true, prepared).catch(report);
        if (this.view === 'editor') this.passageLevel(result.segment_id, false);
        return true;
      }
      await this.activate(result.segment_id);
      if (this.active !== result.segment_id || this.viewport !== viewport) return;
      if (this.view === 'editor' && level) this.passageLevel(result.segment_id);
      else if (this.view === 'editor') {
        const target = this.sessions.get(result.segment_id)?.node;
        if (target) {
          target.focus({preventScroll: true});
          restoreSelection(target, {start: 0, end: 0, text: ''});
        }
      }
    } finally {
      this.unresolvedFlight = false;
    }
  }
  async moveEditor(this: Workbench, id: number, direction: number) {
    const next = this.viewport?.neighbour(id, direction);
    if (!next) return;
    await this.sessions.get(id)?.flush();
    this.sessions.get(id)?.node.blur();
    await this.viewport?.reveal(next, 'target', direction < 0);
    const node = this.sessions.get(next)?.node;
    if (!node) return;
    node.focus({preventScroll: true});
    const offset = direction < 0 ? Array.from(readText(node)).length : 0;
    restoreSelection(node, {start: offset, end: offset, text: ''});
    await this.activate(next);
  }
  editorKey(this: Workbench, event: KeyboardEvent, id: number) {
    const session = this.sessions.get(id);
    if (!session || session.composing || event.isComposing || event.keyCode === 229) return;
    if (
      ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z') ||
      (event.ctrlKey && event.key.toLowerCase() === 'y')
    ) {
      event.preventDefault();
      void this.undoEdition(event.shiftKey || event.key.toLowerCase() === 'y').catch(report);
      return;
    }
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') {
      const range = capture(session.node);
      if (range && range.start !== range.end) {
        event.preventDefault();
        event.stopPropagation();
        this.linkDialog();
      }
      return;
    }
    if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      this.bubble.hide();
      this.passageLevel(id);
      return;
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      void this.moveEditor(id, 1).catch(report);
    }
    if (
      ['ArrowUp', 'ArrowDown'].includes(event.key) &&
      !event.shiftKey &&
      !event.metaKey &&
      !event.ctrlKey &&
      !event.altKey
    ) {
      const range = capture(session.node);
      const end = Array.from(readText(session.node)).length;
      if (
        range &&
        range.start === range.end &&
        (event.key === 'ArrowUp' ? range.start === 0 : range.end === end)
      ) {
        event.preventDefault();
        void this.moveEditor(id, event.key === 'ArrowUp' ? -1 : 1).catch(report);
      }
    }
  }
  showAlignedSelection(this: Workbench) {
    clearAlignmentHighlight();
    if (this.sourceEditor || !this.activeState || !this.active) return;
    const selection = getSelection(),
      parent =
        selection?.anchorNode instanceof HTMLElement
          ? selection.anchorNode
          : selection?.anchorNode?.parentElement;
    const selected = parent?.closest<HTMLElement>('[data-side]'),
      row = selected?.closest<HTMLElement>('[data-segment]');
    if (!selected || !row || !this.scroll.contains(row) || Number(row.dataset.segment) !== this.active)
      return;
    const session = this.sessions.get(this.active);
    if (
      session &&
      (session.dirty ||
        session.composing ||
        session.conflicted ||
        session.sequence !== (this.activeState.draft?.sequence ?? 0))
    )
      return;
    const source = row.querySelector<HTMLElement>('[data-side="source"]'),
      target = row.querySelector<HTMLElement>('[data-side="target"]');
    if (source && target) highlightAlignment(this.activeState, source, target, selected);
  }
  async activate(this: Workbench, id: number, render = true, prepared?: SegmentState): Promise<void> {
    const ticket = ++this.activationIntent;
    if (!this.edition) return;
    if (this.selectionSegment !== id || this.selectionEdition !== this.edition.translation_edition_id)
      this.selected = null;
    const moved = this.active !== id;
    this.active = id;
    this.scroll
      .querySelectorAll('.segment-row')
      .forEach(row => row.classList.toggle('active', (row as HTMLElement).dataset.segment === String(id)));
    // A selection left in another passage is no longer what Words answers, so it does not stay marked there.
    if (moved) {
      const chosen = getSelection(),
        row = this.scroll.querySelector(`.segment-row[data-segment="${id}"]`);
      if (
        chosen?.rangeCount &&
        chosen.anchorNode &&
        row &&
        !row.contains(chosen.anchorNode) &&
        this.scroll.contains(chosen.anchorNode)
      )
        chosen.removeAllRanges();
    }
    if (moved && this.focusMode && this.view === 'editor')
      void this.viewport?.hold(id, this.focusLine(), !!prepared);
    const eid = this.edition.translation_edition_id;
    const state = prepared ?? (await api<SegmentState>(`/editions/${eid}/segments/${id}`));
    if (
      ticket !== this.activationIntent ||
      this.active !== id ||
      this.edition?.translation_edition_id !== eid
    )
      return;
    const local = this.sessions.get(id);
    if (
      local &&
      ((state.draft?.sequence ?? 0) < local.sequence || (state.head?.revision ?? 0) < local.revision)
    )
      return this.activate(id, render);
    this.activeState = state;
    this.inspected = state;
    this.syncToolbar();
    this.scheduleRemember();
    this.showAlignedSelection();
    this.syncPairControls();
    this.syncToolbar();
    // A new passage, or a changed revision, draft or word grouping, renders the tab again; Review and Notes refresh themselves.
    if (
      render &&
      this.inspectorMotion.open &&
      (this.renderedPanel !== this.binding() ||
        (this.renderedState !== stateKey(state) && (this.tab === 'words' || this.tab === 'history')) ||
        (this.tab === 'options' && this.renderedOptions !== optionsKey(state)))
    )
      await this.renderPanel(!prepared);
    else {
      if (render && this.tab === 'words' && termsKey(state) !== this.renderedTerms) this.refreshWords(true);
      if (this.tab === 'options') this.optionsPanel?.sync();
      if (render && this.inspectorMotion.open && this.tab !== 'review') this.countWaiting();
      this.syncInspector();
    }
  }
  formatRow(this: Workbench, article: HTMLElement, format: string) {
    article.dataset.format = format;
    const name = passageStyles.find(([value]) => value === format)?.[1] ?? format;
    const tag = article.querySelector<HTMLElement>('.style-tag');
    if (tag) {
      tag.hidden = !styleTags[format];
      tag.textContent = styleTags[format] ?? '';
      tag.dataset.tooltip = `Style · ${name}`;
    }
    const style = article.querySelector<HTMLElement>('.style-action');
    if (style) style.dataset.tooltip = `Passage style · ${name}`;
    const rank = /^h([1-5])$/.exec(format)?.[1];
    for (const node of article.querySelectorAll<HTMLElement>('.source-text, .target-text')) {
      if (rank && node.contentEditable !== 'true') {
        node.setAttribute('role', 'heading');
        node.setAttribute('aria-level', rank);
      } else {
        node.removeAttribute('aria-level');
        if (node.getAttribute('role') === 'heading') node.removeAttribute('role');
      }
    }
  }
  styleMenu(this: Workbench, trigger: HTMLButtonElement, row: Row, eid: string) {
    if (this.styles?.trigger === trigger && this.styles.open) {
      void this.styles.set(false, true);
      return;
    }
    this.styles?.dispose();
    const menu = (this.styles = new FloatingPanel(trigger, 'Passage style', true));
    menu.body.classList.add('app-menu', 'style-menu');
    const current = row.formatting ?? row.segment.initial_formatting;
    for (const [value, label] of passageStyles) {
      const item = button(
        label,
        async () => {
          await menu.set(false, true);
          await this.changeFormatting(value, trigger, row, eid);
        },
        'quiet'
      );
      item.setAttribute('role', 'menuitemradio');
      item.setAttribute('aria-checked', String(value === current));
      menu.body.append(item);
    }
    // The menu belongs to its passage's place on the page; scrolling dismisses it.
    this.scroll.addEventListener(
      'scroll',
      () => {
        if (this.styles === menu) void menu.set(false);
      },
      {once: true, passive: true}
    );
    void menu.set(true, true);
  }
  async changeFormatting(this: Workbench, value: string, control: HTMLButtonElement, row: Row, eid: string) {
    const edition = this.edition;
    if (!edition || edition.translation_edition_id !== eid) return;
    const id = row.segment.segment_id,
      old = row.formatting ?? row.segment.initial_formatting,
      version = row.formatting_revision ?? 0;
    if (value === old) return;
    control.disabled = true;
    try {
      await this.flush();
      if (this.edition?.translation_edition_id !== eid) return;
      const result = await api<{formatting: string; formatting_revision: number}>(
        `/sources/${edition.text_version_id}/segments/${id}/formatting`,
        'PUT',
        {
          operation_id: operation(),
          expected_revision: version,
          old_formatting: old,
          new_formatting: value,
          reason: `Changed passage ${id} style from ${old} to ${value} in the editor.`
        }
      );
      if (this.edition?.text_version_id !== edition.text_version_id) return;
      const live = this.sessions.get(id)?.row;
      if (live) Object.assign(live, result);
      Object.assign(row, result);
      this.viewport?.formatting(id, result.formatting);
      const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
      if (article && this.view === 'editor') this.formatRow(article, result.formatting);
      if (this.active === id && this.activeState) Object.assign(this.activeState, result);
    } finally {
      control.disabled = false;
    }
  }
  /** Read's options, from the menu or Search: the reading layout and whether each passage's review state shows. */
  setReadingLayout(this: Workbench, layout: keyof typeof layouts) {
    this.viewport?.setLayout(layout);
    this.syncChecks();
  }
  setReviewShown(this: Workbench, shown: boolean) {
    this.reviewShown = shown;
    this.viewport?.setReview(shown);
    this.syncChecks();
    try {
      recoveryStorage.setItem('kanava-reader-review', String(shown));
    } catch {
      /* The choice lasts for this window. */
    }
  }
  disposeBoundaries(this: Workbench) {
    this.styles?.dispose();
    this.styles = null;
    const slot = this.boundary;
    if (!slot) return;
    if (slot.wanted) slot.editor?.persist();
    slot.editor?.restore();
    slot.disclosure.dispose();
    this.boundary = null;
    this.syncPairControls();
  }
  async closeWordBoundaries(this: Workbench, slot = this.boundary, persist = true) {
    if (!slot) return;
    // Leaving saves the changes, as Done does; if that fails they stay in local recovery.
    if (persist) {
      slot.editor?.persist();
      try {
        await slot.editor?.finish();
      } catch (error) {
        report(error);
      }
    }
    slot.wanted = false;
    const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${slot.id}"]`),
      line = row?.querySelector<HTMLElement>('[data-side="source"]');
    if (slot.disclosure.node.contains(document.activeElement) || line?.contains(document.activeElement))
      row?.querySelector<HTMLElement>('.source-word-action')?.focus({preventScroll: true});
    slot.editor?.restore();
    if (row) this.formatRow(row, row.dataset.format ?? 'body');
    this.viewport?.preserveLayout();
    this.syncPairControls();
    await slot.disclosure.set(false);
    if (!slot.wanted) {
      slot.disclosure.dispose();
      if (this.boundary === slot) this.boundary = null;
    }
  }
  async editWordBoundaries(this: Workbench, id: number, eid: string) {
    if (this.edition?.translation_edition_id !== eid || this.sourceEditor) return;
    const previous = this.boundary;
    if (previous?.id === id && previous.eid === eid && previous.wanted) {
      await this.closeWordBoundaries(previous);
      return;
    }
    if (previous) void this.closeWordBoundaries(previous);
    const slot = {
      id,
      eid,
      disclosure: new PairDisclosure(`word-boundaries-${eid}-${id}`),
      wanted: true,
      editor: undefined as ReturnType<typeof wordBoundaries> | undefined
    };
    this.boundary = slot;
    this.syncPairControls();
    const control = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .source-word-action`);
    control?.setAttribute('aria-busy', 'true');
    try {
      const session = await this.editableSession(id, eid);
      await session.flush();
      if (session.conflicted)
        throw new Error('Resolve the translation draft before changing its word grouping.');
      if (this.boundary !== slot || !slot.wanted) return;
      await this.activate(id, false);
      if (this.boundary !== slot || !slot.wanted || this.edition?.translation_edition_id !== eid) return;
      // Boundary editing owns its snapshot independently of the currently
      // focused inspector. A simultaneous Alignment load may supersede activation.
      // An editor cancelled meanwhile takes up no recovery copy, which stays for the window that opens it.
      const wanted = () =>
        this.boundary === slot && slot.wanted && this.edition?.translation_edition_id === eid;
      const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`);
      if (!wanted()) return;
      const recovery = await boundaryRecovery(
        `kanava-word-boundaries:${this.appearance.libraryId}:${eid}:${id}`,
        wanted
      );
      if (!wanted()) return;
      const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`),
        source = row?.querySelector<HTMLElement>('[data-side="source"]');
      if (!row || !source) return;
      slot.editor = wordBoundaries(
        source,
        state,
        session.row.source_joins,
        recovery,
        async (boundaries, reason) => {
          await session.flush();
          if (session.conflicted)
            throw new Error('Resolve the translation draft before saving word boundaries.');
          const result = await api<{draft: Draft}>(`/editions/${eid}/segments/${id}/source-tokens`, 'POST', {
            operation_id: operation(),
            client_id: clientId,
            expected_sequence: state.draft?.sequence ?? 0,
            expected_parent_revision: state.head?.revision ?? 0,
            expected_source_snapshot_id: state.source_tokens?.token_snapshot_id ?? null,
            expected_preference_version: state.source_token_preference_version,
            boundaries,
            reason
          });
          session.replace(result.draft);
          if (this.boundary === slot && this.edition?.translation_edition_id === eid && this.active === id) {
            await this.activate(id, false);
            await this.openInspector('words', 'alignment');
          }
          notify('Word grouping saved. Check the word links before accepting the revision.');
        },
        () => {
          void this.closeWordBoundaries(slot, false);
        }
      );
      slot.disclosure.content.append(slot.editor.node);
      row.append(slot.disclosure.node);
      this.viewport?.preserveLayout();
      slot.editor.focus();
      await slot.disclosure.set(true);
    } catch (error) {
      if (this.boundary === slot) await this.closeWordBoundaries(slot);
      throw error;
    } finally {
      control?.removeAttribute('aria-busy');
      this.syncPairControls();
    }
  }
  scheduleFilterRefresh(this: Workbench) {
    clearTimeout(this.filterTimer);
    if (this.passageFilter === 'all') return;
    this.filterTimer = window.setTimeout(() => {
      const editing =
        [...this.sessions.values()].some(session => session.dirty || session.composing) ||
        !!document.activeElement?.closest('.pair-row, .inspector, dialog');
      if (this.passageFilter === 'all' || !this.viewport) return;
      if (editing) {
        this.scheduleFilterRefresh();
        return;
      }
      void this.viewport.refresh()?.catch(() => {});
    }, 2500);
  }
  async editableSession(this: Workbench, id: number, editionId: string) {
    if (this.edition?.translation_edition_id !== editionId)
      throw new Error('The translation edition changed. Reopen this action in its original edition.');
    if (this.view !== 'editor')
      await this.switchView('editor', {
        text_version_id: this.edition.text_version_id,
        segment_id: id,
        side: 'target',
        offset: 0,
        inset: 0,
        layout: 'target_source'
      });
    if (!this.sessions.has(id)) await this.viewport?.jump(id);
    const session = this.sessions.get(id);
    if (!session) throw new Error('This passage could not be opened for editing.');
    return session;
  }
  async stepLevel(this: Workbench, direction: number) {
    const focused =
        document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row')
          ? Number(document.activeElement.dataset.segment)
          : null,
      current = focused ?? this.active;
    const next = current ? this.viewport?.neighbour(current, direction) : undefined;
    if (!next || !this.viewport) return;
    await this.sessions.get(current!)?.flush();
    if (!this.scroll.querySelector(`.pair-row[data-segment="${next}"]`)) await this.viewport.jump(next);
    this.passageLevel(next);
    await this.activate(next);
  }
  /** Focuses a passage at passage level, keeping it in view. */
  passageLevel(this: Workbench, id: number, reveal = true) {
    const row = this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${id}"]`);
    if (!row) return false;
    row.tabIndex = -1;
    row.focus({preventScroll: true});
    if (!reveal || this.focusMode) return true;
    const bounds = this.scroll.getBoundingClientRect(),
      box = row.getBoundingClientRect();
    if (box.top < bounds.top || box.bottom > bounds.bottom)
      row.scrollIntoView({block: box.height > bounds.height ? 'start' : 'nearest'});
    return true;
  }
  editPassage(this: Workbench, id: number) {
    const node = this.sessions.get(id)?.node;
    if (!node) return;
    node.focus({preventScroll: true});
    const end = Array.from(readText(node)).length;
    restoreSelection(node, {start: end, end, text: ''});
  }
}
