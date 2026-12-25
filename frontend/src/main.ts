import {hostedAccount, recoveryStorage} from './account';
import {startHosted, signOut} from './hosted';
import type {NoteTools, Note} from './editorial';
import type {GoldenPreparationOptions} from './golden_edition';
import type {ThreadPane} from './note_threads';
import type {TranslationVersionsPane} from './translation_versions';
import {flushThreadInput, threadComposing, type NoteAnchor} from './thread_composer';
import type {ProjectSettings} from './management';
import {pipelineStages, type PipelineStage} from './project_pipeline';
import {
  excerptLine,
  matchPlace,
  type ProjectSearch,
  type ProjectMatch,
  type ProjectQuery
} from './project_search';
import {flushPhonetics, pendingPhonetics, phoneticComposing} from './phonetic_editing';
import {
  loadWorkspace,
  readWorkspace,
  updateWorkspace,
  flushWorkspace,
  workspacePending
} from './workspace_preferences';
import {flushPolicies, pendingPolicies, policyComposing} from './policy_drafts';
import {Commands, groups, mac, type Command, type Group} from './commands';
import {QuickOpen, score, settled, type Entry, type Source} from './quick_open';
import {type FindBar, scopes, type Find} from './find_bar';
import {SelectionBubble} from './selection_bubble';
import {saveLabels, saveState, type SaveKind} from './save_state';
import {
  connectionMessage,
  describe,
  processingPanel,
  resumeProcessing,
  segmentationStatus,
  type ConnectionCheck,
  type TextStatus
} from './processing_status';
import {OutlineRail, type Earlier} from './outline_rail';
import type {PassageConversation, PassageSummary} from './passage_conversation';
import type {OptionsPanel} from './passage_options';
import {PassageReady} from './passage_ready';
import type {wordBoundaries} from './token_boundaries';
import './styles/index.css';
import type {LibraryBrowser} from './library_browser';
import {projectURL, readProjectLink, type ProjectLink} from './project_links';
import {FloatingPanel} from './floating_panel';
import {iconButton} from './navigation_icons';
import {passageFilters, passageStyles, styleAliases} from './passage_state';
import {type PairDisclosure, InspectorMotion} from './surface_motion';
import {PaneLayout} from './pane_layout';
import type {selectionAnswers} from './words';
import {Appearance} from './appearance';
import {themeLabels} from './theme';
import {watchTibetan} from './tibetan';
import {ResearchPane} from './research';
import type {GlossaryPane} from './glossary_pane';
import {installTooltips} from './tooltips';
import type {GlossaryTable} from './glossary_table';
import type {Publications} from './publications';
import {layouts, readIndexForOpening, type TextViewport, type Item, type ReadingPosition} from './viewport';
import type {SourceEditor, SourceDraftState} from './source_editor';
import {
  api,
  ApiError,
  button,
  clientId,
  dialog,
  el,
  identity,
  notify,
  notifyUndo,
  operation,
  report,
  select,
  retryRead,
  type PlaceSave,
  placeSave
} from './client';
import {passageLabel} from './labels';
import {motion} from './motion';
import {type DraftSession, pendingDrafts} from './drafts';
import {nextUndo, type PassageStep} from './edit_history';
import type {SplitMarker, SplitPicker} from './passage_split';
import {capture, insertPlainText, readText, restoreSelection, type TextSelection} from './text';
import type {Edition, Phonetic, Project, ProjectDetail, SegmentState} from './types';
import {WorkbenchPassages} from './workbench_passages';
import {WorkbenchText} from './workbench_text';
import {inspectorTabs, WorkbenchInspector, type InspectorTab, type WordsFocus} from './workbench_inspector';
import {isSettingsSection, projectParts, type SettingsSection} from './settings_sections';
import type {NewWay} from './places/library';

/** An edition in the bar. The two former default editions keep only their first word beside the title: Readable · en
 * and Word · en. */
const editionLabel = (edition: Edition) =>
  `${/^(readable|word) translation$/i.test(edition.name) ? edition.name.split(' ')[0] : edition.name} · ${edition.target_language}`;
/** The modes in the bar: Translate and Read show the text; Publish has a view of its own over it. */
type Mode = 'editor' | 'reader' | 'publish';
/** The places over the text, as the URL and history keep them: the place, its section, a child opened from it,
 * and the project it shows when that is not the open one (Settings for another project). */
type Surface = {place: View; section?: string; child?: View; of?: string};
/** Where the reader was: a project, an edition, a mode, a place in the text and the places over it. Back and forward return to these. */
type Place = {
  project: string;
  edition: string;
  view: Mode;
  segment: number | null;
  position: ReadingPosition | null;
  surface?: Surface | null;
};
/** A history entry: the place, and how many entries Kanava has added before it. */
type Visit = {kanava: Place; depth: number};
/** The places the menu opens over the text area. */
type View =
  | 'library'
  | 'glossary'
  | 'guidelines'
  | 'references'
  | 'notes'
  | 'processing'
  | 'search'
  | 'source'
  | 'settings'
  | 'golden';
const placeTitles: Record<View, string> = {
  library: 'Library',
  glossary: 'Glossary',
  guidelines: 'Guidelines',
  references: 'References',
  notes: 'Notes',
  processing: 'Processing',
  search: 'Project search',
  source: 'Edit source',
  settings: 'Settings',
  golden: 'Golden Edition'
};
const views = Object.keys(placeTitles) as View[];
/** Places that belong to the open project and need one of its editions. */
const projectPlaces = new Set<View>([
  'glossary',
  'guidelines',
  'references',
  'notes',
  'processing',
  'search',
  'source'
]);
/** Places that show one edition's content: they follow the bar's edition. */
const editionPlaces = new Set<View>(['glossary', 'guidelines', 'notes', 'search']);
/** One header for every place: its title, after the place it was opened from, whose it is, where its own work stands,
 * its own actions, and Close. It lines up with the place's content (places.css). */
function placeHeader(
  title: string,
  context: string,
  close?: () => unknown,
  parent?: {title: string; back: () => unknown}
) {
  const header = el('header', 'pane-header fullscreen-header place-header'),
    titles = el('div', 'pane-heading'),
    actions = el('div', 'pane-actions'),
    heading = el('h2', 'pane-title');
  if (parent) {
    const up = button(
      parent.title,
      () => {
        void parent.back();
      },
      'quiet place-parent'
    );
    up.setAttribute('aria-label', `Back to ${parent.title}`);
    heading.append(up, el('span', 'place-crumb', '›'), el('span', 'place-current', title));
    header.dataset.child = 'true';
  } else heading.textContent = title;
  // The context line is interface text: its Tibetan runs take the Tibetan face (tibetan.ts), its Latin stays in the interface's.
  titles.append(heading);
  if (context) titles.append(el('p', 'pane-context', context));
  const save = el('p', 'place-save');
  save.setAttribute('role', 'status');
  save.hidden = true;
  actions.append(save);
  if (close)
    actions.append(
      iconButton('close', `Close ${title}`, () => {
        void close();
      })
    );
  header.append(titles, actions);
  return {header, actions, titles, save};
}
/** The width a classic scrollbar takes from a scrolling body, 0 where scrollbars overlay the content: a place header keeps
 * the same gutter, so it lines up with the content under it (places.css). Measured once. */
function measureScrollbar() {
  // A body as the places draw it: its scrollbar colour makes the browser draw a classic scrollbar where it would otherwise overlay.
  const probe = el('div', 'pane-body');
  probe.style.cssText =
    'position:absolute;inset-block-start:-1000px;inline-size:100px;block-size:100px;visibility:hidden';
  document.body.append(probe);
  const width = probe.offsetWidth - probe.clientWidth;
  probe.remove();
  document.documentElement.style.setProperty('--scrollbar', `${width}px`);
}
/** A place on screen: what it is, its parts, what it shows, and what closing it returns to. */
export interface PlaceView {
  name: View;
  root: HTMLElement;
  body: HTMLElement;
  actions: HTMLElement;
  project?: string;
  preparation?: string;
  section?: string;
  /** The header's save line (placeSave). */
  save?: HTMLElement;
  dispose?: () => void;
  inspector: boolean;
  focus: HTMLElement | null;
  anchor: {id: number; top: number; scroll: number} | null;
  /** The place this one was opened from, kept as it was under it: closing returns there. */
  parent?: PlaceView;
  /** Whether opening it added a history entry, so that Back and Close are the same step. */
  pushed: boolean;
  /** The history depth of the entry opening it added: Close takes that entry away only while it is still the current one. */
  depth: number;
  /** A child's: the selection in its parent when it opened, given back when it closes. */
  selection?: Range | null;
  /** A Golden Edition's opened from an open text: that text, its edition and passage, where Close returns (coherence review W10). */
  returnTo?: {title: string; link: ProjectLink};
}
export interface PlaceOptions {
  project?: string;
  section?: string;
  golden?: GoldenPreparationOptions;
  child?: boolean;
  history?: boolean;
  draft?: SourceDraftState;
  passage?: number;
  references?: 'bibliography' | 'witness';
}
/** Code that loads the first time it is needed (#438): each place's own, Publish's and the glossary table's. An update
 * replaces the files a window started from, so after one this code loads only once the window reloads. */
async function loaded<T>(code: Promise<T>): Promise<T> {
  try {
    return await code;
  } catch (error) {
    throw new Error(
      'This part of Kanava did not load, perhaps because Kanava was updated. Reload the window to continue.',
      {cause: error}
    );
  }
}
const places = {
  library: () => loaded(import('./places/library')),
  glossary: () => loaded(import('./places/policies')),
  guidelines: () => loaded(import('./places/policies')),
  references: () => loaded(import('./places/references')),
  notes: () => loaded(import('./places/notes')),
  processing: () => loaded(import('./places/processing')),
  search: () => loaded(import('./places/search')),
  source: () => loaded(import('./places/source')),
  settings: () => loaded(import('./places/settings')),
  golden: () => loaded(import('./golden_edition'))
} satisfies Record<View, () => Promise<unknown>>;
const modKey = mac ? '⌘' : 'Ctrl+';

/** Workbench's text, its passages' splits and merges, and its passage inspector live in modules of their own
 * (workbench_text.ts, workbench_passages.ts, workbench_inspector.ts);
 * their methods join the class below, which holds the state they share (#442). */
