import type {Workbench} from './main';
import {recoveryStorage} from './account';
import {NoteTools, type Note, type NoteInput} from './editorial';
import {TranslationVersionsPane} from './translation_versions';
import {passageEvents, type Revision} from './passage_history';
import {flushThreadInput, type NoteAnchor} from './thread_composer';
import type {AnchorSpan} from './thread_view';
import {phoneticEditor} from './phonetic_editing';
import {flushPolicies} from './policy_drafts';
import {clearAlignmentHighlight} from './alignment_selection';
import {alignmentProposals} from './alignment_proposals';
import {mappingNavigation} from './mapping_navigation';
import {
  PassageConversation,
  conversationSignature,
  type ConversationHost,
  type PassageSummary
} from './passage_conversation';
import {footWords} from './passage_ready';
import {markedWording, OptionsPanel, optionsKey, takeOption} from './passage_options';
import {wordAdoption} from './word_adoption';
import {toolState, readyState} from './pair_controls';
import {glyph, stageOf} from './passage_state';
import {passageTerms, selectionAnswers, type WordsSelection} from './words';
import {api, button, clientId, el, field, input, notify, operation, report, select} from './client';
import {count, openItems, passageLabel} from './labels';
import {motion} from './motion';
import type {DraftSession} from './drafts';
import {readText, textPoint} from './text';
import type {Alignment, CorpusEntry, Draft, MemoryEntry, Pair, SegmentState, Token} from './types';
import {stateKey, termsKey} from './workbench_text';

/** The passage inspector shows only the selected passage, in four tabs; it opens on Options. Notes are threads in
 * Review. */
export type InspectorTab = 'options' | 'review' | 'words' | 'history';
/** The part of Words a command opened: the AI commands, the alignment editor or Phonetics. */
export type WordsFocus = '' | 'research' | 'alignment' | 'phonetics';
export const inspectorTabs: [InspectorTab, string][] = [
  ['options', 'Options'],
  ['review', 'Review'],
  ['words', 'Words'],
  ['history', 'History']
];

/** Where Mark Ready accepts the passage's draft first (Accept and mark Ready): Options, where a wording is chosen, and
 * Review, where suggestions are taken. */
const acceptsDraft = (tab: InspectorTab) => tab === 'options' || tab === 'review';
/** A saved draft other than the accepted revision as it stands, which Ready refuses until it is accepted. */
const unacceptedDraft = (state: SegmentState) =>
  !!state.draft &&
  (!state.head || state.draft.text !== state.head.target_text || !state.draft.alignment_valid);

/** The passage inspector: its tabs, Options, Review's conversation, Words, History and Ready in its foot. Its methods
 * join the Workbench class (main.ts), which holds the state they share; it is never made on its own. */