export interface Workbench extends WorkbenchText, WorkbenchPassages, WorkbenchInspector {}
// biome-ignore lint/suspicious/noUnsafeDeclarationMerging: the parts' methods join Workbench.prototype below.
export class Workbench {
  notesTools: NoteTools | null = null;
  noteToolsFor = '';
  threadPane: ThreadPane | null = null;
  referencesShow: ((kind: 'bibliography' | 'witness') => Promise<void>) | null = null;
  settingsReload: (() => Promise<void>) | null = null;
  settingsRefreshPicker: (() => void) | null = null;
  conversation: PassageConversation | null = null;
  /** The Options tab while it shows a passage's wordings (passage_options.ts). */
  optionsPanel: OptionsPanel | null = null;
  summary: PassageSummary | null = null;
  composeIntent: boolean | NoteAnchor = false;
  noteIntent = '';
  /** The passage's conversation, out of sight, that Words and History count what waits from (#403), and what it was made for. */
  counter: PassageConversation | null = null;
  counterKey = '';
  tabIntent: {tab: InspectorTab; id: number; eid: string; focus: WordsFocus} | null = null;
  noteCounts = new Map<number, {total: number; open: number}>();
  noteCountEdition = '';
  noteCountAt = 0;
  noteCountBusy = false;
  private glossaryTable: GlossaryTable | null = null;
  glossaryPane: GlossaryPane | null = null;
  private tableFocus: HTMLElement | null = null;
  private tableInspector = false;
  private tableOpening = false;
  searchQuery = '';
  searchScope = 'all';
  passageFilter = 'all';
  projectQuery: ProjectQuery = {query: '', scope: 'all'};
  projectSearch: ProjectSearch | null = null;
  unresolvedFlight = false;
  viewport: TextViewport | null = null;
  readyViewComplete: TextViewport | null = null;
  readyChanges = 0;
  sourceEditor: SourceEditor | null = null;
  recoveries: Awaited<ReturnType<typeof pendingDrafts>> = [];
  projects: Project[] = [];
  project: ProjectDetail | null = null;
  edition: Edition | null = null;
  readonly root = document.querySelector<HTMLElement>('#app')!;
  readonly appbar = el('header', 'app-bar');
  private readonly body = el('div', 'workbench-body');
  private menu: FloatingPanel | null = null;
  styles: FloatingPanel | null = null;
  libraryBrowser: LibraryBrowser | null = null;
  editingSelection: {eid: string; id: number; range: TextSelection; text: string} | null = null;
  private readonly main = el('main', 'workspace');
  readonly top = el('header', 'workspace-header');
  readonly scroll = el('section', 'text-scroll');
  readonly inspector = el('aside', 'inspector');
  readonly inspectorMotion = new InspectorMotion(
    this.inspector,
    () => this.viewport?.preserveLayout(),
    () => this.scroll.querySelector<HTMLElement>('.reading-canvas'),
    // The frame follows the inspector: where it cannot dock beside the full block, the text makes room, keeping its place.
    open => {
      const apply = () => {
        this.layout.open = open;
        this.layout.update();
      };
      if (this.viewport) this.viewport.relayout(apply, this.active);
      else apply();
      this.keepInspector(open ? this.tab : null);
    }
  );
  readonly layout = new PaneLayout(
    this.body,
    this.scroll,
    () => `kanava-pane-pinned:${this.appearance.libraryId}`,
    () => `kanava-rail-collapsed:${this.appearance.libraryId}`
  );
  versionsPane: TranslationVersionsPane | null = null;
  answers: ReturnType<typeof selectionAnswers> | null = null;
  // The inspector: a header naming the passage, four tabs, and Ready in its footer.
  readonly inspectorContext = el('p', 'pane-context inspector-context');
  readonly tabs = new Map<InspectorTab, HTMLButtonElement>();
  readonly readyButton = button('Mark Ready', () => this.footerReady(), 'primary inspector-ready');
  readonly footStanding = el('p', 'inspector-standing');
  readonly footSentence = el('p', 'inspector-sentence');
  readonly acceptButton = button('Accept draft', () => this.acceptDraft(), 'inspector-link');
  readonly reviseButton = button('Ask the translator to revise', () => this.requestFix(), 'inspector-link');
  readonly reviewButton = button('Ask for a review', () => this.requestReview(), 'inspector-link');
  readonly fixControl = button('Pause', () => this.controlFix(), 'inspector-link');
  readonly pin = iconButton('pin', 'Keep the inspector beside the text', () => this.togglePin());
  readonly previous = iconButton('up', 'Previous passage', () => this.stepPassage(-1));
  readonly next = iconButton('down', 'Next passage', () => this.stepPassage(1));
  fullscreen: PlaceView | null = null;
  /** Shows the Library in a layout, wherever it is shown now: the home page or its view over a text. */
  settingsSection: SettingsSection | null = null;
  settingsShow: ((section: SettingsSection) => Promise<void>) | null = null;
  projectSettings: ProjectSettings | null = null;
  private leaving: PlaceView | null = null;
  wordsTimer = 0;
  readonly edge = el('div', 'inspector-resize');
  // The command layer: one registry for the palette, the keyboard, tooltips and the shortcuts dialog.
  readonly commands = new Commands();
  private readonly quick = new QuickOpen();
  findBar: FindBar | null = null;
  findOpen = false;
  pipelineWrite = 0;
  private pipelineSaving = false;
  private pipelineFlight: Promise<unknown> = Promise.resolve();
  readonly bubble = new SelectionBubble(
    command => this.formatSelection(command),
    command => (command === 'link' ? `${modKey}K` : this.commands.shortcut(`edit.${command}`)),
    () => void this.noteOnSelection().catch(report),
    {
      apply: () => {
        const step = this.bubbleStep;
        if (step) void this.applyStep(step).catch(report);
      },
      preview: on => {
        if (!this.changing) this.previewSplit(on ? this.bubbleStep : null);
      }
    }
  );
  private readonly regionFocus = new Map<HTMLElement, HTMLElement>();
  private historyTimer = 0;
  restoring = false;
  jumping = false;
  private bubbleFrame = 0;
  private depth = 0;
  private departure: Place | null = null;
  private skipPop = 0;
  private closingPlace = false;
  /** A Golden Edition closing as Back does, until the popstate that follows closes it. */
  private backing: PlaceView | null = null;
  private historyFlight: Promise<void> = Promise.resolve();
  private historyIntent = 0;
  readonly hud = el('p', 'hud');
  // Focus mode (stage 6): the text alone, the active passage held on one line and the rest dimmed.
  focusMode = false;
  private readonly focusEdge = el('div', 'focus-edge');
  private readonly menuChecks = new Map<HTMLElement, () => boolean>();
  private readonly menuEnabled = new Map<HTMLElement, () => boolean>();
  // The bar (stage 5): where you are, the mode, and what is happening.
  status: TextStatus | null = null;
  statusSignature = '';
  private chip: HTMLButtonElement | null = null;
  private chipRetry: HTMLButtonElement | null = null;
  private chipPanel: FloatingPanel | null = null;
  private saveControl: HTMLButtonElement | null = null;
  private barProgress: {meter: HTMLProgressElement; text: HTMLElement; draft: HTMLElement} | null = null;
  private barSubtitle: HTMLElement | null = null;
  /** Publish (publications.ts): the open project's view, kept while other modes are shown, and whether it is the mode now.
   * `view` stays the text's own mode, Translate or Read, which the text keeps under Publish. */
  publication: Publications | null = null;
  publishing = false;
  private publishInspector = false;
  reviewShown = false;
  // The outline rail (stage 5) and every passage of the text for its map, whatever the find shows.
  readonly rail = new OutlineRail({
    go: id => this.goToPassage(id, false),
    unresolved: direction => this.moveUnresolved(direction),
    finding: direction => this.moveFinding(direction),
    // Where you are: the active passage while it is in view, otherwise the first passage in view.
    place: () => {
      const range = this.viewport?.visibleRange() ?? null,
        active = this.active,
        seen = active !== null && !!range && active >= range.first && active <= range.last;
      return {
        current: seen ? active : (range?.first ?? active ?? null),
        first: range?.first ?? null,
        last: range?.last ?? null
      };
    },
    toggle: () => this.toggleRail(),
    // A change of instructions is said once for the edition, with the way to review its passages again (weak spots T6).
    canReviewAgain: () => this.project?.pipeline.auto_review !== false,
    reviewAgain: () => this.reviewAgain()
  });
  railText: {edition: string; items: Item[]; total: number; earlier: Earlier} | null = null;
  railTimer = 0;
  boundary: {
    id: number;
    eid: string;
    disclosure: PairDisclosure;
    editor?: ReturnType<typeof wordBoundaries>;
    wanted: boolean;
  } | null = null;
  panelIntent = 0;
  renderedPanel = '';
  renderedState = '';
  /** The options the Options tab was drawn with (optionsKey). */
  renderedOptions = '';
  /** The last state shown for the active passage: typing clears activeState until the passage is fetched again, and the header, counts and Ready keep it meanwhile. */
  inspected: SegmentState | null = null;
  /** Mark Ready and its Undo (passage_ready.ts). */
  readonly readyFlow = new PassageReady({
    edition: () => this.edition?.translation_edition_id,
    active: () => this.active,
    state: () => this.activeState,
    flush: () => this.flush(),
    activate: id => this.activate(id),
    session: id => this.sessions.get(id),
    editableSession: (id, eid) => this.editableSession(id, eid),
    acceptsOnReady: state => this.acceptsOnReady(state),
    busy: (id, busy) => {
      const control = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .ready-action`);
      if (busy) {
        this.readyViewComplete = null;
        control?.setAttribute('aria-busy', 'true');
      } else control?.removeAttribute('aria-busy');
      this.syncInspector();
    },
    settled: (id, eid, ready, advance) => this.readySettled(id, eid, ready, advance)
  });
  inspectorBody = el('div', 'inspector-body pane-body');
  readonly inspectorTitle = el('h2', 'pane-title');
  readonly research = new ResearchPane();
  readonly appearance = new Appearance();
  sessions = new Map<number, DraftSession>();
  activationIntent = 0;
  active: number | null = null;
  activeState: SegmentState | null = null;
  selected: TextSelection | null = null;
  selectedSide: 'source' | 'target' = 'source';
  selectionSegment: number | null = null;
  selectionEdition: string | null = null;
  selectionBase = '';
  view: 'editor' | 'reader' = 'editor';
  tab: InspectorTab = 'options';
  wordsFocus: WordsFocus = '';
  private polling = false;
  phonetics = new Map<number, Phonetic>();
  private viewFlight: Promise<void> = Promise.resolve();
  loadSequence = 0;
  returnFocus: HTMLElement | null = null;

  async start(
    link: ProjectLink | null,
    opening: ReturnType<typeof Workbench.readProject> | undefined,
    initialAppearance: Promise<Awaited<ReturnType<typeof Appearance.readInitial>>>
  ) {
    installTooltips();
    watchTibetan();
    measureScrollbar();
    this.registerCommands();
    this.rail.bind((control, id) => this.commands.bind(control, id));
    // Installed as its own window, Kanava explains a stopped server instead of showing the browser's error (public/sw.js).
    if ('serviceWorker' in navigator) void navigator.serviceWorker.register('/sw.js').catch(() => {});
    document.addEventListener('kanava:notes-changed', () => void this.refreshNoteCounts(true).catch(report));
    document.addEventListener(
      'kanava:note-counts-refresh',
      () => void this.refreshNoteCounts().catch(report)
    );
    this.inspector.id = 'passage-inspector';
    this.inspector.setAttribute('aria-label', 'Passage inspector');
    this.root.append(this.appbar, this.body);
    this.body.append(this.rail.node, this.main, this.inspectorMotion.shell);
    this.main.append(this.top, this.scroll);
    this.inspector.hidden = true;
    new ResizeObserver(() =>
      this.root.style.setProperty('--app-bar-offset', this.appbar.getBoundingClientRect().height + 'px')
    ).observe(this.appbar);
    // An inspector floating over the text starts under the find bar, when that is open.
    new ResizeObserver(() =>
      this.body.style.setProperty('--workspace-top', this.top.offsetHeight + 'px')
    ).observe(this.top);
    const heading = el('header', 'pane-header inspector-header'),
      titles = el('div', 'pane-heading'),
      actions = el('div', 'pane-actions');
    titles.append(this.inspectorTitle, this.inspectorContext);
    actions.append(
      this.commands.bind(this.previous, 'passage.previous'),
      this.commands.bind(this.next, 'passage.next'),
      this.commands.bind(this.pin, 'inspector.pin'),
      this.commands.bind(
        iconButton('close', 'Close inspector', () => this.closePanel()),
        'inspector.close'
      )
    );
    heading.append(titles, actions);
    const strip = el('div', 'inspector-tabs');
    strip.setAttribute('role', 'tablist');
    strip.setAttribute('aria-label', 'Passage inspector');
    for (const [tab, label] of inspectorTabs) {
      const control = button('', () => this.openInspector(tab), 'inspector-tab');
      control.id = `inspector-tab-${tab}`;
      control.dataset.tab = tab;
      control.setAttribute('role', 'tab');
      control.setAttribute('aria-controls', 'inspector-tabpanel');
      control.append(el('span', 'tab-label', label), el('span', 'tab-count'));
      this.tabs.set(tab, control);
      strip.append(control);
    }
    strip.addEventListener('keydown', event => {
      const order = inspectorTabs.map(([tab]) => tab),
        at = order.indexOf(this.tab);
      const next =
        event.key === 'ArrowRight'
          ? order[(at + 1) % order.length]
          : event.key === 'ArrowLeft'
            ? order[(at + order.length - 1) % order.length]
            : event.key === 'Home'
              ? order[0]
              : event.key === 'End'
                ? order[order.length - 1]
                : null;
      if (!next) return;
      event.preventDefault();
      void this.openInspector(next)
        .then(() => this.tabs.get(next)?.focus())
        .catch(report);
    });
    // Ready shows its keys beside it, so it needs no tooltip.
    // The foot says where the passage stands and what Mark Ready keeps (passage_ready.ts), and holds Ready and the correction round's controls.
    const footer = el('footer', 'pane-footer inspector-footer'),
      footRow = el('div', 'inspector-foot-actions');
    this.commands.bind(this.readyButton, 'ready');
    delete this.readyButton.dataset.shortcut;
    this.acceptButton.hidden =
      this.reviseButton.hidden =
      this.reviewButton.hidden =
      this.fixControl.hidden =
        true;
    this.footStanding.id = 'inspector-standing';
    this.footSentence.id = 'inspector-sentence';
    this.readyButton.setAttribute('aria-describedby', 'inspector-standing inspector-sentence');
    this.footSentence.setAttribute('aria-live', 'polite');
    footRow.append(
      this.readyButton,
      this.acceptButton,
      this.reviseButton,
      this.reviewButton,
      this.fixControl,
      el('kbd', 'shortcut', this.commands.shortcut('ready'))
    );
    footer.append(this.footStanding, this.footSentence, footRow);
    this.resizeEdge(this.edge);
    this.pin.hidden = true;
    this.inspectorBody.id = 'inspector-tabpanel';
    this.inspectorBody.setAttribute('role', 'tabpanel');
    this.inspector.append(this.edge, heading, strip, this.inspectorBody, footer);
    document.addEventListener('kanava:pane-layout', () => this.syncInspector());
    document.addEventListener('keydown', event => {
      if (this.glossaryTable) {
        if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog[open]'))
          void this.closeGlossaryTable().catch(report);
        else if (
          !event.defaultPrevented &&
          !event.isComposing &&
          !document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')
        )
          this.commands.handle(event, true);
        return;
      }
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.keyCode === 229 ||
        policyComposing() ||
        phoneticComposing() ||
        threadComposing() ||
        [...this.sessions.values()].some(s => s.composing)
      )
        return;
      if (document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')) return;
      // Editors with keys of their own, a full-screen view and source editing take only the commands that work anywhere.
      const target = event.target instanceof HTMLElement ? event.target : null;
      const restricted =
        !!this.fullscreen ||
        this.publishing ||
        !!this.sourceEditor ||
        !!target?.closest(
          '[data-policy-field], .phonetic-editing, .glossary-pane, .thread-pane, .version-inspector, .words-lookup'
        );
      // Undo works from anywhere in Translate, not only inside a translation: a split or merge leaves you outside one.
      const key = event.key.toLowerCase();
      if (
        !restricted &&
        this.view === 'editor' &&
        !event.altKey &&
        (((event.metaKey || event.ctrlKey) && key === 'z') || (event.ctrlKey && key === 'y')) &&
        !target?.closest('input, textarea, select, [contenteditable="true"]')
      ) {
        event.preventDefault();
        void this.undoEdition(event.shiftKey || key === 'y').catch(report);
        return;
      }
      if (this.commands.handle(event, restricted)) return;
      // Esc closes a place, one level: a child returns to its parent, a first place to the mode under it. Publish is a mode, so it stays.
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) {
        if (this.fullscreen) {
          void this.closePlace().catch(report);
          return;
        }
        if (this.publishing) return;
        if (
          this.boundary?.wanted &&
          (!this.inspectorMotion.open || this.boundary.disclosure.node.contains(document.activeElement))
        )
          void this.closeWordBoundaries();
        else if (this.focusMode && !this.inspectorMotion.open) void this.setFocus(false);
        else void this.closePanel();
      }
    });
    // Back and forward (⌘[ ⌘], or the browser's own) return to the places jumps left.
    window.addEventListener('popstate', event => {
      // Close already did what this Back asks: the place is gone, only the count of entries follows.
      if (this.skipPop > 0) {
        this.skipPop--;
        this.depth = (event.state as Visit | null)?.depth ?? 0;
        return;
      }
      const href = location.href,
        visit = event.state as Visit | null,
        intent = ++this.historyIntent;
      this.historyFlight = this.historyFlight.catch(report).then(async () => {
        if (intent !== this.historyIntent) return;
        try {
          const link = readProjectLink(href),
            place = visit?.kanava;
          // Only the places over the text differ: open or close them, and leave the text where it is.
          if (link && place && this.sameText(place)) {
            this.restoring = true;
            await this.applySurface(place.surface ?? null);
          } else if (
            link &&
            place?.project === link.project &&
            place.edition === link.edition &&
            place.view === link.view
          )
            await this.restorePlace(visit);
          else if (link) {
            this.restoring = true;
            clearTimeout(this.historyTimer);
            await this.openBookmark(link);
          } else if (!this.project && this.fullscreen) {
            this.restoring = true;
            await this.applySurface(null);
          }
        } catch (error) {
          report(error);
        } finally {
          this.restoring = false;
          this.backing = null;
          if (intent === this.historyIntent) {
            this.depth = visit?.depth ?? 0;
            this.remember();
          }
        }
      });
    });
    document.addEventListener('kanava:jumping', () => this.beforeJump());
    document.addEventListener('kanava:jumped', () => this.afterJump());
    // The bubble follows its selection as the text scrolls, and goes when the selection leaves the view.
    this.scroll.addEventListener(
      'scroll',
      () => {
        this.scheduleRemember();
        if (this.bubble.shown) {
          cancelAnimationFrame(this.bubbleFrame);
          this.bubbleFrame = requestAnimationFrame(() => this.updateBubble());
        }
      },
      {passive: true}
    );
    document.addEventListener('focusin', event => {
      const target = event.target instanceof HTMLElement ? event.target : null,
        region = target ? this.regions().find(node => node.contains(target)) : null;
      if (region && target) this.regionFocus.set(region, target);
    });
    this.scroll.addEventListener('keydown', event => this.passageKey(event));
    this.scroll.addEventListener('input', () => {
      if (this.readyViewComplete) {
        this.readyViewComplete = null;
        this.syncInspector();
      }
    });
    // The bubble belongs to a selection in a focused translation.
    this.scroll.addEventListener('focusout', event => {
      if (event.target instanceof HTMLElement && event.target.matches('.target-text')) this.bubble.hide();
    });
    this.scroll.addEventListener('kanava:edition-continued', () => void this.followPassages().catch(report));
    this.hud.setAttribute('role', 'status');
    document.body.append(this.hud);
    // In focus mode the top edge of the window brings the bar back while the pointer is there.
    this.focusEdge.setAttribute('aria-hidden', 'true');
    this.root.append(this.focusEdge);
    document.addEventListener('kanava:theme', () => this.syncChecks());
    // One save state for every surface that saves (H2): passages first, then the rest.
    saveState.register(() => {
      const sessions = [...this.sessions.values()];
      return sessions.some(session => session.conflicted)
        ? 'conflict'
        : sessions.some(session => session.failed)
          ? 'failed'
          : sessions.some(session => session.dirty)
            ? 'saving'
            : null;
    });
    saveState.register(() =>
      pendingPolicies() ||
      workspacePending() ||
      pendingPhonetics() ||
      this.appearance.pending ||
      this.sourceEditor?.pending ||
      this.glossaryTable?.pending
        ? 'saving'
        : null
    );
    saveState.subscribe(kind => this.renderSave(kind));
    saveState.start();
    try {
      this.reviewShown = recoveryStorage.getItem('kanava-reader-review') === 'true';
    } catch {
      /* The choice lasts for this window. */
    }
    window.addEventListener('beforeunload', event => {
      if (
        threadComposing() ||
        this.glossaryTable?.pending ||
        [...this.sessions.values()].some(s => s.dirty) ||
        this.appearance.pending ||
        this.sourceEditor?.pending ||
        pendingPolicies() ||
        workspacePending() ||
        pendingPhonetics()
      ) {
        event.preventDefault();
        void this.flush().catch(report);
      }
    });
    document.addEventListener('paste', event => {
      const target =
        event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[contenteditable]') : null;
      if (target && !event.defaultPrevented) {
        event.preventDefault();
        insertPlainText(target, event.clipboardData?.getData('text/plain') ?? '');
      }
    });
    document.addEventListener('selectionchange', () => {
      cancelAnimationFrame(this.bubbleFrame);
      this.bubbleFrame = requestAnimationFrame(() => this.updateBubble());
      const selection = window.getSelection();
      const parent =
        selection?.anchorNode instanceof HTMLElement
          ? selection.anchorNode
          : selection?.anchorNode?.parentElement;
      const node = parent?.closest<HTMLElement>('[data-side]');
      if (
        node?.dataset.side === 'target' &&
        this.view === 'editor' &&
        this.scroll.contains(node) &&
        !this.sourceEditor
      ) {
        const range = capture(node),
          id = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment),
          eid = this.edition?.translation_edition_id;
        if (range && eid) this.editingSelection = {eid, id, range, text: readText(node)};
      }
      if (
        (node?.dataset.side === 'source' && this.scroll.contains(node)) ||
        (selection && !selection.isCollapsed && parent && !this.scroll.contains(parent))
      )
        this.editingSelection = null;
      this.syncToolbar();
      if (!node || selection?.isCollapsed) return;
      const captured = capture(node);
      if (captured?.text) {
        this.selected = captured;
        this.selectedSide = node.dataset.side as 'source' | 'target';
        this.selectionSegment = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment);
        this.selectionEdition = this.edition?.translation_edition_id ?? null;
        this.selectionBase = readText(node);
        this.scheduleWords();
      }
    });
    document.addEventListener('input', () => requestAnimationFrame(() => this.syncToolbar()));
    document.addEventListener('focusin', event => {
      if (
        event.target instanceof HTMLElement &&
        event.target.closest('.thread-pane textarea,.version-inspector')
      ) {
        this.editingSelection = null;
        this.syncToolbar();
      }
    });
    const entry = link?.project ?? recoveryStorage.getItem('kanava-project');
    if (!link && entry) opening = Workbench.readProject(entry);
    this.appearance.load(await initialAppearance);
    void Promise.all([
      document.fonts.load('24px "Noto Serif Tibetan"', 'བོད་'),
      document.fonts.load('19px Lora', 'Translation')
    ])
      .then(fonts => {
        if (fonts.some(f => f.length === 0))
          notify('A bundled font could not load. The current display is using a fallback.', true);
      })
      .catch(report);
    try {
      if (link) {
        this.restoring = true;
        const prior = (history.state as Visit | null)?.kanava,
          kept = this.keptInspector();
        await this.openBookmark(
          link,
          prior?.project === link.project && prior.edition === link.edition && prior.view === link.view,
          opening
        );
        // A reload returns to the passage as it was: with its inspector open on the same tab, where it was open (X4).
        if (
          kept &&
          link.passage &&
          this.active === link.passage &&
          !this.fullscreen &&
          !this.publishing &&
          !this.focusMode
        )
          await this.openInspector(kept);
      }
    } catch (error) {
      report(error);
    } finally {
      this.restoring = false;
    }
    if (!this.project && !this.fullscreen) {
      const previous = recoveryStorage.getItem('kanava-project');
      if (previous) {
        try {
          await this.openProject(
            previous,
            {project: previous},
            true,
            !link && previous === entry ? opening : undefined
          );
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 404)) report(error);
        }
      }
    }
    if (!this.project) this.empty(this.fullscreen?.name === 'golden');
    this.depth = (history.state as Visit | null)?.depth ?? 0;
    this.remember();
    window.setInterval(() => void this.pollProcessing().catch(() => {}), 1500);
    const pending = await pendingDrafts();
    if (pending.length)
      notify(
        `${pending.length} local draft${pending.length === 1 ? '' : 's'} available for recovery. Open the corresponding passage to review.`
      );
  }
  /** Review the edition's passages under its instructions as they read now, when asked: from the rail's notice of
   * out-of-date reviews, and from the palette at any time, which is how a rewording of the guidelines is followed up. */
  async reviewAgain() {
    const edition = this.edition;
    if (!edition) return;
    await api(`/editions/${edition.translation_edition_id}/review-again`, 'POST');
    notify('Reviewing again under the current instructions. Processing shows the progress.');
  }
  /** Every command, once: the palette lists these, the keyboard reaches them, tooltips show their keys. */
  private registerCommands() {
    // The modes work wherever a project is open: from a place, a mode closes it first. The text's own commands need the text on screen.
    const open = () => !!this.project && !!this.edition,
      modes = open,
      text = () => open() && !this.fullscreen && !this.glossaryTable && !this.publishing,
      editor = () => text() && this.view === 'editor';
    const reading = () => text() && this.view === 'reader' && !!this.viewport;
    const passage = () => text() && !!this.active,
      eid = () => this.edition!.translation_edition_id;
    const tab =
      (name: InspectorTab) =>
      ({keyboard}: {keyboard: boolean}) =>
        this.openTab(name, this.active!, eid(), '', keyboard);
    const changeable = () => editor() && this.canChangePassages();
    // Listed with no passage chosen too, as the menu does, and then says what to do first.
    const onPassage = (run: (id: number) => unknown) => async () => {
      if (this.active) await run(this.active);
      else notify('Click in the passage first.');
    };
    const undoable = (redo: boolean) => editor() && nextUndo(eid(), redo) !== null;
    // The Golden Edition's own Go commands, run by the place itself (golden_edition.ts) while it shows a text.
    const goldenPlace = () => (this.fullscreen?.name === 'golden' ? this.fullscreen : null),
      goldenText = () => goldenPlace()?.body.dataset.goldenText === 'true',
      golden = (name: string) => () =>
        goldenPlace()?.body.dispatchEvent(new CustomEvent('golden-command', {detail: name}));
    this.commands.add(
      {
        id: 'palette',
        title: 'Search',
        group: 'Search',
        chords: [{key: 'k', mod: true}],
        anywhere: true,
        aliases: [
          'Search or run a command',
          'Command palette',
          'Commands',
          'Passages, notes, terms and projects'
        ],
        run: () => this.palette()
      },
      {
        id: 'switcher',
        title: 'Search for a passage or project',
        group: 'Search',
        chords: [{key: 'p', mod: true}],
        anywhere: true,
        aliases: ['Go to', 'Go to a passage, note, term or project', 'Switch', 'Quick open', 'Open'],
        run: () => this.switcher()
      },
      {
        id: 'history.back',
        title: 'Back',
        group: 'Go',
        chords: [{key: 'BracketLeft', mod: true}],
        anywhere: true,
        aliases: ['Previous place', 'Where I was'],
        run: () => this.back()
      },
      {
        id: 'history.forward',
        title: 'Forward',
        group: 'Go',
        chords: [{key: 'BracketRight', mod: true}],
        anywhere: true,
        aliases: ['Next place'],
        run: () => history.forward()
      },
      {
        id: 'region.next',
        title: 'Next region',
        group: 'Go',
        chords: [{key: 'F6'}, {key: 'Period', mod: true, alt: true}],
        anywhere: true,
        aliases: ['Focus the bar, the text or the inspector'],
        run: () => this.cycleRegion(1)
      },
      {
        id: 'region.previous',
        title: 'Previous region',
        group: 'Go',
        chords: [
          {key: 'F6', shift: true},
          {key: 'Period', mod: true, alt: true, shift: true}
        ],
        anywhere: true,
        run: () => this.cycleRegion(-1)
      },
      {
        id: 'passage.next',
        title: 'Next passage',
        group: 'Go',
        keys: 'J',
        when: passage,
        run: () => this.stepLevel(1)
      },
      {
        id: 'passage.previous',
        title: 'Previous passage',
        group: 'Go',
        keys: 'K',
        when: passage,
        run: () => this.stepLevel(-1)
      },
      {
        id: 'passage.edit',
        title: 'Edit the passage',
        group: 'Go',
        keys: '↵ at passage level',
        when: () => editor() && !!this.active,
        run: () => this.editPassage(this.active!)
      },
      {
        id: 'unresolved.next',
        title: 'Next unresolved',
        group: 'Go',
        chords: [{key: 'ArrowDown', mod: true, alt: true}],
        keys: ']',
        when: text,
        run: () => this.moveUnresolved(1)
      },
      {
        id: 'unresolved.previous',
        title: 'Previous unresolved',
        group: 'Go',
        chords: [{key: 'ArrowUp', mod: true, alt: true}],
        keys: '[',
        when: text,
        run: () => this.moveUnresolved(-1)
      },
      {
        id: 'golden.next-open',
        title: 'Next variant to review',
        group: 'Go',
        keys: ']',
        aliases: ['Golden Edition', 'Next open variant', 'Needs review', 'Flagged by review'],
        when: goldenText,
        run: golden('next-open')
      },
      {
        id: 'golden.previous-open',
        title: 'Previous variant to review',
        group: 'Go',
        keys: '[',
        aliases: ['Golden Edition', 'Previous open variant'],
        when: goldenText,
        run: golden('previous-open')
      },
      {
        id: 'golden.next',
        title: 'Next variant',
        group: 'Go',
        keys: 'J',
        aliases: ['Golden Edition'],
        when: goldenText,
        run: golden('next')
      },
      {
        id: 'golden.previous',
        title: 'Previous variant',
        group: 'Go',
        keys: 'K',
        aliases: ['Golden Edition'],
        when: goldenText,
        run: golden('previous')
      },
      {
        id: 'golden.goto',
        title: 'Go to page',
        group: 'Go',
        aliases: ['Golden Edition', 'Page number', 'Folio'],
        when: goldenText,
        run: golden('goto')
      },
      {
        id: 'golden.goto-variant',
        title: 'Go to variant',
        group: 'Go',
        aliases: ['Golden Edition', 'Variant number'],
        when: goldenText,
        run: golden('goto-variant')
      },
      {
        id: 'golden.edit',
        title: 'Edit the text',
        group: 'Edit',
        keys: 'E',
        aliases: ['Golden Edition', 'Emendation', 'Correct the text', 'Change the words', 'Insert', 'Delete'],
        when: goldenText,
        run: golden('edit')
      },
      {
        id: 'golden.add-reading',
        title: 'Add a reading',
        group: 'Edit',
        keys: 'A',
        aliases: ['Golden Edition', 'Own reading', 'New variant', 'Conjecture'],
        when: goldenText,
        run: golden('add-reading')
      },
      {
        id: 'navigate',
        title: 'Contents',
        group: 'Go',
        aliases: ['Outline', 'Headings', 'Navigate passages', 'Minimap', 'Position'],
        when: () => text() && this.layout.rail !== 'none',
        run: () => this.openRail()
      },
      {
        id: 'finding.next',
        title: 'Next passage with findings',
        group: 'Go',
        aliases: ['Next finding', 'Findings'],
        when: text,
        run: () => this.moveFinding(1)
      },
      {
        id: 'finding.previous',
        title: 'Previous passage with findings',
        group: 'Go',
        aliases: ['Previous finding', 'Findings'],
        when: text,
        run: () => this.moveFinding(-1)
      },
      // The Ready shortcut can record from a note without leaving its editor.
      {
        id: 'ready',
        title: 'Mark Ready or reopen review',
        group: 'Passage',
        chords: [{key: 'Enter', mod: true, alt: true}],
        keys: 'R',
        aliases: ['Ready'],
        when: passage,
        run: ({keyboard}) =>
          this.readyFlow.mark(this.active!, !keyboard || !document.activeElement?.matches('.thread-input'))
      },
      {
        id: 'tab.options',
        title: 'Options tab',
        group: 'Passage',
        keys: 'O',
        aliases: ['Other wordings', 'Alternatives', 'Wordings'],
        when: passage,
        run: tab('options')
      },
      {
        id: 'tab.review',
        title: 'Review tab',
        group: 'Passage',
        keys: 'F',
        aliases: ['Findings', 'Suggestions'],
        when: passage,
        run: tab('review')
      },
      {
        id: 'tab.words',
        title: 'Words tab',
        group: 'Passage',
        keys: 'W',
        aliases: ['Dictionaries', 'Glossary terms', 'Translation memory'],
        when: passage,
        run: tab('words')
      },
      {
        id: 'tab.notes',
        title: 'New note',
        group: 'Passage',
        keys: 'N',
        aliases: ['Notes', 'Annotations', 'Passage notes', 'Start a new thread', 'Ask the translator'],
        when: passage,
        run: () => this.newNote(this.active!, eid())
      },
      {
        id: 'tab.history',
        title: 'History tab',
        group: 'Passage',
        keys: 'H',
        aliases: ['Versions', 'Revisions'],
        when: passage,
        run: tab('history')
      },
      {
        id: 'research',
        title: 'Research',
        group: 'Passage',
        chords: [{key: 'r', mod: true, alt: true}],
        aliases: ['Ask AI', 'AI commands', 'Lookup word', 'Find examples'],
        when: text,
        run: ({keyboard}) => this.keyboardResearch(keyboard)
      },
      // Named like the buttons they press (#424); Accept and Decline stay search words.
      {
        id: 'suggestion.accept',
        title: 'Use this wording',
        group: 'Passage',
        chords: [{key: 'y', mod: true, alt: true}],
        aliases: ['Accept the suggestion'],
        when: () => !!this.focusedDecision('accept'),
        run: () => this.focusedDecision('accept')?.click()
      },
      {
        id: 'suggestion.decline',
        title: 'Keep the current one',
        group: 'Passage',
        chords: [{key: 'n', mod: true, alt: true}],
        aliases: ['Decline the suggestion'],
        when: () => !!this.focusedDecision('decline'),
        run: () => this.focusedDecision('decline')?.click()
      },
      {
        id: 'tools',
        title: 'Passage tools',
        group: 'Passage',
        chords: [{key: 'p', mod: true, alt: true}],
        when: () => editor() && !!this.active,
        run: () => this.focusTools()
      },
      {
        id: 'boundaries',
        title: 'Word boundaries',
        group: 'Passage',
        aliases: ['Split words', 'Join words', 'Tokens'],
        when: () => editor() && !!this.active,
        run: () => this.editWordBoundaries(this.active!, eid())
      },
      ...passageStyles.map(
        ([value, label]): Command => ({
          id: `style.${value}`,
          title: `Style: ${label}`,
          group: 'Passage',
          aliases: ['Passage style', 'Format', ...(styleAliases[value] ?? [])],
          when: () => editor() && !!this.active,
          run: () => this.setStyle(value)
        })
      ),
      {
        id: 'inspector.pin',
        title: 'Keep the inspector beside the text',
        group: 'Passage',
        aliases: ['Pin', 'Unpin', 'Float the inspector over the text', 'Dock the inspector'],
        when: () => this.inspectorMotion.open && this.layout.crowded,
        run: () => this.togglePin()
      },
      {
        id: 'inspector.close',
        title: 'Close the inspector',
        group: 'Passage',
        keys: 'Esc',
        when: () => this.inspectorMotion.open,
        run: () => this.closePanel()
      },
      {
        id: 'find',
        title: 'Find in text',
        group: 'Search',
        chords: [{key: 'f', mod: true}],
        keys: '/',
        aliases: ['Search passages', 'Filter passages'],
        when: text,
        run: () => this.openFind()
      },
      {
        id: 'find.project',
        title: 'Project search',
        group: 'Search',
        chords: [{key: 'f', mod: true, shift: true}],
        anywhere: true,
        aliases: ['Search the whole project', 'Search entire project', 'Search all editions and notes'],
        when: open,
        run: () => this.searchProject()
      },
      {
        id: 'find.clear',
        title: 'Show all passages',
        group: 'Search',
        aliases: ['Clear find', 'Clear filter'],
        when: () => text() && this.searching,
        run: () => this.clearFind()
      },
      ...passageFilters
        .filter(([value]) => value !== 'all')
        .map(
          ([value, label]): Command => ({
            id: `filter.${value}`,
            title: `Show only: ${label}`,
            group: 'Search',
            aliases: ['Filter'],
            when: text,
            run: () => this.applyFind({...this.findState, filter: value})
          })
        ),
      {
        id: 'passage.split',
        title: 'Split passage…',
        group: 'Passage',
        keys: 'S',
        aliases: ['Split here', 'Split at caret', 'Divide passage', 'Break passage'],
        when: changeable,
        run: onPassage(id => this.startSplit(id))
      },
      {
        id: 'passage.merge-next',
        title: 'Merge with next passage',
        group: 'Passage',
        keys: 'M',
        aliases: ['Merge passages', 'Merge rows', 'Join passages', 'Join next passage'],
        when: changeable,
        run: onPassage(id => this.mergePassages([id, id + 1]))
      },
      {
        id: 'passage.merge-previous',
        title: 'Merge with previous passage',
        group: 'Passage',
        aliases: ['Merge passages', 'Merge rows', 'Join passages', 'Join previous passage'],
        when: () => changeable() && this.active! > 1,
        run: () => this.mergePassages([this.active! - 1, this.active!])
      },
      {
        id: 'passage.undo-change',
        title: 'Undo split or merge',
        group: 'Passage',
        aliases: ['Undo split', 'Undo merge', 'Unsplit', 'Unmerge'],
        detail: () => {
          const change = this.project?.passage_change;
          return change
            ? change.kind === 'split'
              ? `Passages ${change.after.join(' and ')} become passage ${change.before[0]} again`
              : `Passage ${change.after[0]} becomes passages ${change.before.join(' and ')} again`
            : '';
        },
        when: () => editor() && this.canChangePassages() && !!this.project?.passage_change,
        run: () => this.undoPassageChange()
      },
      {
        id: 'edit.undo',
        title: 'Undo',
        group: 'Edit',
        keys: `${modKey}Z`,
        when: () => undoable(false),
        run: () => this.undoEdition()
      },
      {
        id: 'edit.redo',
        title: 'Redo',
        group: 'Edit',
        keys: `${modKey}⇧Z`,
        when: () => undoable(true),
        run: () => this.undoEdition(true)
      },
      {
        id: 'edit.bold',
        title: 'Bold',
        group: 'Edit',
        keys: `${modKey}B`,
        when: () => this.formattable(),
        run: () => this.formatSelection('bold')
      },
      {
        id: 'edit.italic',
        title: 'Italic',
        group: 'Edit',
        keys: `${modKey}I`,
        when: () => this.formattable(),
        run: () => this.formatSelection('italic')
      },
      {
        id: 'edit.link',
        title: 'Link',
        group: 'Edit',
        keys: `${modKey}K with a selection`,
        when: () => this.formattable(),
        run: () => this.formatSelection('link')
      },
      {
        id: 'save',
        title: 'Save now',
        group: 'Edit',
        chords: [{key: 's', mod: true}],
        anywhere: true,
        aliases: ['Save drafts and appearance', 'Flush'],
        run: () => this.saveAction()
      },
      {
        id: 'view.editor',
        title: 'Translate',
        group: 'View',
        aliases: ['Editor', 'Edit', 'Translation mode'],
        when: modes,
        run: () => this.goToMode('editor')
      },
      {
        id: 'view.reader',
        title: 'Read',
        group: 'View',
        aliases: ['Reader', 'Reading mode'],
        when: modes,
        run: () => this.goToMode('reader')
      },
      {
        id: 'reading.review',
        title: 'Show review state',
        group: 'View',
        aliases: ['Reading', 'Passage state in Read', 'Review state'],
        when: reading,
        run: () => this.setReviewShown(!this.reviewShown)
      },
      ...Object.entries(layouts).map(
        ([value, label]): Command => ({
          id: `reading.layout.${value}`,
          title: `Reading layout: ${label}`,
          group: 'View',
          aliases: ['Reading', 'Read layout'],
          when: reading,
          run: () => this.setReadingLayout(value as keyof typeof layouts)
        })
      ),
      {
        id: 'contents.toggle',
        title: 'Show or hide contents',
        group: 'View',
        aliases: ['Hide contents', 'Show contents', 'Collapse contents', 'Sidebar', 'Outline'],
        when: () => text() && this.layout.rail !== 'none',
        run: () => this.toggleRail()
      },
      {
        id: 'focus',
        title: 'Focus mode',
        group: 'View',
        chords: [{key: 'Period', mod: true}],
        aliases: ['Hide the bar', 'Distraction free', 'Typewriter', 'Zen'],
        when: () => this.focusMode || text(),
        run: () => this.setFocus(!this.focusMode)
      },
      {
        id: 'theme.dark',
        title: 'Theme: Dark',
        group: 'View',
        aliases: ['Dark theme', 'Night'],
        run: () => this.appearance.choose('theme', 'dark')
      },
      {
        id: 'theme.daylight',
        title: 'Theme: Daylight',
        group: 'View',
        aliases: ['Daylight theme', 'Light theme', 'Bright room'],
        run: () => this.appearance.choose('theme', 'daylight')
      },
      {
        id: 'theme.system',
        title: 'Theme: Match the system',
        group: 'View',
        aliases: ['System theme', 'Automatic theme'],
        run: () => this.appearance.choose('theme', 'system')
      },
      {
        id: 'text.larger',
        title: 'Larger text',
        group: 'Text',
        chords: [{key: 'Equal', mod: true, alt: true}],
        aliases: ['Bigger text', 'Font size'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.textSize(1)
      },
      {
        id: 'text.smaller',
        title: 'Smaller text',
        group: 'Text',
        chords: [{key: 'Minus', mod: true, alt: true}],
        aliases: ['Font size'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.textSize(-1)
      },
      {
        id: 'text.default',
        title: 'Default text size',
        group: 'Text',
        chords: [{key: 'Digit0', mod: true, alt: true}],
        aliases: ['Reset text size'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.textSize(0)
      },
      {
        id: 'text.looser',
        title: 'Looser line spacing',
        group: 'Text',
        aliases: ['Line height', 'Leading'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.lineSpacing(1)
      },
      {
        id: 'text.tighter',
        title: 'Tighter line spacing',
        group: 'Text',
        aliases: ['Line height', 'Leading'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.lineSpacing(-1)
      },
      {
        id: 'text.spacing',
        title: 'Default line spacing',
        group: 'Text',
        aliases: ['Line height', 'Leading'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.lineSpacing(0)
      },
      {
        id: 'text.wider',
        title: 'Wider translation measure',
        group: 'Text',
        aliases: ['Line length', 'Column width'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.measureStep(1)
      },
      {
        id: 'text.narrower',
        title: 'Narrower translation measure',
        group: 'Text',
        aliases: ['Line length', 'Column width'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.measureStep(-1)
      },
      {
        id: 'text.measure',
        title: 'Default translation measure',
        group: 'Text',
        aliases: ['Line length', 'Column width'],
        when: () => !!this.appearance.parameters.length,
        run: () => this.measureStep(0)
      },
      {
        id: 'settings',
        title: 'Settings',
        group: 'Settings',
        chords: [{key: 'Comma', mod: true, alt: true}],
        anywhere: true,
        aliases: ['Preferences', 'Options'],
        run: () => this.openSettings()
      },
      {
        id: 'manage',
        title: 'Project settings',
        group: 'Settings',
        aliases: ['Projects and editions', 'Manage', 'Archive', 'Rename', 'General'],
        when: () => !!this.settingsProject(),
        run: () => this.openSettings('general')
      },
      {
        id: 'manage.access',
        title: 'Access',
        group: 'Settings',
        aliases: ['Project access', 'Share project', 'Add collaborator', 'Add editor'],
        when: () => !!hostedAccount && !!this.settingsProject(),
        run: () => this.openSettings('access')
      },
      {
        id: 'manage.processing',
        title: 'Processing settings',
        group: 'Settings',
        aliases: ['Pipeline', 'Processing mode', 'Auto-fix rounds', 'Batch size'],
        when: () => !!this.settingsProject(),
        run: () => this.openSettings('processing')
      },
      {
        id: 'source',
        title: 'Sources',
        group: 'Settings',
        aliases: ['Source editions', 'Original source'],
        when: () => !!this.settingsProject(),
        detail: () =>
          this.project?.source_editions.find(
            item => item.source_edition_id === this.edition?.source_edition_id
          )?.name ?? '',
        run: () => this.openSettings('sources')
      },
      {
        id: 'editions',
        title: 'Editions',
        group: 'Settings',
        aliases: ['Translation editions', 'Languages'],
        when: () => !!this.settingsProject(),
        run: () => this.openSettings('editions')
      },
      {
        id: 'edition.add',
        title: 'Add edition',
        group: 'Project',
        aliases: ['New translation edition'],
        when: () => open() && !this.project!.project.archived,
        run: () => this.projectSettingsAt('editions', settings => settings.addEdition())
      },
      {
        id: 'language.add',
        title: 'Add language',
        group: 'Project',
        aliases: ['Add target language', 'New target language'],
        when: () => open() && !this.project!.project.archived,
        run: () => this.projectSettingsAt('editions', settings => settings.addLanguage())
      },
      {
        id: 'models.settings',
        title: 'Models',
        group: 'Settings',
        aliases: ['Model catalog and roles', 'Primary', 'Secondary', 'Tertiary'],
        run: () => this.openSettings('models')
      },
      {
        id: 'connections.settings',
        title: 'Connections',
        group: 'Settings',
        aliases: ['Connect Claude', 'Connect Codex', 'Connect Gemini', 'Model sign-in', 'Antigravity'],
        run: () => this.openSettings('connections')
      },
      {
        id: 'dictionaries',
        title: 'Dictionaries',
        group: 'Settings',
        aliases: ['Padma', 'Dictionary sources'],
        run: () => this.openSettings('dictionaries')
      },
      {
        id: 'backups',
        title: 'Backups',
        group: 'Settings',
        aliases: ['Library backups'],
        run: () => this.openSettings('backups')
      },
      {
        id: 'appearance',
        title: 'Appearance',
        group: 'Settings',
        aliases: ['Typography', 'Colours', 'Fonts'],
        run: () => this.openSettings('appearance')
      },
      {
        id: 'workspace',
        title: 'Workspace',
        group: 'Settings',
        aliases: ['Inspector width', 'Layout'],
        run: () => this.openSettings('workspace')
      },
      {
        id: 'agents.settings',
        title: 'Agent access',
        group: 'Settings',
        aliases: ['Agent credentials', 'Revoke agent access', 'Signed in as'],
        when: () => !!hostedAccount,
        run: () => this.openSettings('agents')
      },
      {
        id: 'glossary',
        title: 'Glossary',
        group: 'Project',
        aliases: ['Terms', 'Glossary collections'],
        when: open,
        run: () => this.openFullscreen('glossary')
      },
      {
        id: 'guidelines',
        title: 'Guidelines',
        group: 'Project',
        aliases: ['Translation guidelines', 'Style and voice'],
        when: open,
        run: () => this.openFullscreen('guidelines')
      },
      {
        id: 'references',
        title: 'References',
        group: 'Project',
        aliases: ['Bibliography', 'Witnesses', 'Project bibliography', 'Project witnesses', 'Sigla'],
        when: open,
        run: () => this.openFullscreen('references')
      },
      {
        id: 'notes',
        title: 'Notes',
        group: 'Project',
        aliases: ['Project notes', 'All notes', 'Threads', 'Annotations'],
        when: open,
        run: () => this.projectNotes()
      },
      {
        id: 'processing.history',
        title: 'Processing',
        group: 'Project',
        aliases: [
          'Processing status',
          'What the AI is doing',
          'Retry',
          'Blocked',
          'Processing history',
          'Runs',
          'Jobs'
        ],
        when: open,
        run: () => this.openFullscreen('processing')
      },
      {
        id: 'review.again',
        title: 'Review again',
        group: 'Project',
        aliases: [
          'Review this edition again',
          'Review under the current instructions',
          'Review after a guidelines change',
          'AI review'
        ],
        when: () => open() && this.project!.pipeline.auto_review !== false && !this.edition!.archived,
        run: () => this.reviewAgain()
      },
      {
        id: 'source.edit',
        title: 'Edit source',
        group: 'Project',
        aliases: ['Edit the Tibetan', 'Source draft', 'Split or join passages', 'Resume source draft'],
        when: () => open() && !this.project!.project.archived,
        run: () => this.editSource()
      },
      {
        id: 'publish',
        title: 'Publish',
        group: 'View',
        aliases: ['Export', 'PDF', 'Publishing mode', 'Publication'],
        when: modes,
        run: () => this.goToMode('publish')
      },
      {
        id: 'library',
        title: 'Library',
        group: 'Library',
        aliases: [
          'Projects',
          'Texts',
          'Open a project',
          'Library table',
          'Project overview',
          'Project status',
          'Review backlog'
        ],
        run: () => this.openLibrary()
      },
      {
        id: 'new',
        title: 'New project',
        group: 'Library',
        aliases: ['New translation', 'Import a text', 'Create a project', 'Tibetan text'],
        run: () => this.newProject('text')
      },
      {
        id: 'new.golden',
        title: 'New project from a Golden Edition',
        group: 'Library',
        aliases: ['Prepare a Golden Edition', 'Golden Edition', 'Collate source witnesses'],
        run: () => this.newProject('golden')
      },
      {
        id: 'new.import',
        title: 'New project from completed work',
        group: 'Library',
        aliases: ['Import completed work', 'Import a package', 'Completed work'],
        run: () => this.newProject('import')
      },
      {
        id: 'shortcuts',
        title: 'Keyboard shortcuts',
        group: 'Help',
        chords: [{key: 'Slash', mod: true}],
        anywhere: true,
        aliases: ['Keys', 'Help'],
        run: () => this.openSettings('shortcuts')
      },
      {id: 'menu', title: 'Application menu', group: 'Help', run: () => this.toggleMenu()}
    );
  }
  /** Search (⌘K, the bar's field): one field over this text's passages, projects, glossary terms, the project's notes and
   * every command that applies now, with a way on to the whole project. ⌘P opens the same Search with places before commands. */
  private palette() {
    this.search(true);
  }
  private switcher() {
    this.search(false);
  }
  private search(commandsFirst: boolean) {
    if (this.quick.open) {
      this.quick.close();
      return;
    }
    const project = this.project,
      edition = this.edition,
      viewport = this.viewport,
      projectId = project?.project.project_id;
    const editions = (): Entry[] =>
      project && edition && !this.sourceEditor
        ? project.editions
            .filter(e => !e.archived && e.translation_edition_id !== edition.translation_edition_id)
            .map(e => ({
              id: 'edition:' + e.translation_edition_id,
              title: `Edition: ${e.name} · ${e.target_language}`,
              section: 'View',
              aliases: ['Switch edition', 'Translation edition'],
              run: () => this.switchEdition(e.translation_edition_id)
            }))
        : [];
    const actions = (query: string): Entry[] => {
      const pipeline: Entry[] =
        project && !project.project.archived
          ? pipelineStages.map(([stage, title]) => ({
              id: 'pipeline:' + stage,
              title,
              section: 'Project pipeline',
              checked: () => project.pipeline[stage],
              // A switch that starts or stops AI work says what it did and offers to undo it (coherence review W3).
              run: async () => {
                await this.setPipeline(project, stage);
                notifyUndo(`${title} ${project.pipeline[stage] ? 'on' : 'off'}.`, () =>
                  this.setPipeline(project, stage)
                );
              }
            }))
          : [];
      const all: Entry[] = [
        ...pipeline,
        ...this.commands
          .available()
          .filter(command => command.id !== 'palette')
          .map(command => ({
            id: command.id,
            title: command.title,
            detail: command.detail?.() || undefined,
            section: command.group,
            keys: this.commands.keysOf(command.id),
            aliases: command.aliases,
            run: () => this.commands.run(command.id, true)
          })),
        ...editions()
      ];
      const order = (entry: Entry) => groups.indexOf(entry.section as Group);
      // With no words, Search lists what applies now and never a switch: Enter on an empty query changes nothing (Q9).
      if (!query)
        return all
          .filter(entry => !entry.checked)
          .map((entry, index) => ({entry, index}))
          .sort((a, b) => order(a.entry) - order(b.entry) || a.index - b.index)
          .map(({entry}) => entry);
      // With words, commands come first (they answer at once, so the list below them can fill in without moving them), and only the best few.
      // A command found only by its group's name ranks below every command its own words match.
      return all
        .map((entry, index) => ({
          entry,
          index,
          rank:
            score(query, entry.title, ...(entry.aliases ?? [])) * 2 || (score(query, entry.section) ? 1 : 0)
        }))
        .filter(item => item.rank)
        .sort((a, b) => b.rank - a.rank || a.index - b.index)
        .slice(0, 6)
        .map(({entry}) => ({...entry, section: entry.checked ? entry.section : 'Commands'}));
    };
    const words = (query: string) =>
      !!projectId && !!edition && !this.sourceEditor && Array.from(query).length >= 2 && !/^\d+$/.test(query);
    // This text's passages: by number, or by words in the Tibetan or this edition's translation.
    const passages: Source = async (query, signal) => {
      if (!edition || !viewport || this.sourceEditor) return [];
      // Go to (⌘P) opens on passages: with no words yet, the ones from where you are.
      if (!query)
        return commandsFirst
          ? []
          : this.nearPassages(viewport).map(id => ({
              id: 'passage:' + id,
              title: passageLabel(id),
              section: 'Passages',
              detail:
                readText(
                  this.scroll.querySelector(`[data-segment="${id}"] [data-side="target"]`) ??
                    document.createElement('span')
                ) || undefined,
              run: () => this.goToPassage(id)
            }));
      if (/^\d+$/.test(query)) {
        const id = Number(query);
        if (id < 1 || id > viewport.total) return [];
        return [
          {
            id: 'passage:' + id,
            title: `Passage ${id}`,
            section: 'Passages',
            detail: viewport.contains(id) ? undefined : 'Outside the current find: shows all passages',
            run: () => this.goToPassage(id)
          }
        ];
      }
      if (!words(query) || !(await settled(signal))) return [];
      // Ask for this text's Tibetan and this edition's translation only, so notes and other editions never fill the page (#329).
      const filters: Record<string, string>[] = [
        {scope: 'source', text_version_id: edition.text_version_id},
        {scope: 'target', translation_edition_id: edition.translation_edition_id}
      ];
      const pages = await Promise.all(
        filters.map(filter =>
          api<{entries: ProjectMatch[]}>(
            `/projects/${projectId}/search?` + new URLSearchParams({query, ...filter})
          )
        )
      );
      if (signal.aborted) return [];
      const found: Entry[] = [],
        seen = new Set<number>();
      for (const match of pages
        .flatMap(page => page.entries)
        .sort((a, b) => (a.segment_id ?? 0) - (b.segment_id ?? 0))) {
        const here =
          match.segment_id !== null &&
          (match.kind === 'source'
            ? match.text_version_id === edition.text_version_id
            : match.kind === 'target' && match.translation_edition_id === edition.translation_edition_id);
        if (!here || seen.has(match.segment_id!)) continue;
        seen.add(match.segment_id!);
        found.push({
          id: 'passage:' + match.segment_id,
          title: `Passage ${match.segment_id}`,
          section: 'Passages',
          detail: excerptLine(match),
          detailLang: match.kind === 'source' ? 'bo' : undefined,
          run: () => this.goToPassage(match.segment_id!)
        });
        if (found.length === 8) break;
      }
      return found;
    };
    // The project's notes, by the words in them.
    const notes: Source = async (query, signal) => {
      if (!words(query) || !(await settled(signal))) return [];
      const page = await api<{entries: ProjectMatch[]}>(
        `/projects/${projectId}/search?` + new URLSearchParams({query, scope: 'annotations', limit: '5'})
      );
      if (signal.aborted) return [];
      return page.entries.map((match, index) => ({
        id: `note:${match.annotation_id ?? index}:${match.field ?? ''}:${match.start}`,
        title: excerptLine(match),
        detail: matchPlace(match),
        section: 'Notes',
        run: () => this.navigateProjectMatch(match)
      }));
    };
    const terms: Source = async (query, signal) => {
      if (!projectId || !edition || !query || /^\d+$/.test(query) || !(await settled(signal))) return [];
      const page = await api<{
        entries: {
          kind: string;
          collection_id: string;
          collection_name: string;
          entry_id: string;
          cells?: string[];
          editable: boolean;
        }[];
      }>(
        `/projects/${projectId}/glossary/search?` +
          new URLSearchParams({
            edition_id: edition.translation_edition_id,
            query,
            collection: 'all',
            offset: '0',
            limit: '8'
          })
      );
      if (signal.aborted) return [];
      // A term Glossary offers only to browse and copy (another project's collection) opens there, never in the table.
      return page.entries
        .filter(entry => entry.kind === 'glossary')
        .slice(0, 8)
        .map(entry => ({
          id: 'term:' + entry.entry_id,
          title: entry.cells?.[0] || 'Unfinished term',
          titleLang: 'bo',
          detail: [entry.cells?.[1], entry.collection_name].filter(Boolean).join(' · '),
          section: 'Glossary terms',
          run: async () => {
            if (entry.editable) return this.openGlossaryTable(entry.collection_id, entry.entry_id);
            await this.openPanel('glossary');
            await this.glossaryPane?.find(entry.cells?.[0] || query, entry.entry_id);
          }
        }));
    };
    // Projects, the same search as the Library's: titles, authors and text. ⌘P lists them before anything is typed.
    const projects: Source = async (query, signal) => {
      if (!query && commandsFirst) return [];
      if ((/^\d+$/.test(query) && project) || (query && !(await settled(signal)))) return [];
      const page = await api<{entries: {project_id: string; title: string; author?: string | null}[]}>(
        '/library?' + new URLSearchParams({query, offset: '0', limit: query ? '8' : '12'})
      );
      if (signal.aborted) return [];
      return page.entries.map(item => ({
        id: 'project:' + item.project_id,
        title: item.title,
        titleLang: /[ༀ-࿿]/u.test(item.title) ? 'bo' : undefined,
        detail: item.author || undefined,
        section: 'Projects',
        run: () => this.goToText(item.project_id)
      }));
    };
    // Every edition, earlier Tibetan text and note, with scopes and paging, in its own place.
    const whole: Source = query =>
      query && project
        ? [
            {
              id: 'search.project',
              title: `Project search for “${query}”`,
              section: 'Project search',
              keys: this.commands.keysOf('find.project'),
              run: () => this.searchProject(query, 'all')
            }
          ]
        : [];
    const switcherProjects: Source = async (query, signal) => {
      try {
        const found = await projects(query, signal);
        return query ? found : [...found, ...actions(query)];
      } catch (error) {
        if (query) throw error;
        if (signal.aborted) return [];
        report(error);
        return actions(query);
      }
    };
    const places = [passages, projects, terms, notes];
    this.quick.show({
      label: 'Search',
      placeholder: commandsFirst
        ? 'Search passages, projects, terms, notes and commands'
        : 'Go to a passage by its number or words, or a note, term or project',
      empty: 'Nothing matches.',
      sources: commandsFirst
        ? [actions, ...places, whole]
        : [passages, switcherProjects, terms, notes, query => (query ? actions(query) : []), whole]
    });
  }
  /** The passages Go to offers before any words: the active one and the next few, or the first few in view. */
  private nearPassages(viewport: TextViewport) {
    const items = viewport.items,
      from = this.active ?? viewport.visibleRange()?.first ?? items[0]?.segment_id;
    const at = Math.max(
      0,
      items.findIndex(item => item.segment_id === from)
    );
    return items.slice(at, at + 6).map(item => item.segment_id);
  }
  async goToPassage(id: number, level = true) {
    await this.jump(async () => {
      await this.closeGlossaryTable(false);
      await this.leavePublish(false);
      await this.closeFullscreen(false);
      if (!this.viewport?.contains(id)) await this.applyFind({...this.findState, query: '', filter: 'all'});
      await this.viewport?.jump(id);
      await this.activate(id);
      if (this.view === 'editor' && level) this.passageLevel(id);
    });
  }
  async goToText(id: string) {
    await this.jump(() => this.openProject(id));
  }
  /** A passage a problem in Publish names: Translate, on the edition the publication uses, at that passage (E2). */
  private openProblem(edition: string | null, id: number) {
    return this.jump(async () => {
      const project = this.project?.project.project_id;
      if (!project) return;
      await this.openBookmark({project, ...(edition ? {edition} : {}), view: 'editor'});
      await this.goToPassage(id);
    });
  }
  async openBookmark(
    link: ProjectLink,
    recoverSurface = false,
    opening?: ReturnType<typeof Workbench.readProject>
  ): Promise<void> {
    if (this.project?.project.project_id !== link.project) {
      try {
        await this.openProject(link.project, link, recoverSurface, opening);
      } catch (error) {
        if (error instanceof ApiError && error.code === 'EDITION_UNAVAILABLE') {
          // A link to passages as they were before a split or a merge opens them where they are.
          const now = await this.editionNow(
            await api(`/projects/${link.project}`),
            link.edition!,
            link.passage
          );
          if (!now) throw new Error(error.message);
          return this.openBookmark(
            {
              ...link,
              edition: now.edition.translation_edition_id,
              ...(now.segment ? {passage: now.segment} : {})
            },
            recoverSurface
          );
        }
        if (error instanceof ApiError && error.status === 404)
          throw new Error('This linked project is unavailable in the current library.');
        throw error;
      }
    } else {
      if (this.project.project.archived)
        throw new Error('This linked project is unavailable in the current library.');
      if (
        link.edition &&
        !this.project.editions.some(
          edition =>
            edition.translation_edition_id === link.edition &&
            edition.project_id === link.project &&
            !edition.archived
        )
      ) {
        const now = await this.editionNow(this.project, link.edition, link.passage);
        if (!now) throw new Error('This linked edition is unavailable in the requested project.');
        link = {
          ...link,
          edition: now.edition.translation_edition_id,
          ...(now.segment ? {passage: now.segment} : {})
        };
      }
      await this.flush();
      await this.closeGlossaryTable(false);
      await this.closeFullscreen(false);
      if (link.edition) await this.switchEdition(link.edition);
      if (link.view === 'publish') await this.publish();
      else if (link.view && (this.publishing || link.view !== this.view)) await this.switchView(link.view);
    }
    // Then the passage the link names, and the places over the text.
    if (this.project?.project.project_id !== link.project || !this.edition) return;
    const passage = link.passage,
      viewport = this.viewport;
    if (passage && viewport && !this.publishing) {
      if (!viewport.contains(passage) && this.searching) await this.clearFind();
      if (this.viewport === viewport && viewport.contains(passage)) {
        await viewport.jump(passage);
        await this.activate(passage);
      }
    }
    const place = link.place as View | undefined,
      child = link.child as View | undefined;
    if (place && views.includes(place))
      await this.applySurface({
        place,
        ...(link.section ? {section: link.section} : {}),
        ...(child && views.includes(child) ? {child} : {}),
        ...(link.of ? {of: link.of} : {})
      });
  }
  /** Whether a history entry shows the same text as now, in the same mode and passage: only its places can differ. */
  private sameText(place: Place) {
    const now = this.place();
    return (
      !!now &&
      now.project === place.project &&
      now.edition === place.edition &&
      now.view === place.view &&
      now.segment === place.segment
    );
  }
  async switchEdition(id: string) {
    const project = this.project,
      next = project?.editions.find(e => e.translation_edition_id === id && !e.archived);
    if (!project || !next || this.edition?.translation_edition_id === id) return;
    await this.jump(async () => {
      await this.flush();
      if (this.project !== project) return;
      this.edition = next;
      this.active = null;
      this.activeState = null;
      this.editingSelection = null;
      this.publication?.follow(project, next);
      this.rememberView();
      this.renderHeader();
      if (this.inspectorMotion.open) await this.renderPanel();
      await this.loadRows();
      await this.refreshEditionPlaces();
    });
  }

  // Back and forward: each jump leaves an entry in the window's history for where you were, and so does opening a place.
  private place(): Place | null {
    if (!this.project || !this.edition) return null;
    return {
      project: this.project.project.project_id,
      edition: this.edition.translation_edition_id,
      view: this.publishing ? 'publish' : this.view,
      segment: this.active,
      position: this.viewport?.location() ?? null,
      surface: this.surface()
    };
  }
  /** The places on screen, for the URL and history: the first place, its section and the child opened from it. */
  private surface(): Surface | null {
    const top = this.fullscreen;
    if (!top || top.name === 'golden') return null;
    const root = top.parent ?? top,
      child = top.parent ? top : null;
    // Settings is never its own child: a section and another project belong to whichever of the two is Settings.
    const settings = root.name === 'settings' ? root : child?.name === 'settings' ? child : null,
      section = root.section ?? child?.section;
    const of =
      settings?.project && settings.project !== this.project?.project.project_id
        ? settings.project
        : undefined;
    return {
      place: root.name,
      ...(section ? {section} : {}),
      ...(child ? {child: child.name} : {}),
      ...(of ? {of} : {})
    };
  }
  remember(push = false) {
    const golden = this.fullscreen?.parent ?? this.fullscreen;
    if (golden?.name === 'golden' && golden.project) {
      if (push) this.depth++;
      history[push ? 'pushState' : 'replaceState'](
        {depth: this.depth},
        '',
        projectURL({project: golden.project})
      );
      return;
    }
    const place = this.place();
    if (!place) {
      // The Library home keeps its place in the count of entries, so Back knows there is one before it.
      if (!this.project)
        history.replaceState({depth: this.depth} satisfies Partial<Visit>, '', projectURL(null));
      return;
    }
    if (push) this.depth++;
    history[push ? 'pushState' : 'replaceState'](
      {kanava: place, depth: this.depth} satisfies Visit,
      '',
      projectURL({...place, ...place.surface, passage: place.segment})
    );
  }
  /** Scrolling and activation keep the current entry up to date, so Back returns to where you actually were. */
  scheduleRemember() {
    if (this.jumping || this.restoring) return;
    clearTimeout(this.historyTimer);
    this.historyTimer = window.setTimeout(() => {
      if (!this.jumping && !this.restoring) this.remember();
    }, 400);
  }
  private beforeJump() {
    if (this.jumping || this.restoring) return false;
    clearTimeout(this.historyTimer);
    this.remember();
    this.departure = this.place();
    this.jumping = true;
    return true;
  }
  /** A jump that went somewhere adds an entry; one that stayed in place does not. */
  private afterJump() {
    if (!this.jumping) return;
    this.jumping = false;
    const from = this.departure,
      to = this.place();
    this.departure = null;
    if (this.fullscreen?.name === 'golden' && this.fullscreen.project) {
      this.remember(!!from && from.project !== this.fullscreen.project);
      return;
    }
    // Leaving a place is going somewhere too: Back returns to it.
    const same =
      !!from &&
      !!to &&
      from.project === to.project &&
      from.edition === to.edition &&
      from.view === to.view &&
      from.segment === to.segment &&
      from.position?.segment_id === to.position?.segment_id;
    if (to)
      this.remember(
        !!from && !(same && JSON.stringify(from.surface ?? null) === JSON.stringify(to.surface ?? null))
      );
  }
  async jump<T>(go: () => Promise<T>) {
    const own = this.beforeJump();
    try {
      return await go();
    } finally {
      if (own) this.afterJump();
    }
  }
  private back() {
    if (this.depth > 0) history.back();
    else notify('No earlier place to go back to.');
  }
  private async restorePlace(visit: Visit | null) {
    this.depth = visit?.depth ?? 0;
    let place = visit?.kanava;
    if (!place) return;
    this.restoring = true;
    clearTimeout(this.historyTimer);
    const level =
      document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row');
    try {
      await this.flush();
      await this.closeGlossaryTable(false);
      await this.closeFullscreen(false);
      if (this.project?.project.project_id !== place.project)
        await this.openProject(place.project, {project: place.project});
      const now =
        this.project &&
        (await this.editionNow(this.project, place.edition, place.segment ?? place.position?.segment_id));
      if (!now) throw new Error('This history entry’s edition is unavailable in the requested project.');
      const edition = now.edition;
      // Passages split or merged since have other numbers: Back goes to where the passage is.
      if (edition.translation_edition_id !== place.edition)
        place = {...place, segment: place.segment && now.segment, position: null};
      const target = place.position?.segment_id ?? place.segment ?? now.segment;
      await this.switchEdition(edition.translation_edition_id);
      // A Publish entry keeps the text's own mode and place under it.
      const publish = place.view === 'publish';
      if (!publish && (this.publishing || place.view !== this.view)) await this.switchView(place.view);
      // A place outside the current find is shown by showing every passage again.
      if (target && this.viewport && !this.viewport.contains(target) && this.searching)
        await this.clearFind();
      const viewport = this.viewport;
      if (viewport && place.position && viewport.contains(place.position.segment_id))
        await viewport.jump(place.position.segment_id, place.position);
      else if (viewport && target && viewport.contains(target)) await viewport.jump(target);
      if (viewport && place.segment && viewport.contains(place.segment)) {
        await this.activate(place.segment);
        if (level && this.view === 'editor' && !publish) this.passageLevel(place.segment, false);
      }
      if (publish) await this.publish();
      await this.applySurface(place.surface ?? null);
    } finally {
      this.restoring = false;
    }
  }

  // Regions: F6 (or ⌘⌥.) moves between the bar, the toolbar, the text or a full-screen view, and the inspector.
  private regions() {
    const list = [this.appbar];
    if (this.glossaryTable) return [...list, this.glossaryTable.root];
    if (this.fullscreen) list.push(this.fullscreen.root);
    else if (this.publishing && this.publication) list.push(this.publication.root);
    else {
      if (this.top.childElementCount) list.push(this.top);
      if (this.layout.rail !== 'none' && this.rail.node.checkVisibility()) list.push(this.rail.node);
      list.push(this.scroll);
    }
    if (this.inspectorMotion.open) list.push(this.inspector);
    return list;
  }
  private cycleRegion(direction: number) {
    const list = this.regions(),
      at = list.findIndex(region => region.contains(document.activeElement));
    this.enterRegion(
      at < 0
        ? (this.fullscreen?.root ?? (this.publishing ? this.publication?.root : undefined) ?? this.scroll)
        : list[(at + direction + list.length) % list.length]
    );
  }
  enterRegion(region: HTMLElement) {
    // The inspector is entered at its selected tab, unless focus was last on something inside the tab.
    const last = this.regionFocus.get(region);
    if (
      last?.isConnected &&
      region.contains(last) &&
      last.checkVisibility() &&
      !last.closest('[inert]') &&
      !last.matches('[role=tab]')
    ) {
      if (!last.matches('.pair-row')) {
        last.focus({preventScroll: true});
        return;
      }
      if (this.passageLevel(Number(last.dataset.segment))) return;
    }
    if (region === this.scroll) {
      const id = this.active ?? this.viewport?.segmentId;
      if (id && this.passageLevel(id)) return;
    }
    if (region === this.inspector) {
      this.tabs.get(this.tab)?.focus({preventScroll: true});
      return;
    }
    const first = [
      ...region.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]'
      )
    ].find(node => node.checkVisibility() && !node.closest('[inert]'));
    (first ?? region).focus({preventScroll: true});
  }

  // Passage level (navigation mode): Esc from the text focuses the passage itself, where single keys act on it.
  private passageKey(event: KeyboardEvent) {
    const row =
      event.target instanceof HTMLElement && event.target.matches('.pair-row') ? event.target : null;
    if (
      !row ||
      !this.edition ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.metaKey ||
      event.ctrlKey ||
      event.altKey
    )
      return;
    const id = Number(row.dataset.segment),
      eid = this.edition.translation_edition_id,
      key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const actions: Record<string, () => unknown> = {
      j: () => this.stepLevel(1),
      ArrowDown: () => this.stepLevel(1),
      k: () => this.stepLevel(-1),
      ArrowUp: () => this.stepLevel(-1),
      Enter: () => this.editPassage(id),
      r: () => this.readyFlow.mark(id),
      o: () => this.openTab('options', id, eid, '', false),
      f: () => this.openTab('review', id, eid, '', false),
      w: () => this.openTab('words', id, eid, '', false),
      n: () => this.newNote(id, eid),
      s: () => this.startSplit(id),
      m: () => this.mergePassages([id, id + 1]),
      h: () => this.openTab('history', id, eid, '', false),
      '/': () => this.openFind(),
      ']': () => this.moveUnresolved(1, true),
      '[': () => this.moveUnresolved(-1, true)
    };
    const action = actions[key];
    if (!action) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.repeat && !['j', 'k', 'ArrowDown', 'ArrowUp'].includes(key)) return;
    void Promise.resolve(action()).catch(report);
  }

  // Find (⌘F): the find bar holds the words, the scope and the passage filter, with counts.
  get searching() {
    return !!this.searchQuery || this.passageFilter !== 'all';
  }
  get findState(): Find {
    return {query: this.searchQuery, scope: this.searchScope, filter: this.passageFilter};
  }
  /** Find's marks and its place among them (coherence review W2): every occurrence in the passages on screen is marked, and
   * Enter steps through them in reading order, the Tibetan's before the translation's in each passage. */
  findAt = 0;

  private theme() {
    return String(this.appearance.parameters.length ? this.appearance.current('theme') : 'dark');
  }
  /** Read's layout and review state, from the bar's Reading control. */
  private readingButton: HTMLButtonElement | null = null;
  private readingPanel: FloatingPanel | null = null;
  private readingMenu(trigger: HTMLButtonElement) {
    if (this.readingPanel?.trigger === trigger && this.readingPanel.open) {
      void this.readingPanel.set(false, true);
      return;
    }
    this.readingPanel?.dispose();
    const menu = (this.readingPanel = new FloatingPanel(trigger, 'Reading', true));
    menu.body.classList.add('app-menu');
    for (const [value, label] of Object.entries(layouts)) {
      const item = button(
        label,
        async () => {
          await menu.set(false, true);
          this.setReadingLayout(value as keyof typeof layouts);
        },
        'quiet'
      );
      item.setAttribute('role', 'menuitemradio');
      item.setAttribute('aria-checked', String(this.viewport?.readingLayout === value));
      menu.body.append(item);
    }
    const review = button(
      'Show review state',
      async () => {
        await menu.set(false, true);
        this.setReviewShown(!this.reviewShown);
      },
      'quiet'
    );
    review.setAttribute('role', 'menuitemcheckbox');
    review.setAttribute('aria-checked', String(this.reviewShown));
    menu.body.append(el('div', 'menu-rule'), review);
    void menu.set(true, true);
  }
  syncChecks() {
    if (this.readingButton)
      this.readingButton.textContent = layouts[this.viewport?.readingLayout ?? 'target_source'] ?? 'Reading';
    for (const [item, checked] of this.menuChecks) item.setAttribute('aria-checked', String(checked()));
    for (const [item, enabled] of this.menuEnabled) {
      const on = enabled();
      item.setAttribute('aria-disabled', String(!on));
      item.dataset.tooltip = on
        ? ''
        : item.dataset.command === 'manage'
          ? 'Open a project first'
          : item.dataset.command?.startsWith('passage.') && this.project && this.edition
            ? this.passageChangeBar() || 'Select a passage first'
            : 'Open a project with an edition first';
      if (on) delete item.dataset.tooltip;
    }
  }
  hudTimer = 0;
  /** Publish, the mode beside Translate and Read: its view takes the text area, over the rail and the inspector, and
   * keeps its setup, preview and exports while you work in the other modes. The text stays where it was under it. */
  private async publish() {
    if (!this.project || !this.edition || this.sourceEditor) return;
    // Publish's code loads the first time it opens, before anything on screen changes.
    const {Publications} = await loaded(import('./publications'));
    await this.closeGlossaryTable(false);
    await this.closeFullscreen(false);
    const project = this.project,
      edition = this.edition;
    if (!project || !edition) return;
    if (this.publication && this.publication.projectId !== project.project.project_id) this.closePublish();
    const view = (this.publication ??= new Publications(
      project,
      edition,
      () => this.flush(true),
      this.appearance,
      (on, id) => this.openProblem(on, id)
    ));
    if (!view.root.isConnected) this.body.append(view.root);
    if (!this.publishing) {
      this.appearance.retainCaret();
      this.publishInspector = this.inspectorMotion.open;
      if (this.inspectorMotion.open) void this.inspectorMotion.set(false);
      this.bubble.hide();
      this.publishing = true;
      this.renderHeader();
      if (!this.restoring && !this.jumping) this.remember();
    }
    await this.syncPublish();
    if (
      this.publishing &&
      !this.appbar.contains(document.activeElement) &&
      !view.root.contains(document.activeElement)
    )
      view.root.focus({preventScroll: true});
  }
  /** Shows Publish while it is the mode and no place covers it. The text stays out of reach under Publish or a place over
   * it; the rail and the inspector only under Publish itself, so a place over Publish has the rail beside it as anywhere. */
  private async syncPublish() {
    const view = this.publication,
      shown = this.publishing && !this.fullscreen && !this.glossaryTable;
    for (const node of [this.rail.node, this.inspectorMotion.shell]) {
      node.inert = shown;
      if (shown) node.setAttribute('aria-hidden', 'true');
      else node.removeAttribute('aria-hidden');
    }
    if (this.publishing) {
      this.top.inert = this.scroll.inert = true;
      this.top.setAttribute('aria-hidden', 'true');
      this.scroll.setAttribute('aria-hidden', 'true');
    } else if (!this.fullscreen && !this.glossaryTable) {
      this.top.inert = this.scroll.inert = false;
      this.top.removeAttribute('aria-hidden');
      this.scroll.removeAttribute('aria-hidden');
    }
    if (!view) return;
    if (shown) await view.show();
    else view.hide();
  }
  /** Leaves Publish for the text's own mode. With restore, the text takes back its caret and the inspector that was open. */
  async leavePublish(restore = true) {
    if (!this.publishing) return;
    const focused = !!this.publication?.root.contains(document.activeElement);
    this.publishing = false;
    await this.syncPublish();
    this.renderHeader();
    const inspector = this.publishInspector;
    this.publishInspector = false;
    if (!restore) return;
    if (!this.appearance.restoreCaret() && focused)
      this.appbar
        .querySelector<HTMLElement>(
          `[data-command="${this.view === 'reader' ? 'view.reader' : 'view.editor'}"]`
        )
        ?.focus({preventScroll: true});
    if (inspector && this.active) {
      await this.inspectorMotion.set(true);
      await this.renderPanel();
      this.syncPairControls();
    }
  }
  /** The project closed: its Publish view goes with it. Exports it started keep running and show when it opens again. */
  private closePublish() {
    this.publication?.dispose();
    this.publication = null;
    if (this.publishing) {
      this.publishing = false;
      this.publishInspector = false;
      void this.syncPublish();
    }
  }
  async flush(includeAppearance = false) {
    while (this.changing) await this.changing;
    await flushThreadInput();
    await this.glossaryTable?.flush();
    await flushPhonetics();
    await flushWorkspace();
    await flushPolicies();
    await this.sourceEditor?.flush();
    await this.viewport?.flush();
    await Promise.all(
      [...this.sessions.values()]
        .map(s => s.flush())
        .concat(includeAppearance ? [this.appearance.save()] : [])
    );
    if ([...this.sessions.values()].some(s => s.conflicted))
      throw new Error('Passage changed elsewhere. Draft stored in this browser.');
  }
  async reloadLibrary() {
    this.projects = await api<Project[]>('/projects');
  }
  /** The Library: its view over the open project, or the home page when none is open. */
  private async openLibrary() {
    if (this.project) {
      await this.openFullscreen('library');
      return;
    }
    if (this.fullscreen?.name === 'golden' && !this.fullscreen.parent) await this.leaveGolden();
    else if (this.fullscreen) await this.closeFullscreen();
    if (this.libraryBrowser) this.libraryBrowser.focus();
    else this.scroll.querySelector<HTMLElement>('.library-home')?.focus({preventScroll: true});
  }
  /** The bar marks the mode in use, unless a place covers the text: then the place's header says where you are, and a
   * mode closes it (weak spots E4). */
  private syncModes() {
    for (const control of this.appbar.querySelectorAll<HTMLElement>('.bar-mode')) {
      const mode = control.dataset.mode,
        current =
          !this.fullscreen && (mode === 'publish' ? this.publishing : !this.publishing && this.view === mode);
      if (current) control.setAttribute('aria-current', 'page');
      else control.removeAttribute('aria-current');
    }
  }
  syncToolbar() {
    const eid = this.edition?.translation_edition_id;
    const selection = this.editingSelection,
      session = selection ? this.sessions.get(selection.id) : null;
    const exact =
      !!selection &&
      selection.eid === eid &&
      !!session &&
      session.node.isConnected &&
      !session.conflicted &&
      readText(session.node) === selection.text;
    if ((!exact && this.bubble.formatting) || this.fullscreen || this.publishing) this.bubble.hide();
    // The menu marks the place that is open: the Library home counts as the Library, and Settings at a project section as Project settings.
    const top = this.fullscreen,
      here: string | null =
        top?.name === 'settings'
          ? projectParts[top.section as SettingsSection]
            ? 'settings:project'
            : 'settings:other'
          : (top?.name ?? (this.project ? null : 'library'));
    for (const control of this.menu?.body.querySelectorAll<HTMLElement>('[data-panel]') ?? [])
      control.setAttribute('aria-current', String(here === control.dataset.panel));
    this.syncModes();
  }
  /** The Library, drawn: what the start waits for before it loads the rest of the code (#438). */
  libraryDrawn: Promise<void> = Promise.resolve();
  private empty(deferLibrary = false) {
    this.closePublish();
    if (this.focusMode) void this.setFocus(false);
    this.layout.view = 'other';
    this.layout.update();
    this.renderHeader();
    this.scroll.replaceChildren();
    // A Golden Edition covers the entire workspace. Load the Library only if the reader returns to it.
    if (deferLibrary) return;
    // The home page is the Library, with the same header as every place.
    const section = el('section', 'library-home'),
      {header, actions} = placeHeader('Library', ''),
      body = el('div', 'place-body');
    section.tabIndex = -1;
    section.setAttribute('aria-label', 'Library');
    section.append(header, body);
    this.scroll.append(section);
    this.libraryDrawn = places
      .library()
      .then(code => code.libraryPlace.call(this, body, actions))
      .catch(report);
  }
  /** Leave the text workspace and its project controls before opening another kind of project. */
  showLibraryHome(deferLibrary = false) {
    this.disposeBoundaries();
    this.viewport?.dispose();
    this.viewport = null;
    this.sessions.clear();
    this.phonetics.clear();
    this.project = null;
    this.edition = null;
    this.active = null;
    this.activeState = null;
    this.inspected = null;
    this.editingSelection = null;
    this.selected = null;
    this.railText = null;
    this.status = null;
    this.statusSignature = '';
    this.findOpen = false;
    this.top.replaceChildren();
    delete this.scroll.dataset.mounted;
    this.clearInspector();
    this.empty(deferLibrary);
  }
  private get recentKey() {
    return `kanava-recent:${this.appearance.libraryId}`;
  }
  /** Texts opened most recently first, for the Library's Continue card. */
  recent(): string[] {
    try {
      const value = JSON.parse(recoveryStorage.getItem(this.recentKey) ?? '[]');
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : [];
    } catch {
      return [];
    }
  }
  private rememberText(id: string) {
    try {
      recoveryStorage.setItem(
        this.recentKey,
        JSON.stringify([id, ...this.recent().filter(item => item !== id)].slice(0, 8))
      );
    } catch {
      /* The Library falls back to the text edited last. */
    }
  }
  private goldenHost() {
    return {
      libraryId: this.appearance.libraryId,
      openProject: async (id: string) => {
        await this.closeFullscreen(false);
        await this.reloadLibrary();
        await this.openProject(id);
      }
    };
  }
  /** New project, from the Library or a command anywhere. */
  private async newProject(way: NewWay = 'text') {
    await (await places.library()).newProject.call(this, way);
  }
  hasGoldenEvidence() {
    return !!this.edition && !!this.project?.golden_versions?.includes(this.edition.text_version_id);
  }
  async openSourceEvidence(segmentId: number, tibetan?: string) {
    const edition = this.edition;
    if (!edition || !this.hasGoldenEvidence()) return;
    if (tibetan === undefined) {
      const row = await api<SegmentState>(
        '/editions/' + edition.translation_edition_id + '/segments/' + segmentId
      );
      tibetan = row.segment.source_text;
    }
    await (await places.golden()).showSourceEvidence(
      this.goldenHost(),
      edition.project_id,
      edition.translation_edition_id,
      segmentId,
      tibetan
    );
  }
  static readProject(id: string, view?: ProjectLink['view']) {
    const detail = retryRead<ProjectDetail>(`/projects/${id}`);
    const workspace = readWorkspace(id);
    const appearance = view === 'editor' || view === 'reader' ? Appearance.readContext(id, view) : undefined;
    // A missing bookmark or Golden Edition can leave optional reads unused.
    void detail.catch(() => {});
    void workspace.catch(() => {});
    void appearance?.catch(() => {});
    return {detail, workspace, appearance};
  }
  async openProject(
    id: string,
    link?: ProjectLink,
    recoverSurface = false,
    opening?: ReturnType<typeof Workbench.readProject>
  ) {
    while (this.changing) await this.changing;
    const sequence = ++this.loadSequence;
    await this.flush();
    if (sequence !== this.loadSequence) return;
    const reads = opening ?? Workbench.readProject(id, link?.view);
    const project = await reads.detail;
    if (sequence !== this.loadSequence) return;
    if (link && (project.project.project_id !== id || project.project.archived))
      throw new ApiError('NOT_FOUND', 'This linked project is unavailable in the current library.', 404);
    const linkedEdition = link?.edition
      ? project.editions.find(
          e => e.translation_edition_id === link.edition && e.project_id === id && !e.archived
        )
      : null;
    if (link?.edition && !linkedEdition)
      throw new ApiError(
        'EDITION_UNAVAILABLE',
        'This linked project or edition is unavailable in the current library.',
        404
      );
    await this.closeGlossaryTable(false);
    if (sequence !== this.loadSequence) return;
    if (this.project?.project.project_id !== id) {
      await this.closeFullscreen(false);
      this.closePublish();
      await this.closePanel(false);
      this.clearInspector();
      this.findOpen = false;
    }
    if (sequence !== this.loadSequence) return;
    this.sourceEditor?.dispose();
    this.sourceEditor = null;
    if (project.project.golden_preparation_id && !link?.edition) {
      await this.openFullscreen('golden', {
        project: id,
        golden: {preparationId: project.project.golden_preparation_id, title: project.project.title}
      });
      return;
    }
    let saved: {
      view?: 'editor' | 'reader';
      editionId?: string;
      projectSourceId?: string;
      projectSourceVersion?: string;
      sourceDraftId?: string | null;
      searchQuery?: string;
      searchScope?: string;
      passageFilter?: string;
    } = {};
    try {
      const parsed = JSON.parse(
        recoveryStorage.getItem(`kanava-workspace:${this.appearance.libraryId}:${id}`) ?? '{}'
      );
      if (parsed && typeof parsed === 'object') saved = parsed;
    } catch {
      /* Invalid navigation preferences do not block a project. */
    }
    const remoteWorkspace = await reads.workspace;
    if (sequence !== this.loadSequence) return;
    const portable = await loadWorkspace(id, this.appearance.libraryId, remoteWorkspace);
    if (sequence !== this.loadSequence) return;
    if (portable.version > 0 || portable.preferences.editionId)
      saved = {
        ...portable.preferences,
        editionId: portable.preferences.editionId ?? undefined,
        projectSourceId: portable.preferences.projectSourceId ?? undefined,
        projectSourceVersion: portable.preferences.projectSourceVersion ?? undefined
      };
    this.searchQuery = typeof saved.searchQuery === 'string' ? saved.searchQuery : '';
    this.searchScope = scopes.some(([value]) => value === saved.searchScope) ? saved.searchScope! : 'all';
    this.passageFilter = passageFilters.some(([value]) => value === saved.passageFilter)
      ? saved.passageFilter!
      : 'all';
    // A Publish link opens the text in its own mode under Publish.
    this.view =
      link?.view === 'editor' || link?.view === 'reader'
        ? link.view
        : saved.view === 'reader'
          ? 'reader'
          : 'editor';
    const edition =
      linkedEdition ??
      (saved.projectSourceId === project.project.selected_source_edition_id &&
      saved.projectSourceVersion ===
        project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)
          ?.active_text_version_id
        ? project.editions.find(e => !e.archived && e.translation_edition_id === saved.editionId)
        : null) ??
      // The edition last open here goes on in another when its passages were split or merged elsewhere.
      (saved.editionId && !project.editions.some(e => e.translation_edition_id === saved.editionId)
        ? (await this.editionNow(project, saved.editionId))?.edition
        : null) ??
      project.editions.find(
        e =>
          !e.archived &&
          e.source_edition_id === project.project.selected_source_edition_id &&
          e.text_version_id ===
            project.source_editions.find(
              s => s.source_edition_id === project.project.selected_source_edition_id
            )?.active_text_version_id
      ) ??
      project.editions.find(e => !e.archived) ??
      null;
    // The incoming project's text is independent of the outgoing project's journals and the incoming typography.
    const text =
      edition && this.project?.project.project_id !== id
        ? readIndexForOpening(
            edition,
            this.appearance.libraryId,
            this.view,
            this.searchQuery,
            this.searchScope,
            this.passageFilter
          )
        : undefined;
    await this.appearance.setContext(id, this.view, reads.appearance);
    if (sequence !== this.loadSequence) return;
    this.project = project;
    this.edition = edition;
    this.active = null;
    this.activeState = null;
    this.editingSelection = null;
    this.selected = null;
    this.status = null;
    this.statusSignature = '';
    recoveryStorage.setItem('kanava-project', id);
    this.rememberText(id);
    if (this.edition) this.publication?.follow(project, this.edition);
    else this.closePublish();
    this.renderHeader();
    // The bar's progress and processing status arrive at once rather than on the next poll.
    void this.pollProcessing().catch(() => {});
    if (!this.edition) {
      this.viewport?.dispose();
      this.viewport = null;
      this.sessions.clear();
      this.top.replaceChildren(
        button(
          'Project settings',
          () => {
            void this.openSettings('editions');
          },
          'primary'
        )
      );
      this.scroll.replaceChildren(
        el(
          'p',
          'muted',
          'Every edition of this project is archived. Restore one in Project settings › Editions.'
        )
      );
      return;
    }
    // Explicit edition/view links show the requested surface; the stored source draft remains recoverable.
    const explicitView = !!(link?.edition || link?.view) && !recoverSurface;
    await this.loadRows(this.searchQuery, text);
    // A source draft that was open when the project was last left opens again in Edit source, over the text.
    if (saved.sourceDraftId && !explicitView && !link?.place && this.project?.project.project_id === id) {
      const draft = await api<SourceDraftState>(`/source-drafts/${saved.sourceDraftId}`).catch(() => null);
      if (draft?.project_id === id && draft.state === 'editing') {
        await this.startSourceDraft(draft);
        return;
      }
    }
    if (link?.view === 'publish' && this.project?.project.project_id === id) {
      await this.publish();
      return;
    }
    const tableId = recoveryStorage.getItem(this.glossaryTableKey());
    if (tableId && !explicitView && this.project?.project.project_id === id)
      await this.openGlossaryTable(tableId);
  }
  /** One bar (stage 5): which text, edition and progress on the left; Translate · Read · Publish in the
   * centre; processing, the save state, the palette and the menu on the right. */
  renderHeader() {
    // The bar is built again; a control that had focus keeps it, found by its command.
    const focused = this.appbar.contains(document.activeElement)
      ? ((document.activeElement as HTMLElement).dataset.command ?? null)
      : null;
    // An open Application menu stays open across a rebuild: it keeps its panel and trigger, and only what it enables follows.
    const keptMenu = this.menu?.open ? this.menu : null;
    if (!keptMenu) this.menu?.dispose();
    this.chipPanel?.dispose();
    this.chipPanel = null;
    this.chip = null;
    this.chipRetry = null;
    this.barProgress = null;
    this.barSubtitle = null;
    this.appbar.replaceChildren();
    // The find bar keeps its place under the bar.
    for (const node of [...this.top.children]) if (node !== this.findBar?.node) node.remove();
    const project = this.project,
      edition = this.edition,
      bind = <T extends HTMLElement>(control: T, id: string) => this.commands.bind(control, id) as T;
    this.root.setAttribute('data-project', project?.project.project_id ?? '');
    this.root.setAttribute('data-view', this.view);
    document.title = project ? `${project.project.title} — Kanava` : 'Library — Kanava';
    this.main.setAttribute('aria-label', project?.project.title ?? 'Library');
    this.appbar.setAttribute('aria-label', 'Application bar');
    const place = el('div', 'bar-place');
    // The title opens the Library, where every project is; with no project open it names the app.
    const title = bind(
      button('', () => this.openLibrary(), 'quiet bar-title'),
      'library'
    );
    const name = el('span', 'bar-title-text', project?.project.title ?? 'Kanava');
    if (/[ༀ-࿿]/u.test(name.textContent ?? '')) name.lang = 'bo';
    title.dataset.tooltip = 'Library';
    title.setAttribute('aria-description', 'Opens the Library');
    title.append(name);
    place.append(title);
    if (project) {
      this.barSubtitle = el('span', 'bar-subtitle');
      title.append(this.barSubtitle);
      // Publish chooses what it publishes in its setup, editions and layout together: the bar shows no second edition
      // picker there (weak spots E6).
      if (edition && !this.publishing) {
        const editionMenu = select(
          project.editions
            .filter(e => !e.archived)
            .map(e => ({label: editionLabel(e), value: e.translation_edition_id})),
          edition.translation_edition_id
        );
        editionMenu.className = 'edition-menu';
        editionMenu.setAttribute('aria-label', 'Translation edition');
        editionMenu.dataset.tooltip = `${edition.name} · ${edition.target_language}`;
        editionMenu.onchange = () => {
          const selected = editionMenu.value,
            outgoing = [...this.scroll.querySelectorAll<HTMLElement>('[contenteditable="true"]')];
          editionMenu.disabled = true;
          this.scroll.inert = true;
          outgoing.forEach(node => {
            node.contentEditable = 'false';
            node.removeAttribute('role');
          });
          void this.switchEdition(selected)
            .finally(() => {
              this.scroll.inert = !!this.fullscreen || this.publishing || !!this.glossaryTable;
              editionMenu.disabled = false;
              outgoing
                .filter(node => node.isConnected)
                .forEach(node => {
                  node.contentEditable = 'true';
                  node.role = 'textbox';
                });
            })
            .catch(report);
        };
        const meter = el('progress', 'bar-meter'),
          text = el('span', 'bar-progress-text'),
          draft = el('span', 'bar-draft', 'Draft'),
          progress = el('div', 'bar-progress');
        meter.setAttribute('aria-label', 'Passages Ready');
        draft.hidden = true;
        progress.append(meter, text, draft);
        this.barProgress = {meter, text, draft};
        place.append(editionMenu, progress);
        // Read's options belong to Read: one control in the bar, like the edition menu (coherence review W8).
        if (this.view === 'reader' && !this.publishing) {
          const reading = button(
            layouts[this.viewport?.readingLayout ?? 'target_source'] ?? 'Reading',
            () => this.readingMenu(reading),
            'quiet bar-reading'
          );
          reading.setAttribute('aria-label', 'Reading layout');
          this.readingButton = reading;
          place.append(reading);
        } else this.readingButton = null;
      }
    }
    // The modes work from anywhere: over a place, a mode closes it and shows the text in that mode.
    const modes = el('nav', 'bar-modes');
    modes.setAttribute('aria-label', 'Mode');
    if (project && edition) {
      for (const [label, id, mode] of [
        ['Translate', 'view.editor', 'editor'],
        ['Read', 'view.reader', 'reader'],
        ['Publish', 'publish', 'publish']
      ] as const) {
        const control = bind(el('button', 'bar-mode', label), id);
        control.type = 'button';
        control.dataset.mode = mode;
        control.addEventListener(
          'click',
          () => void this.commands.run(id, control.matches(':focus-visible')).catch(report)
        );
        modes.append(control);
      }
    }
    const status = el('div', 'bar-status');
    if (project) {
      // Processing, at a glance; its popover shows the current run and what needs you.
      const chip = bind(el('button', 'quiet bar-chip'), 'processing.history');
      chip.type = 'button';
      chip.append(
        el('span', 'chip-dot'),
        el('span', 'visually-hidden', 'Processing: '),
        el('span', 'chip-text', 'Idle')
      );
      this.chip = chip;
      this.chipPanel = new FloatingPanel(chip, 'Processing');
      this.chipPanel.body.classList.add('processing-popover');
      chip.addEventListener('click', () => {
        this.renderChipPanel();
        void this.chipPanel?.toggle();
      });
      const retry = button(
        'Retry',
        async () => {
          await resumeProcessing(project.project.project_id);
          await this.pollProcessing();
        },
        'quiet bar-retry'
      );
      retry.hidden = true;
      retry.dataset.tooltip = 'Start the stopped work again';
      this.chipRetry = retry;
      status.append(chip, retry);
    }
    this.saveControl = bind(el('button', 'quiet bar-save'), 'save');
    this.saveControl.type = 'button';
    this.saveControl.addEventListener('click', () => void this.saveAction().catch(report));
    status.append(this.saveControl);
    this.renderSave(saveState.shown);
    const command = bind(el('button', 'bar-command'), 'palette');
    command.type = 'button';
    command.setAttribute('aria-haspopup', 'dialog');
    const glass = iconButton('search', '', () => {}).querySelector('svg')!;
    command.append(
      glass,
      el('span', 'bar-command-text', 'Search'),
      el('kbd', 'bar-command-keys', this.commands.shortcut('palette'))
    );
    command.setAttribute('aria-label', 'Search');
    command.addEventListener('click', () => this.palette());
    delete command.dataset.shortcut;
    let menu: HTMLButtonElement;
    if (keptMenu) {
      menu = keptMenu.trigger;
      this.syncChecks();
      queueMicrotask(() => {
        if (this.menu === keptMenu && keptMenu.open) void keptMenu.set(true);
      });
    } else {
      menu = bind(
        iconButton('menu', 'Application menu', () => this.toggleMenu()),
        'menu'
      );
      this.menu = new FloatingPanel(menu, 'Application menu', true);
      this.menu.body.classList.add('app-menu');
      this.buildMenu();
    }
    status.append(command, menu);
    this.appbar.append(place, modes, status);
    if (focused)
      this.appbar.querySelector<HTMLElement>(`[data-command="${focused}"]`)?.focus({preventScroll: true});
    this.renderStatus();
    this.renderFind();
    this.syncToolbar();
  }
  /** The menu is the index of everything: the Library and new projects, the open project's places and settings, every
   * setting, and how Kanava looks. Its shape stays the same; what needs an open project waits, disabled, until one is. */
  private buildMenu() {
    const panel = this.menu;
    if (!panel) return;
    type Item = {
      label: string;
      id: string;
      enabled?: () => boolean;
      checked?: () => boolean;
      radio?: boolean;
      run?: () => unknown;
      panel?: string;
    };
    const open = () => !!this.project && !!this.edition,
      text = () => open() && !this.fullscreen && !this.glossaryTable && !this.publishing,
      passage = () => text() && !!this.active && this.canChangePassages();
    const theme = (value: 'dark' | 'daylight' | 'system'): Item => ({
      label: themeLabels[value],
      id: `theme.${value}`,
      radio: true,
      checked: () => this.theme() === value,
      run: () => this.appearance.choose('theme', value)
    });
    const sections: {label?: string; items: Item[]}[] = [
      {
        items: [
          {label: 'Library', id: 'library', panel: 'library'},
          {label: 'New project…', id: 'new'}
        ]
      },
      {
        label: 'Project',
        items: [
          {label: 'Glossary', id: 'glossary', enabled: open, panel: 'glossary'},
          {label: 'Guidelines', id: 'guidelines', enabled: open, panel: 'guidelines'},
          {label: 'References', id: 'references', enabled: open, panel: 'references'},
          {label: 'Notes', id: 'notes', enabled: open, panel: 'notes'},
          {label: 'Processing', id: 'processing.history', enabled: open, panel: 'processing'},
          {label: 'Project search', id: 'find.project', enabled: open, panel: 'search'},
          {label: 'Split passage…', id: 'passage.split', enabled: passage},
          {label: 'Merge with next passage', id: 'passage.merge-next', enabled: passage},
          {
            label: 'Edit source',
            id: 'source.edit',
            enabled: () => open() && !this.project!.project.archived,
            panel: 'source'
          },
          {
            label: 'Project settings',
            id: 'manage',
            enabled: () => !!this.settingsProject(),
            panel: 'settings:project'
          }
        ]
      },
      {
        items: [
          {label: 'Settings', id: 'settings', panel: 'settings:other'},
          {label: 'Keyboard shortcuts', id: 'shortcuts'}
        ]
      },
      {
        items: [
          {
            label: 'Focus mode',
            id: 'focus',
            checked: () => this.focusMode,
            enabled: () => this.focusMode || text()
          }
        ]
      },
      {label: 'Theme', items: [theme('dark'), theme('daylight'), theme('system')]},
      ...(hostedAccount
        ? [
            {
              items: [
                {
                  label: 'Sign out',
                  id: 'account.signout',
                  run: async () => {
                    await this.flush(true);
                    await signOut();
                  }
                }
              ]
            }
          ]
        : [])
    ];
    this.menuChecks.clear();
    this.menuEnabled.clear();
    panel.body.replaceChildren();
    sections.forEach((section, index) => {
      if (index) {
        const rule = el('div', 'menu-rule');
        rule.setAttribute('role', 'separator');
        panel.body.append(rule);
      }
      let host: HTMLElement = panel.body;
      if (section.label) {
        host = el('div', 'menu-group');
        host.setAttribute('role', 'group');
        host.setAttribute('aria-label', section.label);
        const heading = el('span', 'menu-heading', section.label);
        heading.setAttribute('aria-hidden', 'true');
        host.append(heading);
        panel.body.append(host);
      }
      for (const item of section.items) {
        const control = this.commands.bind(
          button(
            item.label,
            async () => {
              if (control.getAttribute('aria-disabled') === 'true') return;
              await this.menu?.set(false, true);
              await (item.run ? item.run() : this.commands.run(item.id));
            },
            'quiet'
          ),
          item.id
        );
        control.setAttribute(
          'role',
          item.radio ? 'menuitemradio' : item.checked ? 'menuitemcheckbox' : 'menuitem'
        );
        control.setAttribute('aria-label', item.label);
        if (item.checked) this.menuChecks.set(control, item.checked);
        if (item.enabled) this.menuEnabled.set(control, item.enabled);
        if (item.panel) control.dataset.panel = item.panel;
        const keys = this.commands.shortcut(item.id);
        if (keys) control.append(el('kbd', 'menu-keys', keys));
        host.append(control);
      }
    });
    this.syncChecks();
  }
  private toggleMenu() {
    if (!this.menu?.open) this.buildMenu();
    return this.menu?.toggle();
  }
  /** A rename changes only names: the bar keeps its controls, and a menu or popover that is open stays open. */
  renameBar() {
    const project = this.project;
    if (!project) return;
    const name = this.appbar.querySelector<HTMLElement>('.bar-title-text');
    if (name) {
      name.textContent = project.project.title;
      if (/[ༀ-࿿]/u.test(project.project.title)) name.lang = 'bo';
      else name.removeAttribute('lang');
    }
    document.title = `${project.project.title} — Kanava`;
    this.main.setAttribute('aria-label', project.project.title);
    const menu = this.appbar.querySelector<HTMLSelectElement>('.edition-menu');
    for (const option of menu?.options ?? []) {
      const edition = project.editions.find(e => e.translation_edition_id === option.value);
      if (edition) option.textContent = editionLabel(edition);
    }
    if (menu && this.edition) menu.dataset.tooltip = `${this.edition.name} · ${this.edition.target_language}`;
  }
  /** The bar's progress, English title and processing chip, from the status poll. */
  private renderStatus() {
    const status = this.status,
      edition = this.edition,
      progress =
        status?.editions.find(item => item.translation_edition_id === edition?.translation_edition_id) ??
        null;
    if (this.barSubtitle) {
      const title = progress?.title ?? status?.english_title ?? '';
      this.barSubtitle.textContent = title;
      this.barSubtitle.hidden = !title;
    }
    if (this.barProgress) {
      const {meter, text, draft} = this.barProgress,
        total = progress?.total ?? 0,
        ready = progress?.ready ?? 0;
      meter.max = Math.max(1, total);
      meter.value = ready;
      text.textContent = total ? `${ready} / ${total} Ready` : '';
      meter.hidden = !total;
      meter.setAttribute('aria-valuetext', `${ready} of ${total} passages Ready`);
      // In Read mode a text that is not all Ready says so (spec §19): the Reader shows the working text.
      draft.hidden = !(this.view === 'reader' && !this.publishing && total && ready < total);
    }
    if (this.chip) {
      const {text, tone} = describe(status?.processing ?? null);
      this.chip.dataset.tone = tone;
      this.chip.querySelector('.chip-text')!.textContent = text;
      this.chip.setAttribute('aria-label', text.startsWith('Processing') ? text : `Processing: ${text}`);
      if (this.chipRetry) this.chipRetry.hidden = tone !== 'attention';
      if (this.chipPanel?.open) this.renderChipPanel();
    }
  }
  renderChipPanel() {
    const panel = this.chipPanel,
      project = this.project;
    if (!panel || !project) return;
    // The popover shows the pipeline; Project settings changes it.
    processingPanel(panel.body, this.status?.processing ?? null, {
      projectId: project.project.project_id,
      pipeline: project.pipeline,
      history: async () => {
        await panel.set(false);
        await this.commands.run('processing.history');
      },
      settings: async () => {
        await panel.set(false);
        await this.openSettings('processing');
      },
      check: async () => {
        notify(connectionMessage(await api<ConnectionCheck>('/execution/preflight')));
      },
      changed: () => this.pollProcessing()
    });
  }
  private setPipeline(project: ProjectDetail, stage: PipelineStage) {
    const change = this.pipelineFlight
      .catch(() => {})
      .then(async () => {
        if (this.project !== project) return project.pipeline[stage];
        this.pipelineSaving = true;
        this.pipelineWrite++;
        try {
          const saved = await api<Pick<ProjectDetail, 'project' | 'pipeline'>>(
            `/projects/${project.project.project_id}/pipeline`,
            'PATCH',
            {operation_id: operation(), stage, enabled: !project.pipeline[stage]}
          );
          project.pipeline = saved.pipeline;
          project.project = saved.project;
          if (this.project === project) this.renderChipPanel();
          return saved.pipeline[stage];
        } finally {
          this.pipelineSaving = false;
          void this.pollProcessing().catch(() => {});
        }
      });
    this.pipelineFlight = change;
    return change;
  }
  /** The one save state (H2). Selecting it saves now, or shows the passage to decide about. */
  private renderSave(kind: SaveKind) {
    const control = this.saveControl;
    if (!control) return;
    const label = saveLabels[kind];
    control.dataset.state = kind;
    control.textContent = label.text;
    control.dataset.tooltip = label.detail;
    // With no project open there is nothing to say until something is saving or has failed.
    control.hidden = !this.project && kind === 'saved';
    control.setAttribute('aria-label', `${label.text}. ${label.detail}`);
  }
  private async saveAction() {
    const conflicted = [...this.sessions.entries()].find(
      ([, session]) => session.conflicted || session.failed
    );
    if (conflicted) {
      const [id] = conflicted;
      await this.goToPassage(id, false);
      this.scroll
        .querySelector<HTMLElement>(`.pair-row[data-segment="${id}"] .recovery`)
        ?.focus({preventScroll: true});
      return;
    }
    // The bar already says Saving… then Saved; a toast would only repeat it.
    await this.flush(true);
  }
  rememberView(view = this.view) {
    if (!this.project || !this.edition) return;
    const value = {
      view,
      searchQuery: this.searchQuery,
      searchScope: this.searchScope,
      passageFilter: this.passageFilter,
      editionId: this.edition.translation_edition_id,
      projectSourceId: this.project.project.selected_source_edition_id,
      projectSourceVersion:
        this.project.source_editions.find(
          s => s.source_edition_id === this.project!.project.selected_source_edition_id
        )?.active_text_version_id ?? null,
      sourceDraftId: this.sourceEditor?.id ?? null
    };
    updateWorkspace(this.project.project.project_id, value);
    try {
      recoveryStorage.setItem(
        `kanava-workspace:${this.appearance.libraryId}:${this.project.project.project_id}`,
        JSON.stringify(value)
      );
    } catch {
      notify('View settings could not be saved in this browser.', true);
    }
  }
  /** Changes run one after another, so a second press waits for the first; the mode buttons stay usable and keep focus.
   * From Publish, the text comes back in the mode asked for, where it was. */
  switchView(view: 'editor' | 'reader' | 'publish', position?: ReadingPosition): Promise<void> {
    if (view === 'publish') return this.publish();
    if (this.changing) return this.changing.then(() => this.switchView(view, position));
    const project = this.project?.project.project_id,
      edition = this.edition?.translation_edition_id;
    const change = this.viewFlight
      .catch(() => {})
      .then(async () => {
        if (this.project?.project.project_id !== project || this.edition?.translation_edition_id !== edition)
          return;
        const publishing = this.publishing,
          inspector = publishing && this.publishInspector;
        await this.leavePublish(view === this.view && !position);
        // Keep native mode-transition/recovery timing; changing mode updates this
        // bookmark rather than introducing an extra navigation jump.
        if (!publishing || view !== this.view || position) await this.changeView(view, position);
        if (
          inspector &&
          !this.inspectorMotion.open &&
          this.active &&
          this.project?.project.project_id === project &&
          this.edition?.translation_edition_id === edition
        ) {
          await this.inspectorMotion.set(true);
          await this.renderPanel();
          this.syncPairControls();
        }
        if (!this.restoring && !this.jumping) this.remember();
      });
    this.viewFlight = change;
    return change;
  }
  private async changeView(view: 'editor' | 'reader', position?: ReadingPosition) {
    if (!this.project || !this.edition) return;
    this.rememberView(view);
    const project = this.project.project.project_id,
      edition = this.edition.translation_edition_id;
    const current = () =>
      this.project?.project.project_id === project && this.edition?.translation_edition_id === edition;
    const anchor = position ?? (this.view === 'reader' ? this.viewport?.location() : null);
    const selected =
      this.selected && this.selectionSegment === anchor?.segment_id && this.selectedSide === 'target'
        ? this.selected
        : null;
    const first = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(
      node => node.getBoundingClientRect().bottom > this.scroll.getBoundingClientRect().top
    );
    const activeRow = this.active
      ? this.scroll.querySelector<HTMLElement>(`[data-segment="${this.active}"]`)
      : null;
    const bounds = this.scroll.getBoundingClientRect();
    const activeVisible =
      activeRow &&
      activeRow.getBoundingClientRect().bottom > bounds.top &&
      activeRow.getBoundingClientRect().top < bounds.bottom;
    const id = anchor?.segment_id ?? (activeVisible ? this.active! : Number(first?.dataset.segment ?? 1));
    const controls = this.scroll.querySelector<HTMLElement>('.reading-toolbar');
    if (controls) controls.hidden = true;
    try {
      const appearance = this.appearance.prepareContext(project, view);
      await this.flush();
      if (!current()) return;
      this.view = view;
      await this.appearance.setContext(project, view, appearance?.());
      if (!current()) return;
      this.rememberView();
      this.renderHeader();
      await this.loadRows();
      if (!current()) return;
      const viewport = this.viewport;
      // A passage outside what Find shows (or a Find that matches nothing) is not gone to: Find's own empty state or
      // results speak, never a second notice from the change of mode (#430).
      if (!viewport?.contains(id)) return;
      if (view === 'reader') {
        if (!viewport.location() || id > 1) await viewport.jump(id);
      } else {
        await viewport?.jump(id, anchor ?? undefined);
        if (!current() || this.viewport !== viewport) return;
        await this.activate(id);
        if (!current() || this.viewport !== viewport) return;
        // Native centering loses large virtual-document offsets. Place the
        // target's logical text point through the measured viewport instead.
        const location = viewport?.location();
        if (location)
          await viewport!.jump(id, {
            ...location,
            side: 'target',
            offset: anchor?.side === 'target' ? anchor.offset : 0,
            inset: this.scroll.clientHeight / 2
          });
        if (!current() || this.viewport !== viewport) return;
        const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .target-text`);
        if (position && node) {
          node.focus({preventScroll: true});
          if (selected) restoreSelection(node, selected);
        }
      }
    } finally {
      if (controls) controls.hidden = false;
    }
  }
  /** Opens Settings at one of the open project's sections, then does what the command asked there. */
  private async projectSettingsAt(section: SettingsSection, then?: (settings: ProjectSettings) => unknown) {
    if (!(await this.openSettings(section))) return;
    const settings = this.projectSettings;
    if (settings && then) await then(settings);
  }
  undoFlight: Promise<void> | null = null;
  /** Splitting and merging (workbench_passages.ts): the change under way, which everything that saves waits for, what the
   * selection offers, the line shown in the Tibetan, and choosing a place for it. */
  changing: Promise<void> | null = null;
  following = false;
  settledEdition = '';
  bubbleStep: PassageStep | null = null;
  splitMarker: SplitMarker | null = null;
  splitting: SplitPicker | null = null;
  changeNotice: HTMLElement | null = null;
  changeAttempt: {key: string; id: string} | null = null;
  changeFocus: ReturnType<WorkbenchPassages['keepFocus']> = {node: null, id: null, range: null, level: false};
  /** Where each tool lives now: a tab of the passage inspector, a dialog, or a full-screen view. */
  async openPanel(name: string) {
    if (name === 'glossary' || name === 'guidelines') return this.openFullscreen(name);
    if (name === 'appearance' || name === 'backups' || name === 'dictionaries')
      return this.openSettings(name);
    if (name === 'processing') return this.openFullscreen('processing');
    if (name === 'notes') {
      await this.projectNotes();
      return;
    }
    return this.openInspector(
      name === 'history' ? 'history' : name === 'annotations' || name === 'review' ? 'review' : 'words',
      name === 'phonetics' || name === 'research' ? name : ''
    );
  }

  answersKey = '';
  renderedTerms = '';

  /** Settings, at a section; a project section shows the open project, or the project asked for. Opened from the Library
   * for one project, or from a Golden Edition, Settings is that place's child and Close returns there. */
  openSettings(section?: SettingsSection, project?: string) {
    const root = this.fullscreen?.parent ?? this.fullscreen;
    const target =
      project ?? (section && projectParts[section] ? (this.settingsProject() ?? undefined) : undefined);
    return this.openFullscreen('settings', {
      section,
      project: target,
      child: root?.name === 'golden' || root?.name === 'source' || (!!project && root?.name === 'library')
    });
  }
  /** The project Project settings opens: the open project, or the project a Golden Edition place shows. */
  private settingsProject(): string | null {
    const root = this.fullscreen?.parent ?? this.fullscreen;
    if (root?.name === 'golden') return root.project ?? null;
    return this.project?.project.project_id ?? null;
  }
  /** The project's notes; choosing a thread opens its passage's Review tab. */
  projectNotes() {
    return this.openFullscreen('notes');
  }
  /** Edit source: the project's source draft, resumed, or started from the source edition the text reads. */
  async editSource() {
    if (!this.project || !this.edition || this.project.project.archived) return;
    // It opens where you are, when the draft is of the text on screen.
    await this.openFullscreen('source', {passage: this.active ?? this.viewport?.location()?.segment_id});
  }
  async startSourceDraft(draft: SourceDraftState, passage?: number) {
    if (!this.project || draft.project_id !== this.project.project.project_id) return;
    await this.openFullscreen('source', {draft, passage});
  }
  /** A mode from anywhere: places over the text close first, then the text shows in that mode. */
  async goToMode(view: Mode) {
    if (!this.project || !this.edition) return;
    const current = view === 'publish' ? this.publishing : this.view === view && !this.publishing;
    if (this.glossaryTable) await this.closeGlossaryTable(current);
    if (this.fullscreen) await this.closeFullscreen(current);
    if (current) {
      if (!this.restoring && !this.jumping) this.remember();
      return;
    }
    if (view === 'publish') await this.publish();
    else await this.switchView(view);
  }

  private scrollAnchor() {
    const bounds = this.scroll.getBoundingClientRect(),
      row = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(
        node => node.getBoundingClientRect().bottom > bounds.top
      );
    return row
      ? {
          id: Number(row.dataset.segment),
          top: row.getBoundingClientRect().top - bounds.top,
          scroll: this.scroll.scrollTop
        }
      : null;
  }
  /** Places take the text area, each with one header: what it is, whose it is, and Close. A place opened from inside
   * another is its child: the header names the parent, and Close, Esc and Back return there, as it was. A first place
   * closes back to the same passage, selection and place in the text. A place for the project needs that project open. */
  async openFullscreen(name: View, options: PlaceOptions = {}): Promise<boolean> {
    if (projectPlaces.has(name) && (!this.project || !this.edition)) return false;
    const project =
      name === 'settings'
        ? (options.project ?? this.settingsProject() ?? undefined)
        : name === 'golden'
          ? options.project
          : undefined;
    this.closeSplit();
    const top = this.fullscreen;
    // A child opens over the place it came from, one level deep; a first place replaces whatever places are open.
    const child = !!options.child && !!top && top.name !== name && name !== 'golden' && name !== 'library';
    const already = () =>
      this.fullscreen?.name === name &&
      this.fullscreen.project === project &&
      !options.draft &&
      (!options.golden ||
        (options.golden.preparationId && this.fullscreen.preparation === options.golden.preparationId));
    if (already()) {
      if (options.section) await this.placeSection(options.section);
      this.fullscreen!.root.focus({preventScroll: true});
      if (!this.restoring && !this.jumping) this.remember();
      return true;
    }
    // A view still fading out goes at once; the new view takes over what it was to restore.
    const leaving = this.leaving;
    if (leaving) {
      leaving.root.remove();
      this.leaving = null;
    }
    // The place's code loads the first time it opens (#438), before the place changes anything.
    await places[name]();
    if (name === 'settings' || name === 'golden' || name === 'source') await this.flush();
    else await flushPolicies();
    await this.closeGlossaryTable(false);
    if (already()) {
      this.fullscreen!.root.focus({preventScroll: true});
      return true;
    }
    const switchingToGolden = name === 'golden' && !!this.project;
    // A Golden Edition started from the open text, or that text's own, names it and closes back to it (W10). One started
    // in the Library, or another text's opened there, names no text it was not started from.
    const startedHere = options.project
      ? options.project === this.project?.project.project_id
      : this.fullscreen?.name !== 'library';
    const returnTo =
      switchingToGolden && startedHere && this.project && this.edition
        ? {
            title: this.project.project.title,
            link: {
              project: this.project.project.project_id,
              edition: this.edition.translation_edition_id,
              view: this.publishing ? ('publish' as const) : this.view,
              passage: this.active
            }
          }
        : undefined;
    const parent = child ? (this.fullscreen!.parent ?? this.fullscreen!) : undefined;
    // A child replaces another child; the place under both stays as it was.
    if (child && this.fullscreen!.parent) await this.disposePlace(this.fullscreen!);
    const previous = child ? null : (this.fullscreen ?? leaving);
    const anchor = switchingToGolden
      ? null
      : parent
        ? parent.anchor
        : previous
          ? previous.anchor
          : this.scrollAnchor();
    const focus = switchingToGolden
      ? null
      : parent
        ? (document.activeElement as HTMLElement | null)
        : previous
          ? previous.focus
          : (document.activeElement as HTMLElement | null);
    const inspector =
      !switchingToGolden &&
      (parent ? parent.inspector : previous ? previous.inspector : this.inspectorMotion.open);
    const chosen = parent ? getSelection() : null,
      selection = chosen?.rangeCount ? chosen.getRangeAt(0).cloneRange() : null;
    // Opening over the text, or opening a child, adds a history entry, so Back closes it; switching places replaces the entry.
    const push =
      (child || !previous) &&
      parent?.name !== 'golden' &&
      options.history !== false &&
      !this.restoring &&
      !this.jumping;
    const pushed = child ? push : previous ? previous.pushed : push;
    if (child) {
      parent!.root.hidden = true;
      parent!.root.inert = true;
    } else if (this.fullscreen) await this.closeFullscreen(false, true);
    else if (!leaving) this.appearance.retainCaret();
    if (switchingToGolden) {
      this.loadSequence++;
      await this.closePanel(false);
      await this.appearance.setContext(null, 'reader').catch(report);
      this.showLibraryHome(true);
    }
    const title = placeTitles[name];
    const context =
      name === 'library' || name === 'settings' || name === 'golden'
        ? ''
        : (this.project?.project.title ?? '');
    const close = () => this.closePlace();
    const {header, actions, titles, save} = placeHeader(
      title,
      context,
      close,
      parent
        ? {title: placeTitles[parent.name], back: close}
        : returnTo
          ? {title: returnTo.title, back: close}
          : undefined
    );
    const root = el('section', 'fullscreen-view'),
      body = el('div', 'pane-body fullscreen-body');
    root.dataset.view = name;
    root.setAttribute('role', 'region');
    root.setAttribute('aria-label', title);
    root.tabIndex = -1;
    // A workspace (Edit source, a Golden Edition) takes the whole width; the Library's table sets its own (libraryPlace).
    root.dataset.width = name === 'source' || name === 'golden' ? 'full' : 'form';
    if (name === 'glossary') {
      const info = iconButton('info', 'About Glossary', () => {
        body.querySelector('.glossary-pane')?.dispatchEvent(new Event('glossary:help'));
      });
      info.classList.add('glossary-info');
      info.setAttribute('aria-pressed', 'false');
      info.setAttribute('aria-expanded', 'false');
      actions.prepend(info);
    }
    root.append(header, body);
    const view: PlaceView = {
      name,
      root,
      body,
      actions,
      save,
      project,
      preparation: options.golden?.preparationId,
      inspector,
      focus,
      anchor,
      parent,
      pushed,
      depth: previous?.depth ?? 0,
      selection,
      returnTo
    };
    // What the place's content says about its own unsaved or unapplied work shows in the header (client.ts announceSave).
    root.addEventListener('kanava:place-save', event => {
      const {text, state} = (event as CustomEvent<PlaceSave>).detail;
      placeSave(view.save, text, state);
    });
    this.fullscreen = view;
    this.top.inert = this.scroll.inert = true;
    this.top.setAttribute('aria-hidden', 'true');
    this.scroll.setAttribute('aria-hidden', 'true');
    void this.syncPublish();
    if (this.inspectorMotion.open) void this.inspectorMotion.set(false);
    this.main.append(root);
    this.syncToolbar();
    if (!previous && !child)
      root.animate({opacity: [0, 1], transform: ['translateY(4px)', 'translateY(0)']}, motion());
    if (name === 'golden') {
      const subtitle = el('p', 'pane-context');
      titles.append(subtitle);
      view.dispose = (await places.golden()).prepareGoldenEdition(
        body,
        actions,
        subtitle,
        {
          ...this.goldenHost(),
          showProject: id => {
            if (this.fullscreen === view && id && view.project !== id) {
              view.project = id;
              this.remember();
            }
          }
        },
        options.golden
      );
    } else await this.mountPlace(view, options);
    if (this.fullscreen === view && !root.contains(document.activeElement)) root.focus({preventScroll: true});
    if (this.fullscreen === view && options.history !== false && !this.restoring && !this.jumping) {
      this.remember(push);
      if (push) view.depth = this.depth;
    }
    return true;
  }
  /** What a place shows; drawn again when the edition it shows changes. */
  private async mountPlace(view: PlaceView, options: PlaceOptions = {}) {
    const {name, body, actions} = view;
    if (name === 'library') {
      view.dispose = () => {
        this.libraryBrowser?.dispose();
        this.libraryBrowser = null;
      };
      await (await places.library()).libraryPlace.call(this, body, actions);
    } else if (name === 'settings')
      await (await places.settings()).settingsPlace.call(
        this,
        body,
        view,
        isSettingsSection(options.section) ? options.section : undefined
      );
    else if (name === 'notes') await (await places.notes()).notesPlace.call(this, body, view);
    else if (name === 'processing') await (await places.processing()).processingPlace.call(this, body);
    else if (name === 'search') await (await places.search()).searchPlace.call(this, body, view);
    else if (name === 'references')
      await (await places.references()).referencesPlace.call(
        this,
        body,
        view,
        options.references ?? (options.section === 'witnesses' ? 'witness' : 'bibliography')
      );
    else if (name === 'source') await (await places.source()).sourcePlace.call(this, body, view, options);
    else if (name === 'glossary' || name === 'guidelines')
      await (await places[name]()).policyPlace.call(this, body, name);
  }
  /** A section of the place on screen: Settings' sections, or References' lists. */
  private async placeSection(section: string) {
    const view = this.fullscreen;
    if (!view) return;
    if (view.name === 'settings' && isSettingsSection(section)) await this.settingsShow?.(section);
    else if (view.name === 'references' && (section === 'bibliography' || section === 'witnesses'))
      await this.referencesShow?.(section === 'witnesses' ? 'witness' : 'bibliography');
  }
  /** Places that show the bar's edition are drawn again for the edition it now shows. */
  private async refreshEditionPlaces() {
    for (const view of [this.fullscreen?.parent, this.fullscreen])
      if (view && editionPlaces.has(view.name)) {
        view.dispose?.();
        view.dispose = undefined;
        view.body.replaceChildren();
        if (view.name === 'glossary') this.glossaryPane = null;
        await this.mountPlace(view, {section: view.section});
      }
  }
  private async disposePlace(view: PlaceView) {
    view.dispose?.();
    view.dispose = undefined;
    view.root.remove();
    if (view.name === 'glossary') this.glossaryPane = null;
  }
  /** Close, Esc and Back, one level: a child returns to the place it was opened from, a first place to the text. */
  async closePlace(fromHistory = false) {
    const view = this.fullscreen;
    if (!view) return;
    // A Golden Edition closes as Back does: the place before it comes back (the Library it was opened from, or the
    // text it was started from), and Forward opens the edition again where it was. One opened by a link, with nothing
    // before it, keeps its entry for Back and shows the Library.
    if (view.name === 'golden' && !view.parent && !fromHistory) {
      const link = readProjectLink();
      // Only an edition with a project of its own has an entry of its own; one still being set up has none.
      const own =
        !!view.project &&
        !(history.state as Visit | null)?.kanava &&
        link?.project === view.project &&
        !link?.edition;
      if (own && this.depth > 0) {
        if (this.backing !== view) {
          this.backing = view;
          history.back();
        }
        return;
      }
      if (own) {
        await this.leaveGolden();
        return;
      }
    }
    // Opening it added a history entry: the place closes at once, and Back takes the entry away; the popstate that follows
    // finds the window already as the entry says.
    const state = (history.state as Visit | null)?.kanava?.surface;
    const ours =
      !!state && (view.parent ? state.child === view.name : state.place === view.name && !state.child);
    const back = !fromHistory && view.pushed && ours && this.depth > 0 && this.depth === view.depth;
    if (back) {
      this.skipPop++;
      history.back();
    }
    if (!view.parent) {
      this.closingPlace = true;
      try {
        await this.closeFullscreen();
      } finally {
        this.closingPlace = false;
      }
      // A Golden Edition started from a text closes back to that text, at its passage.
      if (view.returnTo && !this.fullscreen && !this.project)
        await this.openBookmark(view.returnTo.link).catch(report);
      if (!fromHistory && !back && !this.restoring) this.remember();
      return;
    }
    await flushPolicies();
    if (this.fullscreen !== view) return;
    const parent = view.parent;
    await this.disposePlace(view);
    parent.root.hidden = false;
    parent.root.inert = false;
    this.fullscreen = parent;
    this.syncToolbar();
    if (parent.name === 'settings') await this.settingsReload?.();
    // Focus and the selection go back to where they were in the parent, as the source editor's caret.
    const range =
      view.selection?.startContainer.isConnected && parent.root.contains(view.selection.startContainer)
        ? view.selection
        : null;
    const start = range
      ? range.startContainer instanceof HTMLElement
        ? range.startContainer
        : range.startContainer.parentElement
      : null;
    const target =
      (view.focus?.isConnected && parent.root.contains(view.focus) ? view.focus : null) ??
      start?.closest<HTMLElement>('[contenteditable="true"]') ??
      parent.root;
    target.focus({preventScroll: true});
    if (range) {
      const current = getSelection();
      current?.removeAllRanges();
      current?.addRange(range);
    }
    if (!fromHistory && !back && !this.restoring) this.remember();
  }
  /** Closes a Golden Edition that has no text under it for the Library home, keeping the edition's entry: Back opens it
   * again where it was. */
  private async leaveGolden() {
    this.closingPlace = true;
    try {
      await this.closeFullscreen();
    } finally {
      this.closingPlace = false;
    }
    if (this.fullscreen || this.restoring || this.jumping) return;
    // What it leaves showing, a text under it or else the Library home, takes a new entry after the edition's.
    if (this.project) this.remember(true);
    else {
      this.depth++;
      history.pushState({depth: this.depth} satisfies Partial<Visit>, '', projectURL(null));
    }
  }
  /** Shows exactly these places over the text, as a link, a reload, Back or Forward ask; history is left as it is. */
  private async applySurface(target: Surface | null) {
    const top = this.fullscreen,
      root = top?.parent ?? top;
    if (!target) {
      // An entry for the text alone, or for the Library home: whatever place is open closes, a Golden Edition too.
      if (top) {
        if (top.parent) await this.closePlace(true);
        if (this.fullscreen) await this.closeFullscreen();
      }
      return;
    }
    // The section and the other project belong to whichever place is Settings, or else to the first place.
    const forChild = target.child === 'settings',
      rootOptions = forChild ? {} : {section: target.section, project: target.of};
    if (!root || root.name !== target.place || (!forChild && target.of && root.project !== target.of)) {
      if (!(await this.openFullscreen(target.place, {...rootOptions, history: false}))) return;
    } else {
      if (top !== root && top?.name !== target.child) await this.closePlace(true);
      if (!forChild && target.section && root.section !== target.section)
        await this.placeSection(target.section);
    }
    const now = this.fullscreen,
      child = now?.parent ? now : null;
    if (target.child && child?.name !== target.child)
      await this.openFullscreen(target.child, {
        child: true,
        history: false,
        ...(forChild ? {section: target.section, project: target.of} : {})
      });
    else if (!target.child && child) await this.closePlace(true);
  }
  async closeFullscreen(restore = true, switching = false) {
    let view = this.fullscreen;
    if (!view) return;
    await flushPolicies();
    if (this.fullscreen !== view) return;
    // A child goes at once; the place under it closes as a first place does.
    if (view.parent) {
      const parent = view.parent;
      await this.disposePlace(view);
      parent.root.hidden = false;
      this.fullscreen = view = parent;
    }
    view.dispose?.();
    view.dispose = undefined;
    this.fullscreen = null;
    this.glossaryPane = null;
    view.root.inert = true;
    this.syncModes();
    if (view.name === 'golden') {
      if (!this.jumping && !this.restoring && !this.closingPlace) this.remember();
      // The tab named the edition while it was open (golden_edition.ts); it names what is under it again.
      document.title = this.project ? `${this.project.project.title} — Kanava` : 'Library — Kanava';
    }
    // Closed by anything but Close (a project opened from it, a mode chosen), it leaves no entry that would open it again.
    else if (
      !switching &&
      !this.closingPlace &&
      !this.jumping &&
      !this.restoring &&
      (history.state as Visit | null)?.kanava?.surface
    )
      this.remember();
    // The text comes back at once, with its place, caret and focus; the view fades out over it, inert.
    const fade = restore
      ? view.root
          .animate({opacity: [1, 0], transform: ['translateY(0)', 'translateY(3px)']}, motion('fast'))
          .finished.catch(() => {})
      : null;
    if (restore) this.leaving = view;
    // Over Publish, the place closes back to Publish, where it was.
    if (!switching && this.publishing) {
      await this.syncPublish();
      const publish = this.publication?.root;
      if (restore && publish && !this.fullscreen)
        (view.focus?.isConnected && publish.contains(view.focus) ? view.focus : publish).focus({
          preventScroll: true
        });
    } else if (!switching) {
      this.top.inert = this.scroll.inert = false;
      this.top.removeAttribute('aria-hidden');
      this.scroll.removeAttribute('aria-hidden');
      if (!this.project && !this.scroll.querySelector('.library-home')) this.empty();
      // A place may have changed the text's instructions (Guidelines, Glossary): Contents reads its count again.
      if (this.viewport) this.scheduleRailRefresh();
      if (restore) {
        const anchor = view.anchor,
          row = anchor ? this.scroll.querySelector<HTMLElement>(`[data-segment="${anchor.id}"]`) : null;
        if (anchor && row)
          this.scroll.scrollTop +=
            row.getBoundingClientRect().top - this.scroll.getBoundingClientRect().top - anchor.top;
        else if (anchor) this.scroll.scrollTop = anchor.scroll;
        if (!this.appearance.restoreCaret() && view.focus?.isConnected && !view.focus.closest('[inert]'))
          view.focus.focus({preventScroll: true});
        else if (!this.project)
          this.scroll.querySelector<HTMLElement>('.library-home')?.focus({preventScroll: true});
      } else document.dispatchEvent(new CustomEvent('kanava:retain-selection', {detail: null}));
    }
    await fade;
    view.root.remove();
    if (this.leaving === view) this.leaving = null;
    this.syncToolbar();
    // A view opened while this one faded out has taken over.
    if (switching || this.fullscreen || !restore || this.publishing) return;
    if (view.inspector && this.active) {
      await this.inspectorMotion.set(true);
      await this.renderPanel();
      this.syncPairControls();
    }
  }
  /** A passage filter stays current on its own: after work elsewhere changes passages, it is read again once
   * things settle, keeping the place, but never while a passage is being edited. */
  filterTimer = 0;
  navigateProjectMatch(match: ProjectMatch) {
    return this.jump(() => this.projectMatch(match));
  }
  /** A result found before a split or a merge, in the passage where it is now. */
  private async matchNow(match: ProjectMatch): Promise<ProjectMatch> {
    const id = match.translation_edition_id;
    if (!this.project || !id || this.project.editions.some(e => e.translation_edition_id === id))
      return match;
    const now = await this.editionNow(this.project, id, match.segment_id);
    return now
      ? {
          ...match,
          translation_edition_id: now.edition.translation_edition_id,
          text_version_id: now.edition.text_version_id,
          segment_id: now.segment
        }
      : match;
  }
  private async projectMatch(match: ProjectMatch) {
    match = await this.matchNow(match);
    if (this.project?.project.project_id !== match.project_id)
      throw new Error('The project changed. Reopen its search results.');
    const project = this.project;
    await this.flush();
    if (match.kind === 'annotations') {
      // A note found by search opens where it lives: its passage's Review tab, or Notes for a note on the whole project.
      const note = await api<Note>(
        `/projects/${project.project.project_id}/editorial/notes/${match.annotation_id}`
      );
      if (note.segment_id && note.text_version_id) {
        await this.showNote(note);
        return;
      }
      // A reply is shown in its conversation, under the note that began it.
      let root = note;
      for (let depth = 0; root.parent_annotation_id && depth < 8; depth++)
        root = await api<Note>(
          `/projects/${project.project.project_id}/editorial/notes/${root.parent_annotation_id}`
        );
      if (!(await this.projectNotes())) return;
      await this.threadPane?.reveal(root.annotation_id, {
        annotation_id: note.annotation_id,
        field: match.field!,
        start: match.start,
        end: match.end,
        text_sha256: match.text_sha256
      });
      return;
    }
    const edition = project.editions.find(e =>
      match.translation_edition_id
        ? e.translation_edition_id === match.translation_edition_id
        : e.text_version_id === match.text_version_id
    );
    if (!edition || !match.segment_id) {
      const retainedText = match.segment_id
        ? (await api<{source_text: string}>(`/sources/${match.text_version_id}/segments/${match.segment_id}`))
            .source_text
        : (await api<{version: {source_text: string}}>(`/sources/${match.text_version_id}`)).version
            .source_text;
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(retainedText));
      const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2, '0')).join('');
      if (hash !== match.text_sha256)
        throw new Error('The Tibetan text changed since this search. Search again.');
      const modal = dialog('Match in an earlier Tibetan text', true);
      const node = el('div', 'tibetan completion-prose');
      const chars = Array.from(retainedText);
      node.append(
        document.createTextNode(chars.slice(Math.max(0, match.start - 100), match.start).join('')),
        el('mark', '', chars.slice(match.start, match.end).join('')),
        document.createTextNode(chars.slice(match.end, match.end + 100).join(''))
      );
      modal.append(el('p', 'muted', 'No editable translation for this source version.'), node);
      return;
    }
    const state = await api<SegmentState>(
      `/editions/${edition.translation_edition_id}/segments/${match.segment_id}`
    );
    const text =
      match.kind === 'source'
        ? state.segment.source_text
        : (state.draft?.text ?? state.head?.target_text ?? '');
    if (this.fullscreen) await this.closeFullscreen(false);
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2, '0')).join('');
    if (
      hash !== match.text_sha256 ||
      (match.kind === 'target' &&
        ((state.head?.revision ?? 0) !== match.revision ||
          (state.draft?.sequence ?? null) !== match.draft_sequence))
    )
      throw new Error('The text changed since this search. Search again.');
    if (this.project?.project.project_id !== match.project_id) return;
    await this.leavePublish(false);
    this.publication?.follow(this.project, edition);
    this.edition = edition;
    this.active = null;
    this.activeState = null;
    this.searchQuery = '';
    this.searchScope = 'all';
    this.passageFilter = 'all';
    this.findOpen = false;
    this.view = 'editor';
    await this.appearance.setContext(match.project_id, 'editor');
    this.renderHeader();
    await this.loadRows();
    if (
      this.project?.project.project_id !== match.project_id ||
      this.edition?.translation_edition_id !== edition.translation_edition_id
    )
      return;
    await this.viewport?.jump(match.segment_id);
    await this.activate(match.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(
      `[data-segment="${match.segment_id}"] [data-side="${match.kind}"]`
    );
    if (!node || readText(node) !== text)
      throw new Error('The passage changed since this search. Search again.');
    restoreSelection(node, {start: match.start, end: match.end, text: match.matched_text});
    this.rememberView();
  }
  navigateNote(note: Note) {
    return this.jump(() => this.noteTarget(note));
  }
  private async noteTarget(note: Note) {
    if (!this.project || !note.segment_id || !note.text_version_id) return;
    const projectId = this.project.project.project_id;
    if (
      note.translation_edition_id &&
      !this.project.editions.some(e => e.translation_edition_id === note.translation_edition_id)
    ) {
      const now = await this.editionNow(this.project, note.translation_edition_id, note.segment_id);
      if (now)
        note = {
          ...note,
          translation_edition_id: now.edition.translation_edition_id,
          text_version_id: now.edition.text_version_id,
          segment_id: now.segment
        };
    }
    if (!note.segment_id) return;
    const edition = this.project.editions.find(e =>
      note.translation_edition_id
        ? e.translation_edition_id === note.translation_edition_id
        : e.text_version_id === note.text_version_id
    );
    if (!edition) throw new Error('This earlier Tibetan text has no translation edition.');
    await this.flush();
    const state = await api<SegmentState>(
      `/editions/${edition.translation_edition_id}/segments/${note.segment_id}`
    );
    const content =
      note.anchor_side === 'source'
        ? state.segment.source_text
        : (state.draft?.text ?? state.head?.target_text ?? '');
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2, '0')).join('');
    if (hash !== note.anchor_text_sha256)
      throw new Error('Note attached to an earlier text. Select the text again to reattach.');
    if (this.project?.project.project_id !== projectId) return;
    await this.leavePublish(false);
    this.publication?.follow(this.project, edition);
    this.edition = edition;
    this.searchQuery = '';
    this.passageFilter = 'all';
    this.searchScope = 'all';
    this.findOpen = false;
    this.active = null;
    this.activeState = null;
    this.view = 'editor';
    await this.appearance.setContext(projectId, 'editor');
    this.renderHeader();
    await this.loadRows();
    if (
      this.project?.project.project_id !== projectId ||
      this.edition?.translation_edition_id !== edition.translation_edition_id
    )
      return;
    await this.viewport?.jump(note.segment_id);
    await this.activate(note.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(
      `[data-segment="${note.segment_id}"] [data-side="${note.anchor_side}"]`
    );
    if (!node || readText(node) !== content)
      throw new Error('The text the note points to changed meanwhile. Open the note again.');
    if (note.start !== null && note.end !== null) {
      const text = Array.from(content).slice(note.start, note.end).join('');
      if (text !== note.anchor_text) throw new Error("The note's text is no longer in this passage.");
      restoreSelection(node, {start: note.start, end: note.end, text});
    }
    this.rememberView();
  }
  async pollProcessing() {
    if (this.polling || !this.project) return;
    this.polling = true;
    const projectId = this.project.project.project_id,
      eid = this.edition?.translation_edition_id,
      textVersionId = this.edition?.text_version_id;
    const pipelineWrite = this.pipelineWrite;
    try {
      const query = textVersionId ? `?text_version_id=${encodeURIComponent(textVersionId)}` : '';
      const status = await api<TextStatus>(`/projects/${projectId}/status${query}`);
      if (this.project?.project.project_id !== projectId || this.edition?.text_version_id !== textVersionId)
        return;
      if (
        !this.pipelineSaving &&
        pipelineWrite === this.pipelineWrite &&
        JSON.stringify(this.project.pipeline) !== JSON.stringify(status.pipeline)
      ) {
        this.project.pipeline = status.pipeline;
        this.quick.refresh();
      }
      // Its edition is in the list no more: its passages were split or merged elsewhere.
      if (eid && !status.editions.some(item => item.translation_edition_id === eid)) {
        await this.followPassages();
        if (this.edition?.translation_edition_id !== eid) return;
      }
      const processing = status.processing,
        active = processing.active;
      const signature = JSON.stringify([
        processing.counts,
        processing.worker_running,
        active?.job_id,
        active?.state,
        active?.stage,
        active?.completed,
        status.editions.map(item => [item.accepted, item.ready, item.last_edited_at]),
        status.text_revision ?? 0
      ]);
      const changed = !!this.statusSignature && signature !== this.statusSignature;
      this.statusSignature = signature;
      if (this.readyViewComplete && this.readyViewComplete === this.viewport) {
        const previous = this.status?.editions.find(item => item.translation_edition_id === eid);
        const latest = status.editions.find(item => item.translation_edition_id === eid);
        if (previous && latest && (latest.ready < previous.ready || latest.total !== previous.total)) {
          this.readyViewComplete = null;
          this.syncInspector();
        }
      }
      this.status = status;
      this.renderStatus();
      void this.refreshNoteCounts().catch(() => {});
      // Processing is a place, not a dialog: an open Processing view reads its changed runs in place.
      if (changed)
        document
          .querySelector('.processing-workbench')
          ?.dispatchEvent(new CustomEvent('kanava:processing-updated'));
      // A text still loading is left to finish: reloading it here would drop the passage a link is opening.
      if (
        this.viewport &&
        this.scroll.dataset.mounted === 'true' &&
        this.edition?.translation_edition_id === eid &&
        eid &&
        textVersionId
      ) {
        const reader = this.viewport;
        if (!reader.total) {
          // A new viewport reports zero until its first index loads.
          if (this.scroll.dataset.mounted === 'true' && status.source_status?.total) {
            await this.loadRows();
            return;
          }
          reader.setSegmentationStatus(segmentationStatus(status.source_status));
        }
        if (changed || processing.state === 'running' || reader.pendingRefresh) {
          if (this.view === 'reader') reader.preserveLayout();
          await reader.refreshMounted();
        }
        if (changed) {
          this.scheduleRailRefresh();
          this.scheduleFilterRefresh();
        }
      }
    } finally {
      this.polling = false;
    }
  }

  private glossaryTableKey() {
    return `kanava-glossary-table:${this.appearance.libraryId}:${clientId}:${this.project?.project.project_id}`;
  }
  async openGlossaryTable(policyId: string, entryId?: string) {
    if (!this.edition || this.tableOpening) return;
    this.tableOpening = true;
    try {
      const {GlossaryTable} = await loaded(import('./glossary_table'));
      if (this.glossaryTable) {
        await this.closeGlossaryTable(false);
      }
      await this.flush();
      this.tableFocus = document.activeElement as HTMLElement;
      this.tableInspector = this.inspectorMotion.open;
      const table = new GlossaryTable(
        policyId,
        this.appearance.libraryId,
        this.edition.target_language,
        () => this.closeGlossaryTable(),
        this.project?.shared_by ? this.edition.project_id : undefined
      );
      this.glossaryTable = table;
      recoveryStorage.setItem(this.glossaryTableKey(), policyId);
      this.top.inert = true;
      this.scroll.inert = true;
      this.top.setAttribute('aria-hidden', 'true');
      this.scroll.setAttribute('aria-hidden', 'true');
      this.main.append(table.root);
      if (this.fullscreen) this.fullscreen.root.inert = true;
      void this.inspectorMotion.set(false);
      void this.syncPublish();
      this.syncToolbar();
      table.root.animate({opacity: [0, 1], transform: ['translateY(4px)', 'translateY(0)']}, motion());
      try {
        await table.mount();
        if (entryId) table.focusEntry(entryId);
      } catch (error) {
        await this.closeGlossaryTable(false);
        throw error;
      }
    } finally {
      this.tableOpening = false;
    }
  }
  private tableClosing = false;
  async closeGlossaryTable(restore = true) {
    // A second Esc during the fade is not a second close.
    const table = this.glossaryTable;
    if (!table || this.tableClosing) return;
    this.tableClosing = true;
    try {
      await table.flush();
      if (this.glossaryTable !== table) return;
      recoveryStorage.removeItem(this.glossaryTableKey());
      table.root.inert = true;
      await table.root.animate(
        {opacity: [1, 0], transform: ['translateY(0)', 'translateY(3px)']},
        motion('fast')
      ).finished;
      table.dispose();
      recoveryStorage.removeItem(this.glossaryTableKey());
      this.glossaryTable = null;
      // The table may have opened over the Glossary view, which then takes the text area back.
      if (this.fullscreen) this.fullscreen.root.inert = false;
      else if (this.publishing) await this.syncPublish();
      else {
        this.top.inert = false;
        this.scroll.inert = false;
        this.top.removeAttribute('aria-hidden');
        this.scroll.removeAttribute('aria-hidden');
      }
      if (restore && this.tableInspector && !this.fullscreen) {
        await this.inspectorMotion.set(true);
        await this.renderPanel();
      }
      if (restore)
        (this.tableFocus?.isConnected
          ? this.tableFocus
          : this.main.querySelector<HTMLElement>('.glossary-edit-collection')
        )?.focus({preventScroll: true});
      this.syncToolbar();
    } finally {
      this.tableClosing = false;
    }
  }
}
// The parts' methods join the class's own.
for (const part of [WorkbenchText, WorkbenchPassages, WorkbenchInspector])
  for (const key of Object.getOwnPropertyNames(part.prototype))
    if (key !== 'constructor')
      Object.defineProperty(Workbench.prototype, key, Object.getOwnPropertyDescriptor(part.prototype, key)!);