export class WorkbenchInspector {
  syncMarks(this: Workbench, row: HTMLElement) {
    const marks = row.querySelector<HTMLElement>('.passage-marks'),
      id = Number(row.dataset.segment),
      eid = row.dataset.edition ?? '';
    if (!marks) return;
    const findings = Number(row.dataset.findings ?? 0),
      notes = this.noteCountEdition === eid ? this.noteCounts.get(id) : undefined,
      signature = `${findings}:${notes?.total ?? 0}:${notes?.open ?? 0}`;
    if (marks.dataset.signature === signature) return;
    marks.dataset.signature = signature;
    marks.querySelectorAll('.passage-mark').forEach(node => node.remove());
    const mark = (kind: 'finding' | 'note', count: number, label: string, action: () => Promise<void>) => {
      const control = button('', action, 'passage-mark');
      control.dataset.mark = kind;
      control.tabIndex = -1;
      control.setAttribute('aria-label', label);
      control.dataset.tooltip = label;
      control.append(glyph(kind), el('span', 'mark-count', String(count)));
      control.addEventListener('mousedown', event => {
        if (event.button === 0) event.preventDefault();
      });
      marks.append(control);
      return control;
    };
    if (findings)
      mark('finding', findings, `${count(findings, 'finding')} to review`, () => this.showFindings(id, eid));
    if (notes?.total)
      mark('note', notes.total, `${count(notes.total, 'note')}, ${notes.open} open`, () =>
        this.showNotes(id, eid)
      ).dataset.open = String(!!notes.open);
  }
  async showFindings(this: Workbench, id: number, eid: string) {
    if (!(this.inspectorMotion.open && this.tab === 'review' && this.active === id))
      await this.openTab('review', id, eid);
  }
  async showNotes(this: Workbench, id: number, eid: string) {
    if (!(this.inspectorMotion.open && this.tab === 'review' && this.active === id))
      await this.openTab('review', id, eid);
  }
  focusTools(this: Workbench) {
    const tools = this.active
      ? this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${this.active}"] .pair-tools`)
      : null;
    if (!tools) {
      notify('Select a passage to reach its tools.');
      return;
    }
    tools.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({preventScroll: true});
  }
  syncPairControls(this: Workbench, only?: HTMLElement) {
    const rows = only ? [only] : [...this.scroll.querySelectorAll<HTMLElement>('.pair-row')];
    for (const row of rows) {
      const id = Number(row.dataset.segment),
        eid = this.edition?.translation_edition_id;
      const boundaries = this.boundary?.wanted && this.boundary.id === id && this.boundary.eid === eid;
      // A tool is pressed while its tab shows its passage, or is opening for it.
      const open = (tab: InspectorTab, focus?: WordsFocus) =>
        this.tabIntent
          ? this.tabIntent.tab === tab &&
            this.tabIntent.id === id &&
            this.tabIntent.eid === eid &&
            (focus === undefined || this.tabIntent.focus === focus)
          : this.inspectorMotion.open &&
            this.tab === tab &&
            this.active === id &&
            (focus === undefined || this.wordsFocus === focus);
      const alignment = open('words', 'alignment'),
        versions = open('history');
      toolState(
        row.querySelector('.source-word-action'),
        !!boundaries,
        boundaries ? 'Close word boundaries' : 'Word boundaries'
      );
      toolState(
        row.querySelector('.alignment-action'),
        alignment,
        alignment ? 'Close alignment' : 'Alignment'
      );
      toolState(row.querySelector('.version-action'), versions, versions ? 'Close history' : 'History');
      const notes = open('review');
      const control = row.querySelector<HTMLElement>('.annotation-action'),
        count = this.noteCountEdition === eid ? this.noteCounts.get(id) : undefined;
      toolState(
        control,
        !!notes,
        (notes ? 'Close review' : 'Review') +
          (count ? ` · ${count.total} ${count.total === 1 ? 'note' : 'notes'}, ${count.open} open` : '')
      );
      if (control) {
        control.dataset.hasNotes = String(!!count?.total);
        control.dataset.open = String(!!count?.open);
      }
      this.syncMarks(row);
    }
  }
  /** A passage's tool opens its tab; the same tool again closes the inspector. */
  async toggleTab(
    this: Workbench,
    tab: InspectorTab,
    id: number,
    eid: string,
    focus: WordsFocus = '',
    keyboard?: boolean
  ) {
    if (this.edition?.translation_edition_id !== eid) return;
    const intent = this.tabIntent;
    if (
      intent
        ? intent.tab === tab && intent.id === id && intent.eid === eid && intent.focus === focus
        : this.inspectorMotion.open &&
          this.tab === tab &&
          this.active === id &&
          (!focus || this.wordsFocus === focus)
    ) {
      await this.closePanel();
      return;
    }
    await this.openTab(tab, id, eid, focus, keyboard);
  }
  /** Opening a tab from the keyboard moves focus to it; passage-level keys leave focus on the passage. */
  async openTab(
    this: Workbench,
    tab: InspectorTab,
    id: number,
    eid: string,
    focus: WordsFocus = '',
    keyboard?: boolean
  ) {
    if (this.edition?.translation_edition_id !== eid) return;
    // A tool takes no focus from the pointer, so a focused tool was used from the keyboard; its tab then takes focus.
    keyboard ??= !!document.activeElement?.closest('.pair-tools, .passage-marks');
    const intent = {tab, id, eid, focus};
    this.tabIntent = intent;
    this.syncPairControls();
    try {
      await this.sessions.get(id)?.flush();
      if (this.tabIntent !== intent) return;
      await this.activate(id, false);
      if (this.tabIntent !== intent || this.edition?.translation_edition_id !== eid) return;
      await this.openInspector(tab, focus);
      if (keyboard && this.inspectorMotion.open && this.tab === tab)
        this.tabs.get(tab)?.focus({preventScroll: true});
    } finally {
      if (this.tabIntent === intent) this.tabIntent = null;
      this.syncPairControls();
    }
  }
  binding(this: Workbench) {
    return `${this.tab}:${this.edition?.translation_edition_id}:${this.active}`;
  }
  /** Tab content belongs to one project's passage: it goes when the project changes or source editing begins. */
  clearInspector(this: Workbench) {
    this.optionsPanel?.dispose();
    this.optionsPanel = null;
    this.renderedOptions = '';
    this.conversation?.dispose();
    this.conversation = null;
    this.summary = null;
    this.dropCounter();
    this.versionsPane?.dispose();
    this.versionsPane = null;
    this.answers?.dispose();
    this.answers = null;
    this.inspectorBody.replaceChildren();
    this.renderedPanel = '';
    this.renderedState = '';
  }
  async openInspector(this: Workbench, tab: InspectorTab, focus: WordsFocus = '') {
    await this.closeFullscreen(false);
    await this.closeGlossaryTable(false);
    const ticket = ++this.panelIntent;
    await flushPolicies();
    if (ticket !== this.panelIntent) return;
    if (!this.inspector.contains(document.activeElement))
      this.returnFocus = document.activeElement as HTMLElement;
    this.tab = tab;
    this.wordsFocus = tab === 'words' ? focus : '';
    const moving = this.inspectorMotion.set(true);
    this.keepInspector(tab);
    this.syncPairControls();
    this.syncToolbar();
    await this.renderPanel();
    await moving;
  }
  /** Whether this window's inspector is open, and on which tab, kept across a reload (weak spots X4): a reload that
   * returns to a passage opens it again as it was. */
  keepInspector(this: Workbench, tab: InspectorTab | null) {
    try {
      const key = `kanava-inspector:${this.appearance.libraryId}`;
      if (tab) sessionStorage.setItem(key, tab);
      else sessionStorage.removeItem(key);
    } catch {
      /* It lasts for this page. */
    }
  }
  keptInspector(this: Workbench): InspectorTab | null {
    try {
      const tab = sessionStorage.getItem(`kanava-inspector:${this.appearance.libraryId}`);
      return inspectorTabs.find(([value]) => value === tab)?.[0] ?? null;
    } catch {
      return null;
    }
  }
  async closePanel(this: Workbench, restoreFocus = true) {
    await flushThreadInput();
    this.panelIntent++;
    this.tabIntent = null;
    this.dropCounter();
    const focused = this.inspector.contains(document.activeElement);
    const moving = this.inspectorMotion.set(false);
    this.syncPairControls();
    this.syncToolbar();
    clearAlignmentHighlight();
    if (restoreFocus && focused) this.returnFocus?.focus({preventScroll: true});
    return moving;
  }
  async renderPanel(this: Workbench, animate = true) {
    if (!this.inspectorMotion.open) return;
    // The count of what waits stays with its passage until it is counted again, so changing tabs never blanks it.
    this.optionsPanel?.dispose();
    this.optionsPanel = null;
    this.renderedOptions = '';
    this.conversation?.dispose();
    this.conversation = null;
    this.versionsPane?.dispose();
    this.versionsPane = null;
    this.answers?.dispose();
    this.answers = null;
    const replacement = el('div', 'inspector-body pane-body');
    replacement.id = 'inspector-tabpanel';
    replacement.setAttribute('role', 'tabpanel');
    replacement.setAttribute('aria-labelledby', `inspector-tab-${this.tab}`);
    this.inspectorBody.replaceWith(replacement);
    this.inspectorBody = replacement;
    if (this.active && this.edition && this.activeState?.segment.segment_id !== this.active)
      await this.activate(this.active, false);
    if (replacement !== this.inspectorBody || !this.inspectorMotion.open) return;
    const binding = this.binding();
    if (binding !== this.renderedPanel) {
      this.renderedPanel = binding;
      if (animate)
        requestAnimationFrame(() => {
          if (replacement.isConnected && replacement.childElementCount && this.inspectorMotion.open)
            replacement.animate({opacity: [0.45, 1]}, motion('fast'));
        });
    }
    this.renderedState = stateKey(this.activeState);
    this.answersKey = '';
    this.inspector.inert = false;
    this.inspector.dataset.tab = this.tab;
    this.syncInspector();
    if (!this.active || !this.edition || !this.activeState) {
      this.dropCounter();
      replacement.append(el('p', 'pane-empty', 'Select a passage to inspect it.'));
      return;
    }
    if (this.tab === 'review') {
      this.dropCounter();
      await this.reviewTab();
      return;
    }
    if (this.tab === 'options') this.optionsTab();
    else if (this.tab === 'words') this.wordsTab();
    else await this.historyTab();
    if (replacement === this.inspectorBody) this.countWaiting();
  }
  /** Words and History count what waits from the passage's conversation too (#403), kept out of sight: hidden and never
   * placed in the page, it marks nothing as seen and does not poll. It counts again when what the conversation shows of
   * the passage changes (activate), when the passage's notes do (refreshNoteCounts), and each time the inspector opens. */
  countWaiting(this: Workbench) {
    const id = this.active,
      eid = this.edition?.translation_edition_id,
      state = this.activeState,
      project = this.project?.project.project_id;
    if (!id || !eid || !state || !project) {
      this.dropCounter();
      return;
    }
    const key = JSON.stringify([project, eid, id, conversationSignature(state)]);
    if (this.counter && this.counterKey === key) return;
    this.dropCounter();
    const counter = new PassageConversation(this.conversationHost(project, eid, id, false), state);
    counter.root.hidden = true;
    this.counter = counter;
    this.counterKey = key;
    void counter.mount();
  }
  dropCounter(this: Workbench) {
    this.counter?.dispose();
    this.counter = null;
    this.counterKey = '';
  }
  /** The header names the passage and its translation, the tabs count what each holds, and the footer carries Ready. */
  syncInspector(this: Workbench) {
    const id = this.active,
      state = this.shownState(id),
      eid = this.edition?.translation_edition_id;
    this.inspectorTitle.textContent = id ? passageLabel(id) : 'Passage inspector';
    // The translation line follows the text as it is typed.
    const live = id ? this.sessions.get(id)?.node : undefined,
      liveText = live?.isConnected ? readText(live) : undefined;
    this.inspectorContext.textContent =
      liveText !== undefined
        ? liveText || 'Not translated yet'
        : state
          ? (state.draft?.text ?? state.head?.target_text ?? '') || 'Not translated yet'
          : '';
    // What waits for you is one count on every tab (#403): the open threads of the passage's conversation, which the
    // Review tab lists and Words and History count out of sight (countWaiting). Nothing shows until it has counted.
    const summary = this.summary?.segmentId === id && this.summary.editionId === eid ? this.summary : null;
    const notes = id && this.noteCountEdition === eid ? this.noteCounts.get(id) : undefined;
    const waiting = summary ? summary.yours + summary.translator + summary.open : 0;
    const counts: Record<InspectorTab, number> = {
      options: state?.ready ? 0 : (state?.options?.length ?? 0),
      review: state?.ready ? 0 : waiting,
      words: 0,
      history: state?.head?.revision ?? 0
    };
    // Each count says what it counts where you point at it (#420): the gutter's ◆ counts findings, Review what is open.
    const units: Record<InspectorTab, string> = {
      options: counts.options ? count(counts.options, 'other wording') : '',
      review: summary && counts.review ? `${openItems(summary.kinds)} open` : '',
      words: '',
      history: counts.history ? count(counts.history, 'accepted revision') : ''
    };
    for (const [tab, control] of this.tabs) {
      const selected = tab === this.tab;
      control.setAttribute('aria-selected', String(selected));
      control.tabIndex = selected ? 0 : -1;
      const badge = control.querySelector<HTMLElement>('.tab-count')!;
      badge.textContent = counts[tab] ? String(counts[tab]) : '';
      badge.dataset.tooltip = units[tab];
      control.setAttribute(
        'aria-label',
        units[tab]
          ? `${control.querySelector('.tab-label')!.textContent} · ${units[tab]}`
          : control.querySelector('.tab-label')!.textContent!
      );
    }
    const draft = acceptsDraft(this.tab) ? state?.ready_draft : null;
    const acceptsOnReady = !!state && this.acceptsOnReady(state, liveText),
      linksFirst = !!state && this.linksFirst(state);
    this.readyButton.textContent = draft
      ? draft.status === 'needs_links'
        ? 'Check word links'
        : 'Accept and mark Ready'
      : linksFirst
        ? 'Link words'
        : state?.ready
          ? 'Reopen review'
          : 'Mark Ready';
    this.readyButton.classList.toggle('primary', !state?.ready);
    this.readyButton.classList.toggle('quiet', !!state?.ready);
    this.syncFoot(state, summary, notes?.open ?? 0, acceptsOnReady, linksFirst);
    const enabled = draft
      ? draft.status === 'ready' || (draft.status === 'needs_links' && !!state?.source_tokens)
      : linksFirst || !!state?.head || acceptsOnReady;
    this.readyButton.disabled = !enabled || this.readyFlow.busy(eid, id);
    this.readyButton.title =
      state && !draft && !state.head && !acceptsOnReady
        ? 'Accept an aligned translation revision before marking Ready.'
        : '';
    this.pin.hidden = !this.layout.crowded;
    this.pin.setAttribute('aria-pressed', String(this.layout.pinned));
    this.previous.disabled = !id || !this.viewport?.neighbour(id, -1);
    this.next.disabled = !id || !this.viewport?.neighbour(id, 1);
    this.edge.setAttribute('aria-valuenow', String(Math.round(this.layout.width)));
  }
  /** The passage state the inspector shows: the active passage's, or, while a save has set that aside to be read again, the one last inspected. */
  shownState(this: Workbench, id = this.active) {
    return [this.activeState, this.inspected].find(value => value?.segment.segment_id === id) ?? null;
  }
  /** Where the passage stands, in a heading, and what Mark Ready will do, in a sentence (passage_ready.ts). */
  syncFoot(
    this: Workbench,
    state: SegmentState | null,
    summary: PassageSummary | null,
    notes: number,
    acceptsOnReady: boolean,
    linksFirst: boolean
  ) {
    const fix = state?.fix,
      active = !!fix && ['queued', 'running', 'paused', 'blocked', 'failed'].includes(fix.state ?? '');
    const draft = acceptsDraft(this.tab) ? (state?.ready_draft ?? null) : null;
    const words = footWords(state, summary, {
      draft,
      acceptsOnReady,
      notes,
      complete: !!this.viewport && this.readyViewComplete === this.viewport
    });
    const {head, working} = words,
      sentence = linksFirst
        ? 'Link its words and accept the revision in Words before marking Ready.'
        : words.sentence;
    this.footStanding.textContent = head;
    this.footStanding.dataset.working = String(working);
    if (this.footSentence.textContent !== sentence) this.footSentence.textContent = sentence;
    // Options holds only the wordings and Mark Ready, with a line on what Mark Ready waits for when a chosen wording
    // still needs its words linked.
    const options = this.tab === 'options';
    this.footStanding.hidden = options || !head;
    this.footSentence.hidden = (options && !draft && !linksFirst) || !sentence;
    this.reviseButton.hidden =
      options || !!draft || !state?.head || state.ready || active || !fix?.review_event_id;
    this.reviseButton.textContent =
      fix?.stage === 'fix_limit' ? 'Allow another round' : 'Ask the translator to revise';
    // A person's own edit starts no review, so the passage offers one: of the accepted wording, never of a draft.
    this.reviewButton.hidden =
      options ||
      !!draft ||
      !state?.head ||
      state.ready ||
      active ||
      state.review_request !== 'available' ||
      (!!state.draft && state.draft.text !== state.head.target_text);
    this.fixControl.hidden = options || !active || !fix?.job_id;
    this.fixControl.textContent =
      fix?.state === 'paused'
        ? 'Resume'
        : fix?.state === 'failed' || fix?.state === 'blocked'
          ? 'Try again'
          : 'Pause';
  }
  async footerReady(this: Workbench, advance = true) {
    const id = this.active,
      state = this.shownState(id);
    if (!id || !state) return;
    const option = acceptsDraft(this.tab) ? state.ready_draft : null;
    if (!option && this.linksFirst(state)) {
      await this.openTab('words', id, this.edition!.translation_edition_id, 'alignment', false);
      return;
    }
    if (option && state.draft) {
      if (option.status === 'ready') {
        await this.readyFlow.mark(id, advance, {
          revision: state.head?.revision ?? 0,
          sequence: state.draft.sequence,
          alignment_request_id: option.alignment_request_id
        });
      } else if (option.status === 'needs_links' && state.source_tokens && !this.readyButton.disabled) {
        const eid = this.edition?.translation_edition_id;
        this.readyButton.disabled = true;
        try {
          await this.flush();
          if (!eid || this.edition?.translation_edition_id !== eid || this.active !== id) return;
          // A flush that saved pending edits moved the draft on: ask for links on the draft as it now stands (#374).
          const session = this.sessions.get(id);
          const sequence = Math.max(session?.sequence ?? 0, state.draft.sequence),
            revision = Math.max(session?.revision ?? 0, state.head?.revision ?? 0);
          await api(`/editions/${eid}/segments/${id}/alignment-proposals`, 'POST', {
            operation_id: operation(),
            expected_sequence: sequence,
            expected_parent_revision: revision,
            expected_source_snapshot_id: state.source_tokens.token_snapshot_id
          });
          if (this.edition?.translation_edition_id === eid && this.active === id) await this.activate(id);
        } finally {
          this.syncInspector();
        }
      }
      return;
    }
    // The foot already says what Ready keeps.
    await this.readyFlow.mark(id, advance);
  }
  togglePin(this: Workbench) {
    this.layout.pinned = !this.layout.pinned;
  }
  async stepPassage(this: Workbench, direction: number) {
    const id = this.active,
      next = id ? this.viewport?.neighbour(id, direction) : undefined;
    if (!next || !this.viewport) return;
    await this.sessions.get(id!)?.flush();
    await this.viewport.reveal(next, 'target', direction < 0);
    await this.activate(next);
  }
  /** The inspector's one width: drag its edge, or focus the edge and use ← and → (Shift for larger steps), Home and End. It is saved as the inspector-width parameter. */
  resizeEdge(this: Workbench, edge: HTMLElement) {
    edge.setAttribute('role', 'separator');
    edge.setAttribute('aria-orientation', 'vertical');
    edge.setAttribute('aria-label', 'Inspector width');
    edge.setAttribute('aria-controls', 'passage-inspector');
    edge.tabIndex = 0;
    const limits = () => {
      const parameter = this.appearance.parameters.find(p => p.key === 'inspector-width');
      return [parameter?.minimum ?? 280, parameter?.maximum ?? 640];
    };
    const clamp = (value: number) => {
      const [min, max] = limits();
      return Math.round(Math.min(max, Math.max(min, value)));
    };
    const preview = (value: number) => {
      document.documentElement.style.setProperty('--inspector-width', clamp(value) + 'px');
      this.layout.update();
    };
    edge.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      event.preventDefault();
      edge.setPointerCapture(event.pointerId);
      edge.dataset.dragging = 'true';
      const from = this.layout.width,
        start = event.clientX;
      const move = (next: PointerEvent) => preview(from + start - next.clientX);
      const end = () => {
        edge.removeEventListener('pointermove', move);
        edge.removeEventListener('pointerup', end);
        edge.removeEventListener('pointercancel', end);
        delete edge.dataset.dragging;
        this.appearance.adjust('inspector-width', clamp(this.layout.width));
      };
      edge.addEventListener('pointermove', move);
      edge.addEventListener('pointerup', end);
      edge.addEventListener('pointercancel', end);
    });
    edge.addEventListener('keydown', event => {
      const [min, max] = limits(),
        step = event.shiftKey ? 64 : 16,
        width = this.layout.width;
      const value =
        event.key === 'ArrowLeft'
          ? width + step
          : event.key === 'ArrowRight'
            ? width - step
            : event.key === 'Home'
              ? min
              : event.key === 'End'
                ? max
                : null;
      if (value === null) return;
      event.preventDefault();
      this.appearance.adjust('inspector-width', clamp(value));
    });
    document.addEventListener('kanava:after-appearance', () => {
      const [min, max] = limits();
      edge.setAttribute('aria-valuemin', String(min));
      edge.setAttribute('aria-valuemax', String(max));
    });
  }
  /** Options: the other wordings offered for the accepted wording (passage_options.ts). Resting on one shows it in the
   * passage; choosing one makes it the working draft, as an edit that undo steps back from. */
  optionsTab(this: Workbench) {
    const eid = this.edition!.translation_edition_id,
      id = this.active!,
      state = this.activeState!;
    const panel = new OptionsPanel(
      {
        language: this.edition!.target_language,
        current: () => {
          const live = this.sessions.get(id)?.node;
          return live?.isConnected
            ? readText(live)
            : (this.shownState(id)?.draft?.text ?? this.shownState(id)?.head?.target_text ?? '');
        },
        preview: text => this.previewWording(id, eid, text),
        take: optionId => this.chooseOption(id, eid, optionId)
      },
      state
    );
    this.optionsPanel = panel;
    this.renderedOptions = optionsKey(state);
    this.inspectorBody.append(panel.root);
  }
  /** A wording shown in the passage in place of its own while an option is pointed at, its changed words marked. The
   * passage itself is left as it is, hidden under it, so its caret, draft and undo stay untouched; typing ends it. */
  previewWording(this: Workbench, id: number, eid: string, text: string | null) {
    const wrap = this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${id}"] .target-wrap`),
      target = wrap?.querySelector<HTMLElement>('.target-text.editable');
    wrap?.querySelector('.option-preview')?.remove();
    if (!wrap || !target) return;
    if (text === null || this.edition?.translation_edition_id !== eid) {
      delete wrap.dataset.previewing;
      return;
    }
    const preview = el('div', 'target-text option-preview');
    preview.lang = target.lang;
    preview.setAttribute('aria-hidden', 'true');
    preview.append(...markedWording(readText(target), text, 'option-preview-changed'));
    target.after(preview);
    wrap.dataset.previewing = 'true';
    target.addEventListener('input', () => this.previewWording(id, eid, null), {once: true});
  }
  /** Take an option as the working draft: the guards are the draft and revision this editor holds once its edits are
   * saved, so a newer draft from elsewhere is refused (passage_options.py). */
  async chooseOption(this: Workbench, id: number, eid: string, optionId: string | null) {
    const session = await this.editableSession(id, eid);
    await session.flush();
    if (session.conflicted) throw new Error('Resolve the draft conflict before choosing another wording.');
    if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session)
      throw new Error('The edition changed. Reopen this passage in its original edition.');
    const draft = await takeOption(eid, id, optionId, {
      sequence: session.sequence,
      revision: session.revision
    });
    if (this.edition?.translation_edition_id === eid && this.sessions.get(id) === session) {
      session.replace(draft);
      if (this.active === id) await this.activate(id);
    }
  }
  /** Review: the passage conversation (passage_conversation.ts). Suggestions keep the draft session's guards. */
  async reviewTab(this: Workbench) {
    const project = this.project!.project.project_id,
      eid = this.edition!.translation_edition_id,
      id = this.active!,
      state = this.activeState!;
    const conversation = new PassageConversation(this.conversationHost(project, eid, id), state);
    this.conversation = conversation;
    if (this.hasGoldenEvidence())
      this.inspectorBody.append(
        button(
          'Golden Edition readings',
          () => this.openSourceEvidence(id, state.segment.source_text),
          'quiet golden-source-link'
        )
      );
    this.inspectorBody.append(conversation.root);
    if (this.noteIntent) {
      conversation.show(this.noteIntent);
      this.noteIntent = '';
    }
    await conversation.mount();
    if (this.composeIntent && this.conversation === conversation) {
      const intent = this.composeIntent;
      this.composeIntent = false;
      conversation.focusComposer(intent === true ? undefined : intent);
    }
  }
  /** What a passage's conversation asks of the workbench. Counting out of sight (countWaiting), it marks no words. */
  conversationHost(
    this: Workbench,
    project: string,
    eid: string,
    id: number,
    shown = true
  ): ConversationHost {
    return {
      projectId: project,
      editionId: eid,
      libraryId: this.appearance.libraryId,
      segmentId: id,
      prepare: async () => {
        await this.flush();
        if (this.project?.project.project_id !== project || this.edition?.translation_edition_id !== eid)
          throw new Error('Draft retained. Reopen its project and edition to send it.');
      },
      decide: (proposalId, decision) => this.decideSuggestion(id, eid, proposalId, decision),
      useMemory: (recordId, seen) => this.useMemorySuggestion(id, eid, recordId, seen),
      changed: fresh => this.takeState(id, eid, fresh),
      summarized: summary => {
        this.summary = summary;
        this.syncInspector();
      },
      allNotes: async () => {
        await this.projectNotes();
      },
      references: async () => {
        await this.openFullscreen('references');
      },
      notes: this.noteTools(),
      currentPassage: async () => {
        if (this.edition?.translation_edition_id === eid) await this.viewport?.reveal(id, 'target', false);
      },
      highlight: shown
        ? spans => {
            if (this.active === id && this.edition?.translation_edition_id === eid)
              this.highlightThread(spans);
          }
        : undefined,
      // An answered point changes what the gutter and Contents count.
      answered: () => {
        if (this.edition?.translation_edition_id === eid) {
          void this.viewport?.refreshMounted().catch(() => {});
          this.scheduleRailRefresh();
        }
      }
    };
  }
  async decideSuggestion(
    this: Workbench,
    id: number,
    eid: string,
    proposalId: string,
    decision: 'accept' | 'decline'
  ) {
    let session: DraftSession | undefined;
    if (decision === 'accept') {
      session = await this.editableSession(id, eid);
      await session.flush();
      if (session.conflicted) throw new Error('Resolve the draft conflict before accepting a suggestion.');
      if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session)
        throw new Error('The edition changed. Reopen this suggestion in its original edition.');
    }
    const result = await api<{draft: Draft | null}>('/proposals/decide', 'POST', {
      operation_id: operation(),
      client_id: clientId,
      proposal_ids: [proposalId],
      decision
    });
    if (
      result.draft &&
      session &&
      this.edition?.translation_edition_id === eid &&
      this.sessions.get(id) === session
    ) {
      session.replace(result.draft);
      if (this.active === id) await this.activate(id);
    }
  }
  /** Translation memory: take one offered earlier wording as a guarded working draft (carry_forward.py). The guards are the
   * draft and revision the suggestion was compared with, as this editor holds them; a newer draft from anywhere else is refused. */
  async useMemorySuggestion(
    this: Workbench,
    id: number,
    eid: string,
    recordId: string,
    seen: {sequence: number; revision: number}
  ) {
    const session = await this.editableSession(id, eid);
    await session.flush();
    if (session.conflicted) throw new Error('Resolve the draft conflict before using the earlier wording.');
    if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session)
      throw new Error('The edition changed. Reopen this passage in its original edition.');
    if (session.sequence !== seen.sequence || session.revision !== seen.revision)
      throw new Error(
        'This passage changed since the earlier wording was offered. Check the current wording, then choose again.'
      );
    const draft = await api<Draft>(`/editions/${eid}/segments/${id}/memory-suggestions`, 'POST', {
      operation_id: operation(),
      record_id: recordId,
      client_id: clientId,
      expected_sequence: seen.sequence,
      expected_parent_revision: seen.revision
    });
    if (this.edition?.translation_edition_id === eid && this.sessions.get(id) === session) {
      session.replace(draft);
      if (this.active === id) await this.activate(id);
    }
  }
  /** One more round from the foot: the translator revises from the current review's findings and the reviewer checks it. */
  async requestFix(this: Workbench) {
    const id = this.active,
      eid = this.edition?.translation_edition_id,
      current = this.shownState(id);
    if (!id || !eid || !current) return;
    const session = this.sessions.get(id);
    if (session) await session.flush();
    if (
      session?.conflicted ||
      this.edition?.translation_edition_id !== eid ||
      !current.head ||
      !current.fix?.review_event_id
    ) {
      throw new Error('Open the current, accepted revision before requesting a fix.');
    }
    const path = `/editions/${eid}/segments/${id}`,
      latest = await api<SegmentState>(path);
    if (
      this.edition?.translation_edition_id !== eid ||
      this.active !== id ||
      latest.head?.revision !== current.head.revision ||
      latest.fix?.review_event_id !== current.fix.review_event_id
    ) {
      throw new Error('The passage or review changed. Open the current review before requesting a fix.');
    }
    this.reviseButton.disabled = true;
    try {
      await api(path + '/fix', 'POST', {
        operation_id: operation(),
        expected_revision: current.head.revision,
        expected_draft_sequence: latest.draft?.sequence ?? 0,
        review_event_id: current.fix.review_event_id
      });
    } finally {
      this.reviseButton.disabled = false;
    }
    if (this.project) void this.pollProcessing().catch(report);
    await this.conversation?.refresh();
  }
  /** A newer state of the shown passage. A review that arrives while the tab is open updates the counts and the foot.
   * After a save has set the active passage's state aside to be read again, the shown state still follows, so the foot
   * and its controls agree. */
  takeState(this: Workbench, id: number, eid: string, fresh: SegmentState) {
    if (this.active !== id || this.edition?.translation_edition_id !== eid) return;
    const newer = (current: SegmentState | null) =>
      !current ||
      current.segment.segment_id !== id ||
      ((fresh.head?.revision ?? 0) >= (current.head?.revision ?? 0) &&
        (fresh.draft?.sequence ?? 0) >= (current.draft?.sequence ?? 0));
    if (this.activeState?.segment.segment_id === id && newer(this.activeState)) this.activeState = fresh;
    if (newer(this.inspected)) this.inspected = fresh;
    this.syncInspector();
  }
  /** A review of the accepted wording, when asked: a person's own edit starts none. */
  async requestReview(this: Workbench) {
    const id = this.active,
      eid = this.edition?.translation_edition_id;
    if (!id || !eid || !this.shownState(id)?.head) return;
    const session = this.sessions.get(id);
    if (session) await session.flush();
    if (this.edition?.translation_edition_id !== eid || this.active !== id) return;
    this.reviewButton.disabled = true;
    try {
      await api(`/editions/${eid}/segments/${id}/review`, 'POST');
    } finally {
      this.reviewButton.disabled = false;
    }
    if (this.project) void this.pollProcessing().catch(report);
    // The Review tab reads the passage again itself; on another tab the foot still has to follow.
    if (this.conversation) await this.conversation.refresh();
    else this.takeState(id, eid, await api<SegmentState>(`/editions/${eid}/segments/${id}`));
  }
  /** Pause, resume or retry the passage's correction round. */
  async controlFix(this: Workbench) {
    const fix = this.shownState()?.fix;
    if (!fix?.job_id) return;
    const action =
      fix.state === 'paused'
        ? 'resume'
        : fix.state === 'failed' || fix.state === 'blocked'
          ? 'retry'
          : 'pause';
    await api(`/jobs/${fix.job_id}/control`, 'POST', {action});
    if (this.project) void this.pollProcessing().catch(report);
    await this.conversation?.refresh();
  }
  /** N: the Review tab, with its new thread field focused; with words selected, the note is about them. */
  async composeThread(this: Workbench, id: number, eid: string, anchor?: NoteAnchor | null) {
    if (this.inspectorMotion.open && this.tab === 'review' && this.active === id && this.conversation) {
      this.conversation.focusComposer(anchor);
      return;
    }
    this.composeIntent = anchor ?? true;
    await this.openTab('review', id, eid, '', false);
    if (this.composeIntent && this.conversation && this.active === id) {
      const intent = this.composeIntent;
      this.composeIntent = false;
      this.conversation.focusComposer(intent === true ? undefined : intent);
    }
  }
  /** A new note in the Review tab, about the words selected in the passage now, if there are any. */
  async newNote(this: Workbench, id: number, eid: string) {
    const live = !!getSelection()?.toString().trim();
    await this.composeThread(id, eid, live ? await this.selectionAnchor(id, eid).catch(() => null) : null);
  }
  /** The selection bubble's Note: the passage the selection is in, with the selected words as the note's anchor. */
  async noteOnSelection(this: Workbench) {
    const id = this.selectionSegment,
      eid = this.edition?.translation_edition_id;
    if (!id || !eid || this.selectionEdition !== eid) return;
    const anchor = await this.selectionAnchor(id, eid);
    this.bubble.hide();
    if (this.active !== id) await this.activate(id, false);
    await this.composeThread(id, eid, anchor);
  }
  /** The words selected in a passage as a new note's anchor, checked against the passage as saved: offsets in the
   * Tibetan, or in the translation's working draft or accepted revision. Null when the selection no longer matches. */
  async selectionAnchor(this: Workbench, id: number, eid: string): Promise<NoteAnchor | null> {
    const selected = this.selected,
      side = this.selectedSide;
    if (!selected?.text.trim() || this.selectionSegment !== id || this.selectionEdition !== eid) return null;
    await this.flush();
    const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`);
    const text =
      side === 'source' ? state.segment.source_text : (state.draft?.text ?? state.head?.target_text ?? '');
    if (this.selectionBase !== text || (side === 'target' && !state.draft && !state.head)) return null;
    return {
      side,
      start: selected.start,
      end: selected.end,
      text: selected.text,
      revision: state.head?.revision ?? null,
      draft_sequence: side === 'target' ? (state.draft?.sequence ?? null) : null
    };
  }
  /** Marks the words a thread is about in the active passage, where they still read as they did. */
  highlightThread(this: Workbench, spans: AnchorSpan[] | null) {
    if (typeof Highlight === 'undefined' || !CSS.highlights) return;
    const row = this.active ? this.scroll.querySelector(`[data-segment="${this.active}"]`) : null;
    const ranges = (spans ?? []).flatMap(span => {
      const node = row?.querySelector<HTMLElement>(`[data-side="${span.side}"]`);
      if (!node) return [];
      const text = readText(node),
        chars = Array.from(text);
      if (chars.slice(span.start, span.end).join('') !== span.text || span.start >= span.end) return [];
      const range = document.createRange();
      range.setStart(...textPoint(node, span.start));
      range.setEnd(...textPoint(node, span.end));
      return [range];
    });
    if (ranges.length) CSS.highlights.set('kanava-note', new Highlight(...ranges));
    else CSS.highlights.delete('kanava-note');
  }
  /** The selection in the active passage. A selection made before the passage's text changed has no counterpart. */
  wordsSelection(this: Workbench, state: SegmentState): WordsSelection | null {
    const selected = this.selected;
    if (
      !selected ||
      this.selectionSegment !== this.active ||
      this.selectionEdition !== this.edition?.translation_edition_id
    )
      return null;
    const base =
      this.selectedSide === 'source'
        ? state.segment.source_text
        : (state.draft?.text ?? state.head?.target_text ?? '');
    return this.selectionBase === base
      ? {text: selected.text, side: this.selectedSide, start: selected.start, end: selected.end}
      : {text: selected.text, side: this.selectedSide, start: -1, end: -1};
  }
  words(this: Workbench, state: SegmentState) {
    const selection = this.wordsSelection(state),
      answers = selectionAnswers({
        editionId: this.edition!.translation_edition_id,
        textVersionId: this.edition!.text_version_id,
        segmentId: this.active!,
        state,
        selection,
        addTerm: (tibetan, english) => this.addTerm(tibetan, english),
        catalogue: () => this.openSettings('dictionaries').then(() => {}),
        open: entry => this.openOrigin(entry)
      });
    this.answersKey = selection
      ? `${selection.side}:${selection.start}:${selection.end}:${selection.text}`
      : '';
    return answers;
  }
  /** Words leads with what applies to the passage (weak spots E3): the selection, the glossary terms, earlier
   * translations and the word links; the dictionaries, research and phonetics follow. A section with nothing to show is
   * hidden, and every section is named the same way: a noun, with its count. */
  wordsTab(this: Workbench) {
    const state = this.activeState!,
      answers = this.words(state);
    this.answers = answers;
    this.renderedTerms = termsKey(state);
    const groups = state.draft ? (state.draft.alignment ?? []) : (state.head?.alignment ?? []);
    this.inspectorBody.append(
      answers.selection,
      passageTerms(state.terms ?? [], answers.tibetan, answers.english),
      answers.memory,
      this.wordsSection('alignment', `Alignment · ${count(groups.length, 'link')}`, body => {
        const editor = el('div', 'alignment-editor');
        body.append(editor);
        this.alignmentPanel(editor);
      }),
      answers.lookup,
      this.wordsSection('research', 'Research', body => this.researchPanel(body)),
      this.phoneticsSection()
    );
    const focus = this.wordsFocus
      ? this.inspectorBody.querySelector<HTMLElement>(`.words-${this.wordsFocus}`)
      : null;
    if (focus)
      requestAnimationFrame(() => {
        if (focus.isConnected)
          focus.scrollIntoView({block: this.wordsFocus === 'research' ? 'nearest' : 'start'});
      });
  }
  /** A Words section that builds its contents the first time it opens. */
  wordsSection(
    this: Workbench,
    kind: 'research' | 'alignment' | 'phonetics',
    label: string,
    mount: (body: HTMLElement) => void
  ) {
    const details = el('details', `pane-section words-section words-${kind}`),
      body = el('div', 'words-section-body');
    let mounted = false;
    details.append(el('summary', 'pane-section-label', label), body);
    const build = () => {
      if (details.open && !mounted) {
        mounted = true;
        mount(body);
      }
    };
    details.addEventListener('toggle', () => {
      build();
      if (details.open) this.wordsFocus = kind;
      else if (this.wordsFocus === kind)
        this.wordsFocus = this.inspectorBody.querySelector('.words-alignment[open]') ? 'alignment' : '';
      this.syncPairControls();
    });
    details.open = this.wordsFocus === kind;
    build();
    return details;
  }
  /** Phonetics opens as Alignment and Research do: a section that builds its editor the first time it opens (cohesion C7). */
  phoneticsSection(this: Workbench) {
    const edition = this.edition!,
      segment = this.active!;
    return this.wordsSection('phonetics', 'Phonetics', body => {
      const root = el('div', 'phonetic-workbench');
      body.append(root);
      void phoneticEditor(
        root,
        this.appearance.libraryId,
        edition.source_edition_id,
        edition.text_version_id,
        segment,
        async () => {
          if (
            this.edition?.translation_edition_id !== edition.translation_edition_id ||
            this.active !== segment
          )
            return;
          await this.viewport?.refresh();
        }
      ).catch(report);
    });
  }
  mappingStep(this: Workbench, direction: number) {
    if (this.tab !== 'words' || !this.inspectorMotion.open) return;
    const section = this.inspectorBody.querySelector<HTMLDetailsElement>('.words-alignment');
    if (!section) return;
    if (!section.open) {
      section.open = true;
      section.dispatchEvent(new Event('toggle'));
    }
    this.inspectorBody
      .querySelector('.mapping-navigation')
      ?.dispatchEvent(new CustomEvent('kanava-mapping-step', {detail: direction}));
  }
  scheduleWords(this: Workbench) {
    clearTimeout(this.wordsTimer);
    this.wordsTimer = window.setTimeout(() => this.refreshWords(), 120);
  }
  /** A new selection in the active passage replaces the answers, without rebuilding the rest of Words. */
  refreshWords(this: Workbench, termsChanged = false) {
    const state = this.activeState;
    if (
      !this.inspectorMotion.open ||
      this.tab !== 'words' ||
      !this.answers?.selection.isConnected ||
      !state ||
      state.segment.segment_id !== this.active ||
      (!termsChanged && this.selectionSegment !== this.active)
    )
      return;
    const selection = this.wordsSelection(state),
      key = selection ? `${selection.side}:${selection.start}:${selection.end}:${selection.text}` : '',
      moved = key !== this.answersKey;
    if (!moved && !termsChanged) return;
    this.renderedTerms = termsKey(state);
    const previous = this.answers,
      answers = this.words(state);
    this.answers = answers;
    previous.selection.replaceWith(answers.selection);
    previous.memory.replaceWith(answers.memory);
    previous.lookup.replaceWith(answers.lookup);
    previous.dispose();
    this.inspectorBody
      .querySelector('.words-terms')
      ?.replaceWith(passageTerms(state.terms ?? [], answers.tibetan, answers.english));
    // Words for a link are chosen on the passage text itself: an open alignment editor takes the new selection (E3).
    if (selection && moved)
      this.inspectorBody
        .querySelector('.alignment-editor')
        ?.dispatchEvent(new Event('kanava-text-selection'));
  }
  async refreshMapping(this: Workbench, id: number) {
    await this.sessions.get(id)?.flush();
    await this.activate(id, false);
    if (this.active === id && this.inspectorMotion.open) {
      this.wordsFocus = 'alignment';
      await this.renderPanel();
    }
  }
  /** Adds a selection as a glossary term: the Glossary view opens with both words in its quick entry. */
  async addTerm(this: Workbench, tibetan: string, english: string) {
    if (!this.project || !this.edition) return;
    const overview = await api<{
      selected_id: string | null;
      collections: {id: string; kind: string; editable: boolean; active: boolean}[];
    }>(
      `/projects/${this.project.project.project_id}/glossary?edition_id=${this.edition.translation_edition_id}`
    );
    const destination = overview.collections.find(
      c => c.id === overview.selected_id && c.kind === 'glossary' && c.editable && c.active
    );
    if (destination) {
      const key = `kanava-glossary-quick:${this.appearance.libraryId}:${clientId}:${destination.id}`;
      let quick: {cells?: string[]; attempt?: unknown} | null = null;
      try {
        quick = JSON.parse(recoveryStorage.getItem(key) ?? 'null');
      } catch {
        /* The glossary keeps an unreadable entry for recovery. */
      }
      if (quick?.attempt || quick?.cells?.some(value => value))
        notify('Finish the word already in the glossary’s quick entry, then add this one.', true);
      else recoveryStorage.setItem(key, JSON.stringify({cells: [tibetan, english, '', '', '', '', '', '']}));
    }
    await this.openFullscreen('glossary');
    this.fullscreen?.body
      .querySelector<HTMLInputElement>('.glossary-quick-fields input[aria-label="English"]')
      ?.focus({preventScroll: true});
  }
  /** History: one timeline of the passage's versions, review rounds and decisions (translation_versions.ts, passage_history.ts). */
  async historyTab(this: Workbench) {
    const eid = this.edition!.translation_edition_id,
      id = this.active!,
      state = this.activeState;
    const pane = new TranslationVersionsPane(eid, id, {
      restore: revision => this.restoreRevision(id, eid, revision)
    });
    this.versionsPane = pane;
    this.inspectorBody.append(pane.root);
    const events = async () => {
      if (!state || state.segment.segment_id !== id) return;
      const revisions = await api<Revision[]>(`/editions/${eid}/segments/${id}/history`);
      if (this.versionsPane === pane)
        pane.setEvents(
          passageEvents(
            [...revisions].sort((a, b) => a.revision - b.revision),
            state
          )
        );
    };
    await Promise.all([pane.mount(), events().catch(report)]);
  }
  alignmentPanel(this: Workbench, container: HTMLElement) {
    const state = this.activeState;
    if (!this.edition || !this.active) return;
    const eid = this.edition.translation_edition_id,
      id = this.active;
    const live = this.sessions.get(id);
    if (
      !state ||
      (live &&
        (live.dirty ||
          live.composing ||
          live.conflicted ||
          readText(live.node) !== (state.draft?.text ?? state.head?.target_text ?? '')))
    ) {
      container.append(
        el('p', 'finding alignment-stale', 'The translation changed since its words were linked.'),
        button('Update alignment', () => this.refreshMapping(id), 'primary')
      );
      return;
    }
    const sourceIds = new Set<number>(),
      targetIds = new Set<number>();
    let groups: Alignment[] = structuredClone(
      state.draft ? (state.draft.alignment ?? []) : (state.head?.alignment ?? [])
    );
    const saveDraft = async () => {
      const session = await this.editableSession(id, eid);
      await session.flush();
      if (session.conflicted) throw new Error('Resolve the draft conflict before changing its alignment.');
      if (
        readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '') ||
        (session.sourceSnapshot !== (state.source_tokens?.token_snapshot_id ?? null) &&
          session.sourceSnapshot !== null)
      )
        throw new Error('The text or word grouping changed. Reopen Alignment before saving.');
      if (!state.source_tokens) throw new Error('Set the Tibetan word boundaries before linking words.');
      session.setAlignment(groups, state.source_tokens.token_snapshot_id);
      await session.flush();
      clearAlignmentHighlight();
    };
    if (
      this.selected &&
      this.selectionSegment === id &&
      this.selectionEdition === eid &&
      this.selectionBase ===
        (this.selectedSide === 'source'
          ? state.segment.source_text
          : (state.draft?.text ?? state.head?.target_text ?? ''))
    ) {
      const tokens =
          this.selectedSide === 'source' ? (state.source_tokens?.tokens ?? []) : state.target_tokens,
        chosen = this.selectedSide === 'source' ? sourceIds : targetIds;
      for (const token of tokens)
        if (token.kind !== 'whitespace' && token.start < this.selected.end && token.end > this.selected.start)
          chosen.add(token.token_id);
      for (const group of groups)
        if (
          (this.selectedSide === 'source' ? group.source_token_ids : group.target_token_ids).some(t =>
            chosen.has(t)
          )
        )
          for (const token of this.selectedSide === 'source'
            ? group.target_token_ids
            : group.source_token_ids)
            (this.selectedSide === 'source' ? targetIds : sourceIds).add(token);
    }
    const adoption = wordAdoption(state, async () => {
      const session = await this.editableSession(id, eid);
      await session.flush();
      if (session.conflicted) throw new Error('Resolve the draft conflict before adopting word groupings.');
      if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session)
        throw new Error('The edition changed. Reopen Alignment to adopt its word grouping.');
      const result = await api<{draft: Draft}>(
        `/editions/${eid}/segments/${id}/source-tokens/adopt`,
        'POST',
        {
          operation_id: operation(),
          client_id: clientId,
          expected_sequence: state.draft?.sequence ?? 0,
          expected_parent_revision: state.head?.revision ?? 0,
          expected_source_snapshot_id: state.source_tokens?.token_snapshot_id ?? null,
          expected_preference_version: state.source_token_preference_version,
          preferred_snapshot_id: state.preferred_source_snapshot_id
        }
      );
      if (this.edition?.translation_edition_id === eid && this.sessions.get(id) === session) {
        session.replace(result.draft);
        if (this.active === id) await this.activate(id);
      }
      notify('Word grouping adopted. Review the proposed alignment before saving a revision.');
    });
    if (adoption) container.append(adoption);
    container.append(
      el(
        'p',
        'muted',
        'Select Tibetan and translation words, in the passage or below, then link them. Every word needs one link.'
      )
    );
    const banks = el('div', 'token-banks');
    const relationships = el('div', 'relationships');
    const renderTokens = (tokens: Token[], chosen: Set<number>, label: string, tibetan: boolean) => {
      const section = el('section');
      section.append(el('h3', 'eyebrow', label));
      const bank = el('div', 'token-bank' + (tibetan ? ' tibetan' : ''));
      for (const token of tokens.filter(t => t.kind !== 'whitespace')) {
        const b = button(
          token.text,
          () => {
            if (chosen.has(token.token_id)) chosen.delete(token.token_id);
            else chosen.add(token.token_id);
            b.classList.toggle('selected', chosen.has(token.token_id));
            b.setAttribute('aria-pressed', String(chosen.has(token.token_id)));
          },
          'token'
        );
        b.dataset.tokenId = String(token.token_id);
        b.classList.toggle('selected', chosen.has(token.token_id));
        b.setAttribute('aria-pressed', String(chosen.has(token.token_id)));
        bank.append(b);
      }
      section.append(bank);
      return section;
    };
    banks.append(
      renderTokens(state.source_tokens?.tokens ?? [], sourceIds, 'Source', true),
      renderTokens(state.target_tokens, targetIds, 'Translation', false)
    );
    // Weak spots E3: words are chosen on the passage text as well as here. A selection in the passage takes the place of
    // the words chosen on its side and leaves the other side's, so: select the Tibetan, then the English, then link.
    container.addEventListener('kanava-text-selection', () => {
      const source = this.selectedSide === 'source',
        selected = this.selected,
        base = source ? state.segment.source_text : (state.draft?.text ?? state.head?.target_text ?? '');
      if (
        !selected ||
        this.selectionSegment !== id ||
        this.selectionEdition !== eid ||
        this.selectionBase !== base
      )
        return;
      const chosen = source ? sourceIds : targetIds;
      chosen.clear();
      for (const token of source ? (state.source_tokens?.tokens ?? []) : state.target_tokens)
        if (token.kind !== 'whitespace' && token.start < selected.end && token.end > selected.start)
          chosen.add(token.token_id);
      for (const chip of banks.querySelectorAll<HTMLElement>('.token')) {
        const on = (chip.closest('.token-bank.tibetan') ? sourceIds : targetIds).has(
          Number(chip.dataset.tokenId)
        );
        chip.classList.toggle('selected', on);
        chip.setAttribute('aria-pressed', String(on));
      }
    });
    const kind = select(
      ['lexical', 'punctuation', 'target_grammar', 'source_implicit', 'transliteration'].map(x => ({
        label: x.replaceAll('_', ' '),
        value: x
      })),
      'lexical'
    );
    const reason = input('', 'Reason for grammar or implicit meaning');
    const tag = select(
      ['name', 'mantra', 'unknown', 'untranslatable'].map(value => ({label: value, value})),
      'name'
    );
    const tagField = field('Transliteration use', tag);
    tagField.hidden = true;
    kind.onchange = () => (tagField.hidden = kind.value !== 'transliteration');
    const selectGroup = (group: Alignment) => {
      sourceIds.clear();
      targetIds.clear();
      group.source_token_ids.forEach(id => sourceIds.add(id));
      group.target_token_ids.forEach(id => targetIds.add(id));
      kind.value = group.kind;
      reason.value = group.reason ?? '';
      tag.value = group.transliteration_tag ?? 'name';
      tagField.hidden = group.kind !== 'transliteration';
      banks.replaceChildren(
        renderTokens(state.source_tokens?.tokens ?? [], sourceIds, 'Source', true),
        renderTokens(state.target_tokens, targetIds, 'Translation', false)
      );
    };
    const renderGroups = () => {
      relationships.replaceChildren();
      groups.forEach((group, index) => {
        const left = (state.source_tokens?.tokens ?? [])
          .filter(t => group.source_token_ids.includes(t.token_id))
          .map(t => t.text)
          .join(' ');
        const right = state.target_tokens
          .filter(t => group.target_token_ids.includes(t.token_id))
          .map(t => t.text)
          .join(' ');
        const item = el('div', 'relationship');
        item.append(
          el('span', 'tibetan', left || '∅'),
          el('span', 'mapping-arrow', '↔'),
          el('span', '', right || '∅'),
          button('Edit link', () => navigation.show(index), 'quiet'),
          button(
            'Remove',
            async () => {
              groups.splice(index, 1);
              await saveDraft();
              renderGroups();
            },
            'quiet'
          )
        );
        if (group.reason) item.title = group.reason;
        relationships.append(item);
      });
      navigation.refresh();
    };
    const navigation = mappingNavigation(
      state,
      () => groups,
      () => {
        const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
        const source = row?.querySelector<HTMLElement>('.source-text'),
          target = row?.querySelector<HTMLElement>('.target-text');
        return source && target ? {source, target} : null;
      },
      () =>
        this.edition?.translation_edition_id === eid &&
        this.active === id &&
        !this.sessions.get(id)?.composing &&
        !this.sessions.get(id)?.dirty,
      selectGroup
    );
    const link = button(
      'Link selected words',
      async () => {
        if (!sourceIds.size && !targetIds.size) return;
        groups = groups.filter(
          g =>
            !g.source_token_ids.some(t => sourceIds.has(t)) && !g.target_token_ids.some(t => targetIds.has(t))
        );
        groups.push({
          source_token_ids: [...sourceIds].sort((a, b) => a - b),
          target_token_ids: [...targetIds].sort((a, b) => a - b),
          kind: kind.value as Alignment['kind'],
          reason: reason.value || null,
          transliteration_tag: kind.value === 'transliteration' ? tag.value : null,
          transliteration_profile_ref:
            kind.value === 'transliteration' ? state.transliteration_profile_ref : null
        });
        await saveDraft();
        sourceIds.clear();
        targetIds.clear();
        banks.querySelectorAll('.selected').forEach(x => {
          x.classList.remove('selected');
          x.setAttribute('aria-pressed', 'false');
        });
        renderGroups();
      },
      'primary'
    );
    const save = button(
      'Accept revision',
      async () => {
        const session = await this.editableSession(id, eid);
        await session.flush();
        if (session.conflicted) return;
        if (
          readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '') ||
          (session.sourceSnapshot !== (state.source_tokens?.token_snapshot_id ?? null) &&
            session.sourceSnapshot !== null)
        ) {
          await this.activate(id);
          throw new Error(
            'The translation changed. Check its updated word links before accepting the revision.'
          );
        }
        const draft = await api<Draft>(`/editions/${eid}/segments/${id}/draft`, 'PUT', {
          client_id: clientId,
          operation_id: operation(),
          expected_sequence: session.sequence,
          expected_parent_revision: session.revision,
          text: readText(session.node),
          source_token_snapshot_id: state.source_tokens?.token_snapshot_id,
          alignment: groups,
          marks: session.draft?.marks ?? [],
          origin: 'human',
          provenance_ref: null
        });
        session.replace(draft);
        if (draft.alignment_valid) {
          const result = await api<{revision: Pair; draft: Draft}>(
            `/editions/${eid}/segments/${id}/commit`,
            'POST',
            {
              operation_id: operation(),
              expected_sequence: draft.sequence,
              expected_parent_revision: session.revision,
              reason: 'Manual alignment review'
            }
          );
          session.replace(result.draft, result.revision);
          notify('Revision accepted.');
        } else notify(draft.diagnostics.map(d => d.message).join(' '), true);
        await this.activate(id);
      },
      'primary'
    );
    const proposals = alignmentProposals(eid, id, {
      prepare: async () => {
        const session = await this.editableSession(id, eid);
        await session.flush();
        if (session.conflicted) throw new Error('Resolve the draft conflict before requesting an alignment.');
        const fresh = await api<SegmentState>(`/editions/${eid}/segments/${id}`);
        if (!fresh.source_tokens) throw new Error('Define the source word grouping first.');
        await api(`/editions/${eid}/segments/${id}/alignment-proposals`, 'POST', {
          operation_id: operation(),
          expected_sequence: fresh.draft?.sequence ?? 0,
          expected_parent_revision: fresh.head?.revision ?? 0,
          expected_source_snapshot_id: fresh.source_tokens.token_snapshot_id
        });
      },
      decide: async (requestId, decision) => {
        const session = await this.editableSession(id, eid);
        await session.flush();
        if (session.conflicted) throw new Error('Resolve the draft conflict first.');
        const result = await api<{draft: Draft | null}>(`/alignment-proposals/${requestId}/decide`, 'POST', {
          operation_id: operation(),
          client_id: clientId,
          decision
        });
        if (
          result.draft &&
          this.edition?.translation_edition_id === eid &&
          this.sessions.get(id) === session
        ) {
          session.replace(result.draft);
          if (this.active === id) await this.activate(id);
        }
        notify(decision === 'accept' ? 'Suggested links saved to the draft.' : 'Suggested links declined.');
      }
    });
    container.append(proposals);
    container.append(
      navigation.root,
      banks,
      field('Kind of link', kind),
      field('Explanation', reason),
      tagField,
      link,
      relationships,
      save
    );
    renderGroups();
  }
  /** On Options, a chosen wording that Mark Ready cannot accept as it stands (a Word edition's draft): its words are
   * linked and its revision accepted in Words first, where Mark Ready leads instead (Link words). With word matching
   * off there are no words to link: Mark Ready accepts the draft itself, or waits for text to accept (#512). */
  linksFirst(this: Workbench, state: SegmentState) {
    return (
      this.tab === 'options' &&
      this.project?.pipeline.word_matching !== false &&
      !state.ready &&
      !state.ready_draft &&
      unacceptedDraft(state)
    );
  }
  /** Word matching off: Mark Ready on an edited passage first accepts the edit, which needs no word links. */
  acceptsOnReady(this: Workbench, state: SegmentState, liveText?: string) {
    if (state.ready || this.project?.pipeline.word_matching !== false) return false;
    // The inspector can offer Ready before autosave. The action still flushes and checks the saved draft.
    if (!state.head && this.edition?.purpose === 'readable' && liveText !== undefined)
      return !!liveText.trim();
    return !!state.draft;
  }
  /** Ready was saved or removed (passage_ready.ts): the row, the counts and, when advancing, the next passage follow. */
  async readySettled(
    this: Workbench,
    id: number,
    eid: string,
    state: SegmentState,
    ready: boolean,
    advance: boolean
  ) {
    if (this.edition?.translation_edition_id !== eid) return;
    this.readyChanges++;
    const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
    if (article) article.dataset.ready = String(ready);
    readyState(article?.querySelector('.ready-action') ?? null, ready);
    this.sessions.get(id)?.status.set({stage: stageOf(ready, !!state.draft, !!state.head)});
    // The Ready is saved. What follows only moves on and refreshes, so a failure there is a plain notice that never
    // rejects the completed Ready, and the passage filter still drops the readied passage (#360, #362).
    const settled = <T>(step: () => Promise<T>) =>
      step().then(
        value => ({ok: true, value}),
        () => ({ok: false, value: undefined})
      );
    let updated = false,
      failure = '';
    const saved = ready ? 'Ready is saved' : 'Ready is removed';
    if (ready && advance && this.active === id && this.edition?.translation_edition_id === eid) {
      const moved = await settled(() => this.moveUnresolved(1, true, id));
      if (moved.ok) updated = moved.value ?? false;
      else failure = 'Ready is saved. The next passage could not be opened.';
    }
    if (
      this.active === id &&
      this.edition?.translation_edition_id === eid &&
      !(await settled(() => this.activate(id))).ok
    )
      failure ||= `${saved}. The passage could not be refreshed.`;
    // Refresh progress after the navigation lookup so it can settle first.
    void this.pollProcessing().catch(() => {});
    this.scheduleRailRefresh();
    if (failure) notify(failure);
    if (!updated && this.passageFilter !== 'all' && this.edition?.translation_edition_id === eid) {
      const active = this.active,
        focused = document.activeElement?.matches(`.pair-row[data-segment="${active}"]`);
      if (!(await settled(async () => this.viewport?.refresh())).ok) {
        notify(`${saved}. Refresh the filter to update the list.`);
        return;
      }
      if (active && focused && this.active === active && this.edition?.translation_edition_id === eid)
        this.passageLevel(active, false);
    }
  }
  /** An accepted revision, back as a new draft over the current one; the draft it replaces stays in History. */
  async restoreRevision(this: Workbench, id: number, eid: string, revision: number) {
    const session = await this.editableSession(id, eid);
    await session.flush();
    const draft = await api<Draft>(`/editions/${eid}/segments/${id}/restore/${revision}`, 'POST', {
      client_id: clientId,
      operation_id: operation(),
      expected_sequence: session.sequence,
      expected_parent_revision: session.revision,
      text: '',
      alignment: null,
      marks: [],
      origin: 'human',
      provenance_ref: null
    });
    session.replace(draft);
    notify('Earlier text restored as a draft.');
  }
  researchPanel(this: Workbench, container: HTMLElement) {
    if (!this.project || !this.edition || !this.active) return;
    const projectId = this.project.project.project_id,
      edition = this.edition,
      segmentId = this.active;
    const selected = this.selected ? {...this.selected} : null,
      side = this.selectedSide,
      selectionBase = this.selectionBase;
    const bound =
      this.selectionSegment === segmentId && this.selectionEdition === edition.translation_edition_id;
    let session = this.sessions.get(segmentId);
    this.research.mount(container, {
      projectId,
      editionId: edition.translation_edition_id,
      segmentId,
      language: edition.target_language,
      selectedText: bound && selected ? selected.text : '',
      side,
      textVersionId: edition.text_version_id,
      sourceFocusStart: bound && side === 'source' ? selected?.start : undefined,
      prepare: async action => {
        if (!bound || !selected) throw new Error('Select words in this passage to research them.');
        await session?.flush();
        if (session?.conflicted)
          throw new Error('Resolve the draft conflict before researching this passage.');
        const state = await api<SegmentState>(
          `/editions/${edition.translation_edition_id}/segments/${segmentId}`
        );
        const text =
          side === 'source'
            ? state.segment.source_text
            : (state.draft?.text ?? state.head?.target_text ?? '');
        if (text !== selectionBase) throw new Error('The selected text changed. Select the words again.');
        const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        const hash = Array.from(new Uint8Array(bytes), value => value.toString(16).padStart(2, '0')).join('');
        await api(`/projects/${projectId}/research`, 'POST', {
          operation_id: operation(),
          action,
          translation_edition_id: edition.translation_edition_id,
          segment_id: segmentId,
          side,
          start: selected.start,
          end: selected.end,
          selected_text: selected.text,
          base_text_sha256: hash,
          expected_revision: state.head?.revision ?? 0,
          expected_draft_sequence: state.draft?.sequence ?? 0
        });
      },
      decide: async (proposalId, decision) => {
        if (decision === 'accept')
          session = await this.editableSession(segmentId, edition.translation_edition_id);
        await session?.flush();
        const result = await api<{draft?: Draft}>('/proposals/decide', 'POST', {
          operation_id: operation(),
          client_id: clientId,
          proposal_ids: [proposalId],
          decision
        });
        if (
          result.draft &&
          this.edition?.translation_edition_id === edition.translation_edition_id &&
          this.sessions.get(segmentId) === session
        )
          session?.replace(result.draft);
      },
      reuse: async entry => {
        session = await this.editableSession(segmentId, edition.translation_edition_id);
        await session.flush();
        if (session?.conflicted) throw new Error('Resolve the draft conflict first.');
        const state = await api<SegmentState>(
          `/editions/${edition.translation_edition_id}/segments/${segmentId}`
        );
        const draft = await api<Draft>(
          `/editions/${edition.translation_edition_id}/segments/${segmentId}/reuse`,
          'POST',
          {
            operation_id: operation(),
            record_id: entry.record_id,
            client_id: clientId,
            expected_sequence: state.draft?.sequence ?? 0,
            expected_parent_revision: state.head?.revision ?? 0
          }
        );
        if (
          this.edition?.translation_edition_id === edition.translation_edition_id &&
          this.sessions.get(segmentId) === session
        )
          session?.replace(draft);
        notify('Memory text saved as a draft. Review its alignment before accepting a revision.');
      },
      navigate: entry => this.openOrigin(entry)
    });
  }
  /** Opens the passage a translation-memory or corpus entry came from. */
  openOrigin(this: Workbench, entry: MemoryEntry | CorpusEntry) {
    return this.jump(() => this.origin(entry));
  }
  async origin(this: Workbench, entry: MemoryEntry | CorpusEntry) {
    await this.openProject(entry.project_id);
    const target =
      'translation_edition_id' in entry
        ? this.project?.editions.find(e => e.translation_edition_id === entry.translation_edition_id)
        : this.project?.editions.find(
            e =>
              e.source_edition_id === entry.source_edition_id && e.text_version_id === entry.text_version_id
          );
    if (!target) throw new Error('This Tibetan text is in the history, but no edition of it can be edited.');
    this.edition = target;
    this.renderHeader();
    await this.loadRows();
    if (entry.segment_id) {
      await this.viewport?.jump(entry.segment_id);
      await this.activate(entry.segment_id);
    }
  }
  async refreshNoteCounts(this: Workbench, force = false) {
    const eid = this.edition?.translation_edition_id;
    if (
      !eid ||
      this.noteCountBusy ||
      (!force && this.noteCountEdition === eid && Date.now() - this.noteCountAt < 3500)
    )
      return;
    this.noteCountBusy = true;
    try {
      const result = await api<{counts: {segment_id: number; total: number; open: number}[]}>(
        `/editions/${eid}/note-counts`
      );
      if (this.edition?.translation_edition_id !== eid) return;
      const id = this.active,
        before = id && this.noteCountEdition === eid ? this.noteCounts.get(id) : undefined;
      this.noteCountEdition = eid;
      this.noteCountAt = Date.now();
      this.noteCounts = new Map(result.counts.map(r => [r.segment_id, r]));
      this.syncPairControls();
      this.syncInspector();
      // The active passage's notes changed: Words and History count what waits again (#403); Review reads its own.
      const after = id ? this.noteCounts.get(id) : undefined;
      if (
        this.counter &&
        (before?.total ?? 0) + ':' + (before?.open ?? 0) !== (after?.total ?? 0) + ':' + (after?.open ?? 0)
      )
        void this.counter.refreshNotes().catch(() => {});
    } finally {
      this.noteCountBusy = false;
    }
  }
  /** The tools every note shares, wherever it shows: its details, history, anchor and variant readings, and the project's references. */
  noteTools(this: Workbench): NoteTools {
    const project = this.project!,
      projectId = project.project.project_id,
      edition = this.edition!;
    const key = `${projectId}:${edition.translation_edition_id}`;
    if (this.noteToolsFor === key && this.notesTools) return this.notesTools;
    const tools = new NoteTools({
      projectId,
      sourceId: edition.source_edition_id,
      libraryId: this.appearance.libraryId,
      anchor: async () => {
        if (
          this.project?.project.project_id !== projectId ||
          this.edition?.translation_edition_id !== edition.translation_edition_id
        )
          throw new Error('Return to the original project and edition before capturing a note.');
        await this.flush();
        const id =
          this.selectionSegment && this.selectionEdition === edition.translation_edition_id
            ? this.selectionSegment
            : this.active;
        if (!id) return {};
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${id}`);
        const selected =
          this.selected &&
          this.selectionSegment === id &&
          this.selectionEdition === edition.translation_edition_id
            ? this.selected
            : null;
        const side = selected ? this.selectedSide : 'source';
        if (
          selected &&
          this.selectionBase !==
            (side === 'source'
              ? state.segment.source_text
              : (state.draft?.text ?? state.head?.target_text ?? ''))
        )
          throw new Error("The selection changed. Select the note's text again.");
        return {
          anchor_side: side,
          text_version_id: edition.text_version_id,
          segment_id: id,
          translation_edition_id: edition.translation_edition_id,
          revision: state.head?.revision ?? null,
          draft_sequence: side === 'target' ? (state.draft?.sequence ?? null) : null,
          start: selected?.start ?? null,
          end: selected?.end ?? null,
          anchor_text: selected?.text ?? ''
        } as Partial<NoteInput>;
      },
      openDraft: (draft, passage) => this.startSourceDraft(draft, passage),
      navigate: note => this.navigateNote(note),
      changed: async () => {
        document.dispatchEvent(new Event('kanava:notes-changed'));
        await this.threadPane?.refresh();
        await this.conversation?.refresh?.();
      }
    });
    this.notesTools = tools;
    this.noteToolsFor = key;
    return tools;
  }
  /** Opens a note's passage at its Notes tab. */
  async showNote(this: Workbench, note: Note) {
    await this.navigateNote(note);
    if (!note.segment_id || this.edition?.text_version_id !== note.text_version_id) return;
    const root = note.parent_annotation_id ?? note.annotation_id;
    if (
      this.inspectorMotion.open &&
      this.tab === 'review' &&
      this.active === note.segment_id &&
      this.conversation
    ) {
      this.conversation.show(root);
      return;
    }
    this.noteIntent = root;
    await this.openInspector('review');
  }
  /** The focused suggestion's button for a decision, found by what it decides (data-decision), never by its label
   * (#424). Inside a point, a suggestion is declined by keeping the wording, from the point's foot. */
  focusedDecision(this: Workbench, decision: 'accept' | 'decline') {
    const card =
      document.activeElement instanceof HTMLElement
        ? document.activeElement.closest('.suggestion, .conv-proposal')
        : null;
    const selector = `button[data-decision="${decision}"]`;
    const control =
      card?.querySelector<HTMLButtonElement>(selector) ??
      (decision === 'decline' && card?.classList.contains('conv-proposal')
        ? [...(card.closest('.conv-thread')?.querySelectorAll<HTMLButtonElement>(selector) ?? [])].find(
            node => !node.closest('.conv-proposal')
          )
        : undefined);
    return control && !control.disabled && !control.closest('[hidden], [inert]') ? control : null;
  }
  async keyboardResearch(this: Workbench, keyboard = false) {
    const eid = this.edition?.translation_edition_id;
    if (!eid) return;
    const id = this.selectionEdition === eid ? (this.selectionSegment ?? this.active) : this.active;
    if (id) await this.activate(id, false);
    if (this.edition?.translation_edition_id !== eid) return;
    await this.openInspector('words', 'research');
    if (keyboard && this.inspectorMotion.open) this.tabs.get('words')?.focus({preventScroll: true});
  }
}