const link = ((): ProjectLink | null => {
  try {
    return readProjectLink();
  } catch (error) {
    report(error);
    return null;
  }
})();
// The first screen's own code loads from the very start: the Library at home, or what a link opens over its text.
for (const name of link ? [link.place, link.child] : ['library'])
  if (name && name in places) void places[name as View]().catch(() => {});
if (link?.view === 'publish') void loaded(import('./publications')).catch(() => {});
// Library reads can start while recovery restores the journals this window will use.
void identity
  .then(async () => {
    const appearance = Appearance.readInitial();
    void appearance.catch(() => {});
    const opening = link ? Workbench.readProject(link.project, link.view) : undefined;
    await startHosted();
    const workbench = new Workbench();
    await workbench.start(link, opening, appearance);
    await workbench.libraryDrawn;
    // Once the first screen is drawn, the rest of the code loads while the window is idle: no place then waits for its code
    // when it first opens, and a window that an update finds open already holds all of it.
    const rest = () => {
      for (const load of Object.values(places)) void load().catch(() => {});
      for (const code of [import('./publications'), import('./glossary_table')])
        void loaded<unknown>(code).catch(() => {});
    };
    if ('requestIdleCallback' in window) requestIdleCallback(rest, {timeout: 2000});
    else setTimeout(rest);
  })
  .catch(report);
