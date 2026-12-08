import {hostedAccount} from './account';
import {startHosted, signOut} from './hosted';
import {recoveryStorage} from './account';
import {agentAccessPanel} from './agent_access';
import {modelsPanel} from './model_catalog';
import {processingHistory} from './processing_history';
import {NoteTools, type Note, type NoteInput} from './editorial';
import {prepareGoldenEdition, showSourceEvidence, type GoldenPreparationOptions} from './golden_edition';
import {ThreadPane} from './note_threads';
import {TranslationVersionsPane} from './translation_versions';
import {passageEvents, type Revision} from './passage_history';
import {flushThreadInput,threadComposing,type NoteAnchor} from './thread_composer';
import type {AnchorSpan} from './thread_view';
import {ProjectSettings, type ProjectSection} from './management';
import {processingControls} from './processing_controls';
import {pipelineControls, pipelineDefaults, pipelineStages, type PipelineStage, wordMatchingControl, wordMatchingHint} from './project_pipeline';
import {excerptLine, matchPlace, ProjectSearch, type ProjectMatch, type ProjectQuery} from './project_search';
import {phoneticEditor, flushPhonetics, pendingPhonetics, phoneticComposing} from './phonetic_editing';
import {loadWorkspace, readWorkspace, updateWorkspace, flushWorkspace, workspacePending, workspacePanel} from './workspace_preferences';
import {flushPolicies, pendingPolicies, policyComposing} from './policy_drafts';
import {clearAlignmentHighlight, highlightAlignment} from './alignment_selection';
import {alignmentProposals} from './alignment_proposals';
import {mappingNavigation} from './mapping_navigation';
import {keyboardHelp} from './workbench_keys';
import {Commands, groups, mac, type Command, type Group} from './commands';
import {QuickOpen, score, settled, type Entry, type Source} from './quick_open';
import {FindBar, scopes, type Find} from './find_bar';
import {SelectionBubble} from './selection_bubble';
import {saveLabels, saveState, type SaveKind} from './save_state';
import {connectionMessage, describe, processingPanel, resumeProcessing, segmentationStatus, type ConnectionCheck, type TextStatus} from './processing_status';
import {OutlineRail, type Earlier} from './outline_rail';
import {PassageConversation, conversationSignature, type ConversationHost, type PassageSummary} from './passage_conversation';
import {PassageReady, footWords} from './passage_ready';
import {wordAdoption} from './word_adoption';
import {boundaryRecovery, wordBoundaries} from './token_boundaries';
import './styles/index.css';
import {LibraryBrowser} from './library_browser';
import {completedImportForm} from './completed_import';
import {projectURL, readProjectLink, type ProjectLink} from './project_links';
import {FloatingPanel} from './floating_panel';
import {iconButton} from './navigation_icons';
import {pairTool, toolState, readyState, toolbarKey} from './pair_controls';
import {glyph, passageFilters, PassageStatus, passageStyles, stageOf, styleTags, wordLinks} from './passage_state';
import {PairDisclosure, InspectorMotion} from './surface_motion';
import {PaneLayout} from './pane_layout';
import {passageTerms, selectionAnswers, type WordsSelection} from './words';
import {Appearance} from './appearance';
import {themeLabels} from './theme';
import {watchTibetan} from './tibetan';
import {ResearchPane} from './research';
import {PolicyPane, type PolicyHost} from './policies';
import {GlossaryPane} from './glossary_pane';
import {installTooltips} from './tooltips';
import {GlossaryTable} from './glossary_table';
import {DictionaryPane} from './dictionaries';
import {dictionaryChoices, type DictionaryAccess} from './dictionary_access';
import {BackupPane} from './backups';
import {Publications} from './publications';
import {layouts, readIndexForOpening, TextViewport, type Item, type ReadingIndex, type ReadingPosition, type ViewUnit} from './viewport';
import {SourceEditor, type SourceDraftState} from './source_editor';
import {sourceHeader, sourceObject} from './source_content';
import {actionBar, api, ApiError, button, clientId, dialog, dialogActions, el, field, identity, input, notify, notifyUndo, operation, report, select, retryRead, type PlaceSave} from './client';
import {count, openItems, passageLabel} from './labels';
import {findRanges, markCurrent, markFinds} from './find_marks';
import {motion} from './motion';
import {DraftSession, pendingDrafts, forgetPending, undoPassage} from './drafts';
import {capture, extractMarks, insertPlainText, readText, renderText, restoreSelection, textPoint, type TextSelection} from './text';
import type {Alignment, CorpusEntry, Draft, Edition, MemoryEntry, Pair, Phonetic, Project, ProjectDetail, Row, SegmentState, Token} from './types';

/** The passage inspector shows only the selected passage, in three tabs. Notes are threads in Review. */
type InspectorTab = 'review' | 'words' | 'history';
/** The part of Words a command opened: the AI commands, the alignment editor or Phonetics. */
type WordsFocus = '' | 'research' | 'alignment' | 'phonetics';
const inspectorTabs: [InspectorTab, string][] = [['review', 'Review'], ['words', 'Words'], ['history', 'History']];
/** An edition in the bar: the two default editions need only their first word beside the title, Readable · en and Word · en. */
const editionLabel = (edition: Edition) => `${/^(readable|word) translation$/i.test(edition.name) ? edition.name.split(' ')[0] : edition.name} · ${edition.target_language}`;
/** The modes in the bar: Translate and Read show the text; Publish has a view of its own over it. */
type Mode = 'editor' | 'reader' | 'publish';
/** The places over the text, as the URL and history keep them: the place, its section, a child opened from it,
 * and the project it shows when that is not the open one (Settings for another project). */
type Surface = {place: View; section?: string; child?: View; of?: string};
/** Where the reader was: a project, an edition, a mode, a place in the text and the places over it. Back and forward return to these. */
type Place = {project: string; edition: string; view: Mode; segment: number | null; position: ReadingPosition | null; surface?: Surface | null};
/** A history entry: the place, and how many entries Kanava has added before it. */
type Visit = {kanava: Place; depth: number};
/** The places the menu opens over the text area. */
type View = 'library' | 'glossary' | 'guidelines' | 'references' | 'notes' | 'processing' | 'search' | 'source' | 'settings' | 'golden';
const placeTitles: Record<View, string> = {library: 'Library', glossary: 'Glossary', guidelines: 'Guidelines', references: 'References', notes: 'Notes', processing: 'Processing', search: 'Project search', source: 'Edit source', settings: 'Settings', golden: 'Golden Edition'};
const views = Object.keys(placeTitles) as View[];
/** Places that belong to the open project and need one of its editions. */
const projectPlaces = new Set<View>(['glossary', 'guidelines', 'references', 'notes', 'processing', 'search', 'source']);
/** Places that show one edition's content: they follow the bar's edition. */
const editionPlaces = new Set<View>(['glossary', 'guidelines', 'notes', 'search']);
/** Every setting, in one place, grouped by whom it applies to: one project, every project in this library, or you. */
type SettingsSection = 'general' | 'access' | 'processing' | 'sources' | 'editions' | 'models' | 'ai-review' | 'dictionaries' | 'backups' | 'appearance' | 'workspace' | 'agents' | 'shortcuts';
type SettingsGroup = 'project' | 'library' | 'personal';
const settingsGroups: {group: SettingsGroup; title: string; sections: [SettingsSection, string][]}[] = [
  {group: 'project', title: 'Project', sections: [['general', 'General'], ['access', 'Access'], ['processing', 'Processing'], ['sources', 'Sources'], ['editions', 'Editions']]},
  {group: 'library', title: 'Library', sections: [['models', 'Models'], ['ai-review', 'AI review'], ['dictionaries', 'Dictionaries'], ['backups', 'Backups']]},
  {group: 'personal', title: 'Personal', sections: [['appearance', 'Appearance'], ['workspace', 'Workspace'], ['agents', 'Agent access'], ['shortcuts', 'Keyboard shortcuts']]},
];
const settingsSections = settingsGroups.flatMap(group => group.sections);
const isSettingsSection = (value: string | undefined): value is SettingsSection => !!value && settingsSections.some(([key]) => key === value);
/** Project settings' sections each show one or more of the project settings' own parts. */
const projectParts: Partial<Record<SettingsSection, ProjectSection[]>> = {general: ['project', 'archive'], access: ['access'], processing: ['processing'], sources: ['sources'], editions: ['editions']};
/** The three ways to start a project, in the New project dialog. */
type NewWay = 'text' | 'golden' | 'import';
/** One header for every place: its title, after the place it was opened from, whose it is, where its own work stands,
 * its own actions, and Close. It lines up with the place's content (places.css). */
function placeHeader(title: string, context: string, close?: () => unknown, parent?: {title: string; back: () => unknown}) {
  const header = el('header', 'pane-header fullscreen-header place-header'), titles = el('div', 'pane-heading'), actions = el('div', 'pane-actions'), heading = el('h2', 'pane-title');
  if (parent) {
    const up = button(parent.title, () => {void parent.back();}, 'quiet place-parent'); up.setAttribute('aria-label', `Back to ${parent.title}`);
    heading.append(up, el('span', 'place-crumb', '›'), el('span', 'place-current', title)); header.dataset.child = 'true';
  } else heading.textContent = title;
  // The context line is interface text: its Tibetan runs take the Tibetan face (tibetan.ts), its Latin stays in the interface's.
  titles.append(heading); if (context) titles.append(el('p', 'pane-context', context));
  const save = el('p', 'place-save'); save.setAttribute('role', 'status'); save.hidden = true; actions.append(save);
  if (close) actions.append(iconButton('close', `Close ${title}`, () => {void close();}));
  header.append(titles, actions); return {header, actions, titles, save};
}
/** The width a classic scrollbar takes from a scrolling body, 0 where scrollbars overlay the content: a place header keeps
 * the same gutter, so it lines up with the content under it (places.css). Measured once. */
function measureScrollbar() {
  // A body as the places draw it: its scrollbar colour makes the browser draw a classic scrollbar where it would otherwise overlay.
  const probe = el('div', 'pane-body'); probe.style.cssText = 'position:absolute;inset-block-start:-1000px;inline-size:100px;block-size:100px;visibility:hidden';
  document.body.append(probe); const width = probe.offsetWidth - probe.clientWidth; probe.remove();
  document.documentElement.style.setProperty('--scrollbar', `${width}px`);
}
/** Says where a place's own work stands, in its header's save line; nothing when there is nothing to say. */
function placeSave(save: HTMLElement | undefined, text: string, state: PlaceSave['state'] = 'saved') {
  if (!save) return; save.textContent = text; save.dataset.state = state; save.hidden = !text;
}
/** A place on screen: what it is, its parts, what it shows, and what closing it returns to. */
interface PlaceView {
  name: View; root: HTMLElement; body: HTMLElement; actions: HTMLElement; project?: string; preparation?: string; section?: string;
  /** The header's save line (placeSave). */
  save?: HTMLElement;
  dispose?: () => void; inspector: boolean; focus: HTMLElement | null; anchor: {id: number; top: number; scroll: number} | null;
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
interface PlaceOptions {project?: string; section?: string; golden?: GoldenPreparationOptions; child?: boolean; history?: boolean; draft?: SourceDraftState; passage?: number; references?: 'bibliography' | 'witness'}
const modKey = mac ? '⌘' : 'Ctrl+';
/** A choice this window keeps across a reload, where session storage is available. */
const remembered = (key: string) => { try { return sessionStorage.getItem(key) === 'on'; } catch { return false; } };
/** Keys at passage level (navigation mode): Esc from the text lifts you there. */
const passageKeys = 'J K ArrowDown ArrowUp Enter R F W N H / [ ]';
/** What a rendered tab depends on in a passage's state. */
/** The glossary terms Words shows; another window can change them without touching the passage (#335). */
const termsKey = (state: SegmentState | null) => JSON.stringify(state?.terms ?? []);
const stateKey = (state: SegmentState | null) => state ? [state.segment.segment_id, state.head?.revision ?? 0, state.draft?.sequence ?? 0, state.ready, state.source_tokens?.token_snapshot_id ?? ''].join(':') : '';

class Workbench {
  private notesTools: NoteTools | null = null; private noteToolsFor = ''; private threadPane: ThreadPane | null = null;
  private referencesShow: ((kind: 'bibliography' | 'witness') => Promise<void>) | null = null;
  private settingsReload: (() => Promise<void>) | null = null; private settingsRefreshPicker: (() => void) | null = null;
  private conversation: PassageConversation | null = null; private summary: PassageSummary | null = null; private composeIntent: boolean | NoteAnchor = false; private noteIntent = '';
  /** The passage's conversation, out of sight, that Words and History count what waits from (#403), and what it was made for. */
  private counter: PassageConversation | null = null; private counterKey = '';
  private tabIntent: {tab: InspectorTab; id: number; eid: string; focus: WordsFocus} | null = null;
  private noteCounts=new Map<number,{total:number;open:number}>();
  private noteCountEdition='';private noteCountAt=0;private noteCountBusy=false;
  private glossaryTable: GlossaryTable | null = null;
  private glossaryPane: GlossaryPane | null = null;
  private tableFocus: HTMLElement | null = null;
  private tableInspector = false;
  private tableOpening = false;
  private searchQuery=''; private searchScope='all'; private passageFilter='all';
  private projectQuery: ProjectQuery = {query: '', scope: 'all'}; private projectSearch: ProjectSearch | null = null;
  private unresolvedFlight=false;
  private viewport: TextViewport | null = null;
  private readyViewComplete: TextViewport | null = null;
  private readyChanges = 0;
  private sourceEditor: SourceEditor | null = null;
  private recoveries: Awaited<ReturnType<typeof pendingDrafts>> = [];
  private projects: Project[] = []; private project: ProjectDetail | null = null; private edition: Edition | null = null;
  private readonly root = document.querySelector<HTMLElement>('#app')!;
  private readonly appbar=el('header','app-bar'); private readonly body=el('div','workbench-body');
  private menu:FloatingPanel|null=null; private styles:FloatingPanel|null=null;
  private libraryBrowser:LibraryBrowser|null=null;
  private editingSelection:{eid:string;id:number;range:TextSelection;text:string}|null=null;
  private readonly main = el('main', 'workspace'); private readonly top = el('header', 'workspace-header');
  private readonly scroll = el('section', 'text-scroll'); private readonly inspector = el('aside', 'inspector');
  private readonly inspectorMotion = new InspectorMotion(this.inspector, () => this.viewport?.preserveLayout(), () => this.scroll.querySelector<HTMLElement>('.reading-canvas'),
    // The frame follows the inspector: where it cannot dock beside the full block, the text makes room, keeping its place.
    open => {const apply = () => {this.layout.open = open; this.layout.update();}; if (this.viewport) this.viewport.relayout(apply, this.active); else apply(); this.keepInspector(open ? this.tab : null);});
  private readonly layout = new PaneLayout(this.body, this.scroll, () => `kanava-pane-pinned:${this.appearance.libraryId}`, () => `kanava-rail-collapsed:${this.appearance.libraryId}`);
  private versionsPane:TranslationVersionsPane|null=null; private answers: ReturnType<typeof selectionAnswers> | null = null;
  // The inspector: a header naming the passage, four tabs, and Ready in its footer.
  private readonly inspectorContext = el('p', 'pane-context inspector-context'); private readonly tabs = new Map<InspectorTab, HTMLButtonElement>();
  private readonly readyButton = button('Mark Ready', () => this.footerReady(), 'primary inspector-ready');
  private readonly footStanding = el('p', 'inspector-standing'); private readonly footSentence = el('p', 'inspector-sentence');
  private readonly reviseButton = button('Ask the translator to revise', () => this.requestFix(), 'inspector-link'); private readonly fixControl = button('Pause', () => this.controlFix(), 'inspector-link'); private readonly pin = iconButton('pin', 'Keep the inspector beside the text', () => this.togglePin());
  private readonly previous = iconButton('up', 'Previous passage', () => this.stepPassage(-1)); private readonly next = iconButton('down', 'Next passage', () => this.stepPassage(1));
  private fullscreen: PlaceView | null = null;
  /** Shows the Library in a layout, wherever it is shown now: the home page or its view over a text. */
  private settingsSection: SettingsSection | null = null; private settingsShow: ((section: SettingsSection) => Promise<void>) | null = null; private projectSettings: ProjectSettings | null = null;
  private leaving: PlaceView | null = null;
  private wordsTimer = 0; private readonly edge = el('div', 'inspector-resize');
  // The command layer: one registry for the palette, the keyboard, tooltips and the shortcuts dialog.
  private readonly commands = new Commands(); private readonly quick = new QuickOpen(); private findBar: FindBar | null = null; private findOpen = false;
  private pipelineWrite = 0; private pipelineSaving = false; private pipelineFlight: Promise<unknown> = Promise.resolve();
  private readonly bubble = new SelectionBubble(command => this.formatSelection(command), command => command === 'link' ? `${modKey}K` : this.commands.shortcut(`edit.${command}`),
    () => void this.noteOnSelection().catch(report));
  private readonly regionFocus = new Map<HTMLElement, HTMLElement>(); private historyTimer = 0; private restoring = false; private jumping = false; private bubbleFrame = 0;
  private depth = 0; private departure: Place | null = null; private skipPop = 0; private closingPlace = false;
  private historyFlight: Promise<void> = Promise.resolve(); private historyIntent = 0;
  private readonly hud = el('p', 'hud');
  // Focus mode (stage 6): the text alone, the active passage held on one line and the rest dimmed.
  private focusMode = false; private readonly focusEdge = el('div', 'focus-edge'); private readonly menuChecks = new Map<HTMLElement, () => boolean>(); private readonly menuEnabled = new Map<HTMLElement, () => boolean>();
  // The bar (stage 5): where you are, the mode, and what is happening.
  private status: TextStatus | null = null; private statusSignature = ''; private chip: HTMLButtonElement | null = null; private chipRetry: HTMLButtonElement | null = null; private chipPanel: FloatingPanel | null = null;
  private saveControl: HTMLButtonElement | null = null; private barProgress: {meter: HTMLProgressElement; text: HTMLElement; draft: HTMLElement} | null = null; private barSubtitle: HTMLElement | null = null;
  /** Publish (publications.ts): the open project's view, kept while other modes are shown, and whether it is the mode now.
   * `view` stays the text's own mode, Translate or Read, which the text keeps under Publish. */
  private publication: Publications | null = null; private publishing = false; private publishInspector = false; private reviewShown = false;
  // The outline rail (stage 5) and every passage of the text for its map, whatever the find shows.
  private readonly rail = new OutlineRail({
    go: id => this.goToPassage(id, false), unresolved: direction => this.moveUnresolved(direction), finding: direction => this.moveFinding(direction),
    // Where you are: the active passage while it is in view, otherwise the first passage in view.
    place: () => {const range = this.viewport?.visibleRange() ?? null, active = this.active, seen = active !== null && !!range && active >= range.first && active <= range.last;
      return {current: seen ? active : range?.first ?? active ?? null, first: range?.first ?? null, last: range?.last ?? null};},
    toggle: () => this.toggleRail(),
    // A change of instructions is said once for the edition, with the way to review its passages again (weak spots T6).
    canReviewAgain: () => this.project?.pipeline.auto_review !== false,
    reviewAgain: async () => {
      const edition = this.edition; if (!edition) return;
      await api(`/editions/${edition.translation_edition_id}/review-again`, 'POST');
      notify('Reviewing again under the current instructions. Processing shows the progress.');
    },
  });
  private railText: {edition: string; items: Item[]; total: number; earlier: Earlier} | null = null; private railTimer = 0;
  private boundary: {id: number; eid: string; disclosure: PairDisclosure; editor?: ReturnType<typeof wordBoundaries>; wanted: boolean} | null = null;
  private panelIntent = 0;
  private renderedPanel = ''; private renderedState = '';
  /** The last state shown for the active passage: typing clears activeState until the passage is fetched again, and the header, counts and Ready keep it meanwhile. */
  private inspected: SegmentState | null = null;
  /** Mark Ready and its Undo (passage_ready.ts). */
  private readonly readyFlow = new PassageReady({
    edition: () => this.edition?.translation_edition_id, active: () => this.active, state: () => this.activeState,
    flush: () => this.flush(), activate: id => this.activate(id), session: id => this.sessions.get(id),
    editableSession: (id, eid) => this.editableSession(id, eid), acceptsOnReady: state => this.acceptsOnReady(state),
    busy: (id, busy) => {
      const control = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .ready-action`);
      if (busy) {this.readyViewComplete = null; control?.setAttribute('aria-busy', 'true');} else control?.removeAttribute('aria-busy');
      this.syncInspector();
    },
    settled: (id, eid, state, ready, advance) => this.readySettled(id, eid, state, ready, advance),
  });
  private inspectorBody = el('div', 'inspector-body pane-body'); private readonly inspectorTitle = el('h2', 'pane-title');
  private readonly research = new ResearchPane();
  private readonly appearance = new Appearance(); private sessions = new Map<number, DraftSession>();
  private activationIntent=0; private active: number | null = null; private activeState: SegmentState | null = null; private selected: TextSelection | null = null;
  private selectedSide: 'source' | 'target' = 'source'; private selectionSegment: number | null = null; private selectionEdition: string | null = null; private selectionBase = ''; private view: 'editor' | 'reader' = 'editor'; private tab: InspectorTab = 'review'; private wordsFocus: WordsFocus = '';
  private polling = false; private phonetics = new Map<number, Phonetic>();
  private viewFlight: Promise<void> = Promise.resolve();
  private loadSequence = 0; private returnFocus: HTMLElement | null = null;

  async start(link: ProjectLink | null, opening: ReturnType<typeof Workbench.readProject> | undefined,
              initialAppearance: Promise<Awaited<ReturnType<typeof Appearance.readInitial>>>) {
    wordLinks.required = () => this.project?.pipeline.word_matching !== false;
    installTooltips(); watchTibetan(); measureScrollbar(); this.registerCommands(); this.rail.bind((control, id) => this.commands.bind(control, id));
    // Installed as its own window, Kanava explains a stopped server instead of showing the browser's error (public/sw.js).
    if ('serviceWorker' in navigator) void navigator.serviceWorker.register('/sw.js').catch(() => {});
    document.addEventListener('kanava:notes-changed',()=>void this.refreshNoteCounts(true).catch(report));
    document.addEventListener('kanava:note-counts-refresh',()=>void this.refreshNoteCounts().catch(report));
    this.inspector.id = 'passage-inspector'; this.inspector.setAttribute('aria-label', 'Passage inspector'); this.root.append(this.appbar,this.body);this.body.append(this.rail.node,this.main,this.inspectorMotion.shell); this.main.append(this.top, this.scroll); this.inspector.hidden = true;
    new ResizeObserver(()=>this.root.style.setProperty('--app-bar-offset',this.appbar.getBoundingClientRect().height+'px')).observe(this.appbar);
    // An inspector floating over the text starts under the find bar, when that is open.
    new ResizeObserver(()=>this.body.style.setProperty('--workspace-top',this.top.offsetHeight+'px')).observe(this.top);
    const heading = el('header', 'pane-header inspector-header'), titles = el('div', 'pane-heading'), actions = el('div', 'pane-actions');
    titles.append(this.inspectorTitle, this.inspectorContext); actions.append(this.commands.bind(this.previous, 'passage.previous'), this.commands.bind(this.next, 'passage.next'), this.commands.bind(this.pin, 'inspector.pin'), this.commands.bind(iconButton('close', 'Close inspector', () => this.closePanel()), 'inspector.close')); heading.append(titles, actions);
    const strip = el('div', 'inspector-tabs'); strip.setAttribute('role', 'tablist'); strip.setAttribute('aria-label', 'Passage inspector');
    for (const [tab, label] of inspectorTabs) {
      const control = button('', () => this.openInspector(tab), 'inspector-tab'); control.id = `inspector-tab-${tab}`; control.dataset.tab = tab; control.setAttribute('role', 'tab'); control.setAttribute('aria-controls', 'inspector-tabpanel');
      control.append(el('span', 'tab-label', label), el('span', 'tab-count')); this.tabs.set(tab, control); strip.append(control);
    }
    strip.addEventListener('keydown', event => { const order = inspectorTabs.map(([tab]) => tab), at = order.indexOf(this.tab); const next = event.key === 'ArrowRight' ? order[(at + 1) % order.length] : event.key === 'ArrowLeft' ? order[(at + order.length - 1) % order.length] : event.key === 'Home' ? order[0] : event.key === 'End' ? order[order.length - 1] : null; if (!next) return; event.preventDefault(); void this.openInspector(next).then(() => this.tabs.get(next)?.focus()).catch(report); });
    // Ready shows its keys beside it, so it needs no tooltip.
    // The foot says where the passage stands and what Mark Ready keeps (passage_ready.ts), and holds Ready and the correction round's controls.
    const footer = el('footer', 'pane-footer inspector-footer'), footRow = el('div', 'inspector-foot-actions'); this.commands.bind(this.readyButton, 'ready'); delete this.readyButton.dataset.shortcut;
    this.reviseButton.hidden = this.fixControl.hidden = true; this.footStanding.id = 'inspector-standing'; this.footSentence.id = 'inspector-sentence'; this.readyButton.setAttribute('aria-describedby', 'inspector-standing inspector-sentence');
    this.footSentence.setAttribute('aria-live', 'polite');
    footRow.append(this.readyButton, this.reviseButton, this.fixControl, el('kbd', 'shortcut', this.commands.shortcut('ready'))); footer.append(this.footStanding, this.footSentence, footRow);
    this.resizeEdge(this.edge); this.pin.hidden = true; this.inspectorBody.id = 'inspector-tabpanel'; this.inspectorBody.setAttribute('role', 'tabpanel');
    this.inspector.append(this.edge, heading, strip, this.inspectorBody, footer);
    document.addEventListener('kanava:pane-layout', () => this.syncInspector());
    document.addEventListener('keydown', event => {
      if (this.glossaryTable) { if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog[open]')) void this.closeGlossaryTable().catch(report); else if (!event.defaultPrevented && !event.isComposing && !document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')) this.commands.handle(event, true); return; }
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || (policyComposing() || phoneticComposing() || threadComposing()) || [...this.sessions.values()].some(s => s.composing)) return;
      if (document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')) return;
      // Editors with keys of their own, a full-screen view and source editing take only the commands that work anywhere.
      const target = event.target instanceof HTMLElement ? event.target : null;
      const restricted = !!this.fullscreen || this.publishing || !!this.sourceEditor || !!target?.closest('[data-policy-field], .phonetic-editing, .glossary-pane, .thread-pane, .version-inspector, .words-lookup');
      if (this.commands.handle(event, restricted)) return;
      // Esc closes a place, one level: a child returns to its parent, a first place to the mode under it. Publish is a mode, so it stays.
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) {if (this.fullscreen) {void this.closePlace().catch(report); return;} if (this.publishing) return; if (this.boundary?.wanted && (!this.inspectorMotion.open || this.boundary.disclosure.node.contains(document.activeElement))) void this.closeWordBoundaries(); else if (this.focusMode && !this.inspectorMotion.open) void this.setFocus(false); else void this.closePanel();}
    });
    // Back and forward (⌘[ ⌘], or the browser's own) return to the places jumps left.
    window.addEventListener('popstate', event => {
      // Close already did what this Back asks: the place is gone, only the count of entries follows.
      if (this.skipPop > 0) {this.skipPop--; this.depth = (event.state as Visit | null)?.depth ?? 0; return;}
      const href = location.href, visit = event.state as Visit | null, intent = ++this.historyIntent;
      this.historyFlight = this.historyFlight.catch(report).then(async () => {
        if (intent !== this.historyIntent) return;
        try {
          const link = readProjectLink(href), place = visit?.kanava;
          // Only the places over the text differ: open or close them, and leave the text where it is.
          if (link && place && this.sameText(place)) {this.restoring = true; await this.applySurface(place.surface ?? null);}
          else if (link && place?.project === link.project && place.edition === link.edition && place.view === link.view) await this.restorePlace(visit);
          else if (link) {this.restoring = true; clearTimeout(this.historyTimer); await this.openBookmark(link);}
          else if (!this.project && this.fullscreen) {this.restoring = true; await this.applySurface(null);}
        } catch (error) {report(error);}
        finally {this.restoring = false; if (intent === this.historyIntent) {this.depth = visit?.depth ?? 0; this.remember();}}
      });
    });
    document.addEventListener('kanava:jumping', () => this.beforeJump()); document.addEventListener('kanava:jumped', () => this.afterJump());
    // The bubble follows its selection as the text scrolls, and goes when the selection leaves the view.
    this.scroll.addEventListener('scroll', () => {this.scheduleRemember(); if (this.bubble.shown) {cancelAnimationFrame(this.bubbleFrame); this.bubbleFrame = requestAnimationFrame(() => this.updateBubble());}}, {passive: true});
    document.addEventListener('focusin', event => {const target = event.target instanceof HTMLElement ? event.target : null, region = target ? this.regions().find(node => node.contains(target)) : null; if (region && target) this.regionFocus.set(region, target);});
    this.scroll.addEventListener('keydown', event => this.passageKey(event));
    this.scroll.addEventListener('input', () => {
      if (this.readyViewComplete) {this.readyViewComplete = null; this.syncInspector();}
    });
    // The bubble belongs to a selection in a focused translation.
    this.scroll.addEventListener('focusout', event => {if (event.target instanceof HTMLElement && event.target.matches('.target-text')) this.bubble.hide();});
    this.hud.setAttribute('role', 'status'); document.body.append(this.hud);
    // In focus mode the top edge of the window brings the bar back while the pointer is there.
    this.focusEdge.setAttribute('aria-hidden', 'true'); this.root.append(this.focusEdge);
    document.addEventListener('kanava:theme', () => this.syncChecks());
    // One save state for every surface that saves (H2): passages first, then the rest.
    saveState.register(() => {
      const sessions = [...this.sessions.values()];
      return sessions.some(session => session.conflicted) ? 'conflict' : sessions.some(session => session.failed) ? 'failed' : sessions.some(session => session.dirty) ? 'saving' : null;
    });
    saveState.register(() => pendingPolicies() || workspacePending() || pendingPhonetics() || this.appearance.pending || this.sourceEditor?.pending || this.glossaryTable?.pending ? 'saving' : null);
    saveState.subscribe(kind => this.renderSave(kind)); saveState.start();
    try { this.reviewShown = recoveryStorage.getItem('kanava-reader-review') === 'true'; } catch { /* The choice lasts for this window. */ }
    window.addEventListener('beforeunload', event => { if (threadComposing() || this.glossaryTable?.pending || [...this.sessions.values()].some(s => s.dirty) || this.appearance.pending || this.sourceEditor?.pending || pendingPolicies() || workspacePending() || pendingPhonetics()) { event.preventDefault(); void this.flush().catch(report); } });
    document.addEventListener('paste', event => { const target = event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[contenteditable]') : null; if (target && !event.defaultPrevented) { event.preventDefault(); insertPlainText(target, event.clipboardData?.getData('text/plain') ?? ''); } });
    document.addEventListener('selectionchange', () => {
      this.showAlignedSelection(); cancelAnimationFrame(this.bubbleFrame); this.bubbleFrame = requestAnimationFrame(() => this.updateBubble());
      const selection = window.getSelection(); const parent = selection?.anchorNode instanceof HTMLElement ? selection.anchorNode : selection?.anchorNode?.parentElement;
      const node = parent?.closest<HTMLElement>('[data-side]');
      if(node?.dataset.side==='target'&&this.view==='editor'&&this.scroll.contains(node)&&!this.sourceEditor){const range=capture(node),id=Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment),eid=this.edition?.translation_edition_id;if(range&&eid)this.editingSelection={eid,id,range,text:readText(node)};}
      if(node?.dataset.side==='source'&&this.scroll.contains(node)||selection&&!selection.isCollapsed&&parent&&!this.scroll.contains(parent))this.editingSelection=null;
      this.syncToolbar();if (!node || selection?.isCollapsed) return;
      const captured = capture(node); if (captured && captured.text) { this.selected = captured; this.selectedSide = node.dataset.side as 'source' | 'target'; this.selectionSegment = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment); this.selectionEdition = this.edition?.translation_edition_id ?? null; this.selectionBase = readText(node); this.scheduleWords(); }
    });
    document.addEventListener('input',()=>requestAnimationFrame(()=>this.syncToolbar()));
    document.addEventListener('focusin',event=>{if(event.target instanceof HTMLElement&&event.target.closest('.thread-pane textarea,.version-inspector')){this.editingSelection=null;this.syncToolbar();}});
    const entry = link?.project ?? recoveryStorage.getItem('kanava-project');
    if (!link && entry) opening = Workbench.readProject(entry);
    this.appearance.load(await initialAppearance);
    void Promise.all([document.fonts.load('24px \"Noto Serif Tibetan\"', 'བོད་'), document.fonts.load('19px Lora', 'Translation')]).then(fonts => { if (fonts.some(f => f.length === 0)) notify('A bundled font could not load. The current display is using a fallback.', true); }).catch(report);
    try {
      if (link) {
        this.restoring = true; const prior = (history.state as Visit | null)?.kanava, kept = this.keptInspector();
        await this.openBookmark(link, prior?.project === link.project && prior.edition === link.edition && prior.view === link.view, opening);
        // A reload returns to the passage as it was: with its inspector open on the same tab, where it was open (X4).
        if (kept && link.passage && this.active === link.passage && !this.fullscreen && !this.publishing && !this.focusMode) await this.openInspector(kept);
      }
    } catch (error) {report(error);} finally {this.restoring = false;}
    if (!this.project && !this.fullscreen) {
      const previous = recoveryStorage.getItem('kanava-project');
      if (previous) {
        try {await this.openProject(previous, {project: previous}, true, !link && previous === entry ? opening : undefined);}
        catch (error) {if (!(error instanceof ApiError && error.status === 404)) report(error);}
      }
    }
    if (!this.project) this.empty();
    this.depth = (history.state as Visit | null)?.depth ?? 0; this.remember();
    window.setInterval(() => void this.pollProcessing().catch(() => {}), 1500);
    const pending = await pendingDrafts(); if (pending.length) notify(`${pending.length} local draft${pending.length === 1 ? '' : 's'} available for recovery. Open the corresponding passage to review.`);
  }
  /** Every command, once: the palette lists these, the keyboard reaches them, tooltips show their keys. */
  private registerCommands() {
    // The modes work wherever a project is open: from a place, a mode closes it first. The text's own commands need the text on screen.
    const open = () => !!this.project && !!this.edition, modes = open, text = () => open() && !this.fullscreen && !this.glossaryTable && !this.publishing, editor = () => text() && this.view === 'editor';
    const reading = () => text() && this.view === 'reader' && !!this.viewport;
    const passage = () => text() && !!this.active, eid = () => this.edition!.translation_edition_id;
    const tab = (name: InspectorTab) => ({keyboard}: {keyboard: boolean}) => this.openTab(name, this.active!, eid(), '', keyboard);
    const undoable = (redo: boolean) => editor() && undoPassage(eid(), redo) !== null;
    this.commands.add(
      {id: 'palette', title: 'Search', group: 'Search', chords: [{key: 'k', mod: true}], anywhere: true, aliases: ['Search or run a command', 'Command palette', 'Commands', 'Passages, notes, terms and projects'], run: () => this.palette()},
      {id: 'switcher', title: 'Search for a passage or project', group: 'Search', chords: [{key: 'p', mod: true}], anywhere: true, aliases: ['Go to', 'Go to a passage, note, term or project', 'Switch', 'Quick open', 'Open'], run: () => this.switcher()},
      {id: 'history.back', title: 'Back', group: 'Go', chords: [{key: 'BracketLeft', mod: true}], anywhere: true, aliases: ['Previous place', 'Where I was'], run: () => this.back()},
      {id: 'history.forward', title: 'Forward', group: 'Go', chords: [{key: 'BracketRight', mod: true}], anywhere: true, aliases: ['Next place'], run: () => history.forward()},
      {id: 'region.next', title: 'Next region', group: 'Go', chords: [{key: 'F6'}, {key: 'Period', mod: true, alt: true}], anywhere: true, aliases: ['Focus the bar, the text or the inspector'], run: () => this.cycleRegion(1)},
      {id: 'region.previous', title: 'Previous region', group: 'Go', chords: [{key: 'F6', shift: true}, {key: 'Period', mod: true, alt: true, shift: true}], anywhere: true, run: () => this.cycleRegion(-1)},
      {id: 'passage.next', title: 'Next passage', group: 'Go', keys: 'J', when: passage, run: () => this.stepLevel(1)},
      {id: 'passage.previous', title: 'Previous passage', group: 'Go', keys: 'K', when: passage, run: () => this.stepLevel(-1)},
      {id: 'passage.edit', title: 'Edit the passage', group: 'Go', keys: '↵ at passage level', when: () => editor() && !!this.active, run: () => this.editPassage(this.active!)},
      {id: 'unresolved.next', title: 'Next unresolved', group: 'Go', chords: [{key: 'ArrowDown', mod: true, alt: true}], keys: ']', when: text, run: () => this.moveUnresolved(1)},
      {id: 'unresolved.previous', title: 'Previous unresolved', group: 'Go', chords: [{key: 'ArrowUp', mod: true, alt: true}], keys: '[', when: text, run: () => this.moveUnresolved(-1)},
      {id: 'navigate', title: 'Contents', group: 'Go', aliases: ['Outline', 'Headings', 'Navigate passages', 'Minimap', 'Position'], when: () => text() && this.layout.rail !== 'none', run: () => this.openRail()},
      {id: 'finding.next', title: 'Next passage with findings', group: 'Go', aliases: ['Next finding', 'Findings'], when: text, run: () => this.moveFinding(1)},
      {id: 'finding.previous', title: 'Previous passage with findings', group: 'Go', aliases: ['Previous finding', 'Findings'], when: text, run: () => this.moveFinding(-1)},
      // The Ready shortcut can record from a note without leaving its editor.
      {id: 'ready', title: 'Mark Ready or reopen review', group: 'Passage', chords: [{key: 'Enter', mod: true, alt: true}], keys: 'R', aliases: ['Ready'], when: passage,
        run: ({keyboard}) => {
          const advance = !keyboard || !document.activeElement?.matches('.thread-input');
          return this.inspectorMotion.open && this.tab === 'review' && this.shownState()?.ready_draft
            ? this.footerReady(advance) : this.readyFlow.mark(this.active!, advance);
        }},
      {id: 'tab.review', title: 'Review tab', group: 'Passage', keys: 'F', aliases: ['Findings', 'Suggestions'], when: passage, run: tab('review')},
      {id: 'tab.words', title: 'Words tab', group: 'Passage', keys: 'W', aliases: ['Dictionaries', 'Glossary terms', 'Counterpart', 'Translation memory'], when: passage, run: tab('words')},
      {id: 'tab.notes', title: 'New note', group: 'Passage', keys: 'N', aliases: ['Notes', 'Annotations', 'Passage notes', 'Start a new thread', 'Ask the translator'], when: passage, run: () => this.newNote(this.active!, eid())},
      {id: 'tab.history', title: 'History tab', group: 'Passage', keys: 'H', aliases: ['Versions', 'Revisions'], when: passage, run: tab('history')},
      {id: 'research', title: 'Research', group: 'Passage', chords: [{key: 'r', mod: true, alt: true}], aliases: ['Ask AI', 'AI commands', 'Lookup word', 'Find examples'], when: text, run: ({keyboard}) => this.keyboardResearch(keyboard)},
      {id: 'alignment', title: 'Alignment', group: 'Passage', chords: [{key: 'm', mod: true, alt: true}], aliases: ['Relationships', 'Mapping', 'Word links'], when: passage, run: ({keyboard}) => this.toggleTab('words', this.active!, eid(), 'alignment', keyboard)},
      {id: 'relationship.next', title: 'Next link', group: 'Passage', chords: [{key: 'ArrowRight', mod: true, alt: true}], when: () => this.inspectorMotion.open && this.tab === 'words', run: () => this.mappingStep(1)},
      {id: 'relationship.previous', title: 'Previous link', group: 'Passage', chords: [{key: 'ArrowLeft', mod: true, alt: true}], when: () => this.inspectorMotion.open && this.tab === 'words', run: () => this.mappingStep(-1)},
      // Named like the buttons they press (#424); Accept and Decline stay search words.
      {id: 'suggestion.accept', title: 'Use this wording', group: 'Passage', chords: [{key: 'y', mod: true, alt: true}], aliases: ['Accept the suggestion'], when: () => !!this.focusedDecision('accept'), run: () => this.focusedDecision('accept')?.click()},
      {id: 'suggestion.decline', title: 'Keep the current one', group: 'Passage', chords: [{key: 'n', mod: true, alt: true}], aliases: ['Decline the suggestion'], when: () => !!this.focusedDecision('decline'), run: () => this.focusedDecision('decline')?.click()},
      {id: 'tools', title: 'Passage tools', group: 'Passage', chords: [{key: 'p', mod: true, alt: true}], when: () => editor() && !!this.active, run: () => this.focusTools()},
      {id: 'boundaries', title: 'Word boundaries', group: 'Passage', aliases: ['Split words', 'Join words', 'Tokens'], when: () => editor() && !!this.active, run: () => this.editWordBoundaries(this.active!, eid())},
      ...passageStyles.map(([value, label]): Command => ({id: `style.${value}`, title: `Style: ${label}`, group: 'Passage', aliases: ['Passage style', 'Format'], when: () => editor() && !!this.active, run: () => this.setStyle(value)})),
      {id: 'inspector.pin', title: 'Keep the inspector beside the text', group: 'Passage', aliases: ['Pin', 'Unpin', 'Float the inspector over the text', 'Dock the inspector'], when: () => this.inspectorMotion.open && this.layout.crowded, run: () => this.togglePin()},
      {id: 'inspector.close', title: 'Close the inspector', group: 'Passage', keys: 'Esc', when: () => this.inspectorMotion.open, run: () => this.closePanel()},
      {id: 'find', title: 'Find in text', group: 'Search', chords: [{key: 'f', mod: true}], keys: '/', aliases: ['Search passages', 'Filter passages'], when: text, run: () => this.openFind()},
      {id: 'find.project', title: 'Project search', group: 'Search', chords: [{key: 'f', mod: true, shift: true}], anywhere: true, aliases: ['Search the whole project', 'Search entire project', 'Search all editions and notes'], when: open, run: () => this.searchProject()},
      {id: 'find.clear', title: 'Show all passages', group: 'Search', aliases: ['Clear find', 'Clear filter'], when: () => text() && this.searching, run: () => this.clearFind()},
      ...passageFilters.filter(([value]) => value !== 'all').map(([value, label]): Command => ({id: `filter.${value}`, title: `Show only: ${label}`, group: 'Search', aliases: ['Filter'], when: text, run: () => this.applyFind({...this.findState, filter: value})})),
      {id: 'edit.undo', title: 'Undo', group: 'Edit', keys: `${modKey}Z`, when: () => undoable(false), run: () => this.undoEdition()},
      {id: 'edit.redo', title: 'Redo', group: 'Edit', keys: `${modKey}⇧Z`, when: () => undoable(true), run: () => this.undoEdition(true)},
      {id: 'edit.bold', title: 'Bold', group: 'Edit', keys: `${modKey}B`, when: () => this.formattable(), run: () => this.formatSelection('bold')},
      {id: 'edit.italic', title: 'Italic', group: 'Edit', keys: `${modKey}I`, when: () => this.formattable(), run: () => this.formatSelection('italic')},
      {id: 'edit.link', title: 'Link', group: 'Edit', keys: `${modKey}K with a selection`, when: () => this.formattable(), run: () => this.formatSelection('link')},
      {id: 'save', title: 'Save now', group: 'Edit', chords: [{key: 's', mod: true}], anywhere: true, aliases: ['Save drafts and appearance', 'Flush'], run: () => this.saveAction()},
      {id: 'view.editor', title: 'Translate', group: 'View', aliases: ['Editor', 'Edit', 'Translation mode'], when: modes, run: () => this.goToMode('editor')},
      {id: 'view.reader', title: 'Read', group: 'View', aliases: ['Reader', 'Reading mode'], when: modes, run: () => this.goToMode('reader')},
      {id: 'reading.review', title: 'Show review state', group: 'View', aliases: ['Reading', 'Passage state in Read', 'Review state'], when: reading, run: () => this.setReviewShown(!this.reviewShown)},
      ...Object.entries(layouts).map(([value, label]): Command => ({id: `reading.layout.${value}`, title: `Reading layout: ${label}`, group: 'View', aliases: ['Reading', 'Read layout'], when: reading, run: () => this.setReadingLayout(value as keyof typeof layouts)})),
      {id: 'contents.toggle', title: 'Show or hide contents', group: 'View', aliases: ['Hide contents', 'Show contents', 'Collapse contents', 'Sidebar', 'Outline'], when: () => text() && this.layout.rail !== 'none', run: () => this.toggleRail()},
      {id: 'focus', title: 'Focus mode', group: 'View', chords: [{key: 'Period', mod: true}], aliases: ['Hide the bar', 'Distraction free', 'Typewriter', 'Zen'], when: () => this.focusMode || text(), run: () => this.setFocus(!this.focusMode)},
      {id: 'theme.dark', title: 'Theme: Dark', group: 'View', aliases: ['Dark theme', 'Night'], run: () => this.appearance.choose('theme', 'dark')},
      {id: 'theme.daylight', title: 'Theme: Daylight', group: 'View', aliases: ['Daylight theme', 'Light theme', 'Bright room'], run: () => this.appearance.choose('theme', 'daylight')},
      {id: 'theme.system', title: 'Theme: Match the system', group: 'View', aliases: ['System theme', 'Automatic theme'], run: () => this.appearance.choose('theme', 'system')},
      {id: 'text.larger', title: 'Larger text', group: 'Text', chords: [{key: 'Equal', mod: true, alt: true}], aliases: ['Bigger text', 'Font size'], when: () => !!this.appearance.parameters.length, run: () => this.textSize(1)},
      {id: 'text.smaller', title: 'Smaller text', group: 'Text', chords: [{key: 'Minus', mod: true, alt: true}], aliases: ['Font size'], when: () => !!this.appearance.parameters.length, run: () => this.textSize(-1)},
      {id: 'text.default', title: 'Default text size', group: 'Text', chords: [{key: 'Digit0', mod: true, alt: true}], aliases: ['Reset text size'], when: () => !!this.appearance.parameters.length, run: () => this.textSize(0)},
      {id: 'text.looser', title: 'Looser line spacing', group: 'Text', aliases: ['Line height', 'Leading'], when: () => !!this.appearance.parameters.length, run: () => this.lineSpacing(1)},
      {id: 'text.tighter', title: 'Tighter line spacing', group: 'Text', aliases: ['Line height', 'Leading'], when: () => !!this.appearance.parameters.length, run: () => this.lineSpacing(-1)},
      {id: 'text.spacing', title: 'Default line spacing', group: 'Text', aliases: ['Line height', 'Leading'], when: () => !!this.appearance.parameters.length, run: () => this.lineSpacing(0)},
      {id: 'text.wider', title: 'Wider translation measure', group: 'Text', aliases: ['Line length', 'Column width'], when: () => !!this.appearance.parameters.length, run: () => this.measureStep(1)},
      {id: 'text.narrower', title: 'Narrower translation measure', group: 'Text', aliases: ['Line length', 'Column width'], when: () => !!this.appearance.parameters.length, run: () => this.measureStep(-1)},
      {id: 'text.measure', title: 'Default translation measure', group: 'Text', aliases: ['Line length', 'Column width'], when: () => !!this.appearance.parameters.length, run: () => this.measureStep(0)},
      {id: 'settings', title: 'Settings', group: 'Settings', chords: [{key: 'Comma', mod: true, alt: true}], anywhere: true, aliases: ['Preferences', 'Options'], run: () => this.openSettings()},
      {id: 'manage', title: 'Project settings', group: 'Settings', aliases: ['Projects and editions', 'Manage', 'Archive', 'Rename', 'General'], when: () => !!this.settingsProject(), run: () => this.openSettings('general')},
      {id: 'manage.access', title: 'Access', group: 'Settings', aliases: ['Project access', 'Share project', 'Add collaborator', 'Add editor'], when: () => !!hostedAccount && !!this.settingsProject(), run: () => this.openSettings('access')},
      {id: 'manage.processing', title: 'Processing settings', group: 'Settings', aliases: ['Pipeline', 'Processing mode', 'Auto-fix rounds', 'Batch size'], when: () => !!this.settingsProject(), run: () => this.openSettings('processing')},
      {id: 'source', title: 'Sources', group: 'Settings', aliases: ['Source editions', 'Original source'], when: () => !!this.settingsProject(), detail: () => this.project?.source_editions.find(item => item.source_edition_id === this.edition?.source_edition_id)?.name ?? '', run: () => this.openSettings('sources')},
      {id: 'editions', title: 'Editions', group: 'Settings', aliases: ['Translation editions', 'Languages'], when: () => !!this.settingsProject(), run: () => this.openSettings('editions')},
      {id: 'edition.add', title: 'Add edition', group: 'Project', aliases: ['New translation edition'], when: () => open() && !this.project!.project.archived, run: () => this.projectSettingsAt('editions', settings => settings.addEdition())},
      {id: 'language.add', title: 'Add language', group: 'Project', aliases: ['Add target language', 'New target language'], when: () => open() && !this.project!.project.archived, run: () => this.projectSettingsAt('editions', settings => settings.addLanguage())},
      {id: 'models.settings', title: 'Models', group: 'Settings', aliases: ['Model catalog and roles', 'Primary', 'Secondary', 'Tertiary'], run: () => this.openSettings('models')},
      {id: 'ai-review.settings', title: 'AI review', group: 'Settings', aliases: ['AI review settings', 'Gemini API key'], run: () => this.openSettings('ai-review')},
      {id: 'dictionaries', title: 'Dictionaries', group: 'Settings', aliases: ['Padma', 'Dictionary sources'], run: () => this.openSettings('dictionaries')},
      {id: 'backups', title: 'Backups', group: 'Settings', aliases: ['Library backups'], run: () => this.openSettings('backups')},
      {id: 'appearance', title: 'Appearance', group: 'Settings', aliases: ['Typography', 'Colours', 'Fonts'], run: () => this.openSettings('appearance')},
      {id: 'workspace', title: 'Workspace', group: 'Settings', aliases: ['Inspector width', 'Layout'], run: () => this.openSettings('workspace')},
      {id: 'agents.settings', title: 'Agent access', group: 'Settings', aliases: ['Agent credentials', 'Revoke agent access', 'Signed in as'], when: () => !!hostedAccount, run: () => this.openSettings('agents')},
      {id: 'glossary', title: 'Glossary', group: 'Project', aliases: ['Terms', 'Glossary collections'], when: open, run: () => this.openFullscreen('glossary')},
      {id: 'guidelines', title: 'Guidelines', group: 'Project', aliases: ['Translation guidelines', 'Style and voice'], when: open, run: () => this.openFullscreen('guidelines')},
      {id: 'references', title: 'References', group: 'Project', aliases: ['Bibliography', 'Witnesses', 'Project bibliography', 'Project witnesses', 'Sigla'], when: open, run: () => this.openFullscreen('references')},
      {id: 'notes', title: 'Notes', group: 'Project', aliases: ['Project notes', 'All notes', 'Threads', 'Annotations'], when: open, run: () => this.projectNotes()},
      {id: 'processing.history', title: 'Processing', group: 'Project', aliases: ['Processing status', 'What the AI is doing', 'Retry', 'Blocked', 'Processing history', 'Runs', 'Jobs'], when: open, run: () => this.openFullscreen('processing')},
      {id: 'source.edit', title: 'Edit source', group: 'Project', aliases: ['Edit the Tibetan', 'Source draft', 'Split or join passages', 'Resume source draft'], when: () => open() && !this.project!.project.archived, run: () => this.editSource()},
      {id: 'publish', title: 'Publish', group: 'View', aliases: ['Export', 'PDF', 'Publishing mode', 'Publication'], when: modes, run: () => this.goToMode('publish')},
      {id: 'library', title: 'Library', group: 'Library', aliases: ['Projects', 'Texts', 'Open a project', 'Library table', 'Project overview', 'Project status', 'Review backlog'], run: () => this.openLibrary()},
      {id: 'new', title: 'New project', group: 'Library', aliases: ['New translation', 'Import a text', 'Create a project', 'Tibetan text'], run: () => this.newProject('text')},
      {id: 'new.golden', title: 'New project from a Golden Edition', group: 'Library', aliases: ['Prepare a Golden Edition', 'Golden Edition', 'Collate source witnesses'], run: () => this.newProject('golden')},
      {id: 'new.import', title: 'New project from completed work', group: 'Library', aliases: ['Import completed work', 'Import a package', 'Completed work'], run: () => this.newProject('import')},
      {id: 'shortcuts', title: 'Keyboard shortcuts', group: 'Help', chords: [{key: 'Slash', mod: true}], anywhere: true, aliases: ['Keys', 'Help'], run: () => this.openSettings('shortcuts')},
      {id: 'menu', title: 'Application menu', group: 'Help', run: () => this.toggleMenu()},
    );
  }
  /** Search (⌘K, the bar's field): one field over this text's passages, projects, glossary terms, the project's notes and
   * every command that applies now, with a way on to the whole project. ⌘P opens the same Search with places before commands. */
  private palette() {this.search(true);}
  private switcher() {this.search(false);}
  private search(commandsFirst: boolean) {
    if (this.quick.open) {this.quick.close(); return;}
    const project = this.project, edition = this.edition, viewport = this.viewport, projectId = project?.project.project_id;
    const editions = (): Entry[] => project && edition && !this.sourceEditor ? project.editions.filter(e => !e.archived && e.translation_edition_id !== edition.translation_edition_id)
      .map(e => ({id: 'edition:' + e.translation_edition_id, title: `Edition: ${e.name} · ${e.target_language}`, section: 'View', aliases: ['Switch edition', 'Translation edition'], run: () => this.switchEdition(e.translation_edition_id)})) : [];
    const actions = (query: string): Entry[] => {
      const pipeline: Entry[] = project && !project.project.archived ? pipelineStages.map(([stage, title]) => ({
        id: 'pipeline:' + stage, title, section: 'Project pipeline', checked: () => project.pipeline[stage],
        // A switch that starts or stops AI work says what it did and offers to undo it (coherence review W3).
        run: async () => {await this.setPipeline(project, stage); notifyUndo(`${title} ${project.pipeline[stage] ? 'on' : 'off'}.`, () => this.setPipeline(project, stage));},
      })) : [];
      const all: Entry[] = [...pipeline, ...this.commands.available().filter(command => command.id !== 'palette').map(command => ({id: command.id, title: command.title, detail: command.detail?.() || undefined, section: command.group, keys: this.commands.keysOf(command.id), aliases: command.aliases, run: () => this.commands.run(command.id, true)})), ...editions()];
      const order = (entry: Entry) => groups.indexOf(entry.section as Group);
      // With no words, Search lists what applies now and never a switch: Enter on an empty query changes nothing (Q9).
      if (!query) return all.filter(entry => !entry.checked).map((entry, index) => ({entry, index})).sort((a, b) => order(a.entry) - order(b.entry) || a.index - b.index).map(({entry}) => entry);
      // With words, commands come first (they answer at once, so the list below them can fill in without moving them), and only the best few.
      // A command found only by its group's name ranks below every command its own words match.
      return all.map((entry, index) => ({entry, index, rank: score(query, entry.title, ...(entry.aliases ?? [])) * 2 || (score(query, entry.section) ? 1 : 0)})).filter(item => item.rank)
        .sort((a, b) => b.rank - a.rank || a.index - b.index).slice(0, 6).map(({entry}) => ({...entry, section: entry.checked ? entry.section : 'Commands'}));
    };
    const words = (query: string) => !!projectId && !!edition && !this.sourceEditor && Array.from(query).length >= 2 && !/^\d+$/.test(query);
    // This text's passages: by number, or by words in the Tibetan or this edition's translation.
    const passages: Source = async (query, signal) => {
      if (!edition || !viewport || this.sourceEditor) return [];
      // Go to (⌘P) opens on passages: with no words yet, the ones from where you are.
      if (!query) return commandsFirst ? [] : this.nearPassages(viewport).map(id => ({id: 'passage:' + id, title: passageLabel(id), section: 'Passages',
        detail: readText(this.scroll.querySelector(`[data-segment="${id}"] [data-side="target"]`) ?? document.createElement('span')) || undefined, run: () => this.goToPassage(id)}));
      if (/^\d+$/.test(query)) {
        const id = Number(query); if (id < 1 || id > viewport.total) return [];
        return [{id: 'passage:' + id, title: `Passage ${id}`, section: 'Passages', detail: viewport.contains(id) ? undefined : 'Outside the current find: shows all passages', run: () => this.goToPassage(id)}];
      }
      if (!words(query) || !await settled(signal)) return [];
      // Ask for this text's Tibetan and this edition's translation only, so notes and other editions never fill the page (#329).
      const filters: Record<string, string>[] = [{scope: 'source', text_version_id: edition.text_version_id}, {scope: 'target', translation_edition_id: edition.translation_edition_id}];
      const pages = await Promise.all(filters
        .map(filter => api<{entries: ProjectMatch[]}>(`/projects/${projectId}/search?` + new URLSearchParams({query, ...filter}))));
      if (signal.aborted) return [];
      const found: Entry[] = [], seen = new Set<number>();
      for (const match of pages.flatMap(page => page.entries).sort((a, b) => (a.segment_id ?? 0) - (b.segment_id ?? 0))) {
        const here = match.segment_id !== null && (match.kind === 'source' ? match.text_version_id === edition.text_version_id : match.kind === 'target' && match.translation_edition_id === edition.translation_edition_id);
        if (!here || seen.has(match.segment_id!)) continue; seen.add(match.segment_id!);
        found.push({id: 'passage:' + match.segment_id, title: `Passage ${match.segment_id}`, section: 'Passages', detail: excerptLine(match), detailLang: match.kind === 'source' ? 'bo' : undefined, run: () => this.goToPassage(match.segment_id!)});
        if (found.length === 8) break;
      }
      return found;
    };
    // The project's notes, by the words in them.
    const notes: Source = async (query, signal) => {
      if (!words(query) || !await settled(signal)) return [];
      const page = await api<{entries: ProjectMatch[]}>(`/projects/${projectId}/search?` + new URLSearchParams({query, scope: 'annotations', limit: '5'}));
      if (signal.aborted) return [];
      return page.entries.map((match, index) => ({id: `note:${match.annotation_id ?? index}:${match.field ?? ''}:${match.start}`, title: excerptLine(match), detail: matchPlace(match), section: 'Notes', run: () => this.navigateProjectMatch(match)}));
    };
    const terms: Source = async (query, signal) => {
      if (!projectId || !edition || !query || /^\d+$/.test(query) || !await settled(signal)) return [];
      const page = await api<{entries: {kind: string; collection_id: string; collection_name: string; entry_id: string; cells?: string[]; editable: boolean}[]}>(`/projects/${projectId}/glossary/search?` + new URLSearchParams({edition_id: edition.translation_edition_id, query, collection: 'all', offset: '0', limit: '8'}));
      if (signal.aborted) return [];
      // A term Glossary offers only to browse and copy (another project's collection) opens there, never in the table.
      return page.entries.filter(entry => entry.kind === 'glossary').slice(0, 8).map(entry => ({id: 'term:' + entry.entry_id, title: entry.cells?.[0] || 'Unfinished term', titleLang: 'bo', detail: [entry.cells?.[1], entry.collection_name].filter(Boolean).join(' · '), section: 'Glossary terms',
        run: async () => {if (entry.editable) return this.openGlossaryTable(entry.collection_id, entry.entry_id); await this.openPanel('glossary'); await this.glossaryPane?.find(entry.cells?.[0] || query, entry.entry_id);}}));
    };
    // Projects, the same search as the Library's: titles, authors and text. ⌘P lists them before anything is typed.
    const projects: Source = async (query, signal) => {
      if (!query && commandsFirst) return [];
      if (/^\d+$/.test(query) && project || query && !await settled(signal)) return [];
      const page = await api<{entries: {project_id: string; title: string; author?: string | null}[]}>('/library?' + new URLSearchParams({query, offset: '0', limit: query ? '8' : '12'}));
      if (signal.aborted) return [];
      return page.entries.map(item => ({id: 'project:' + item.project_id, title: item.title, titleLang: /[ༀ-࿿]/u.test(item.title) ? 'bo' : undefined, detail: item.author || undefined, section: 'Projects', run: () => this.goToText(item.project_id)}));
    };
    // Every edition, earlier Tibetan text and note, with scopes and paging, in its own place.
    const whole: Source = query => query && project ? [{id: 'search.project', title: `Project search for “${query}”`, section: 'Project search', keys: this.commands.keysOf('find.project'), run: () => this.searchProject(query, 'all')}] : [];
    const switcherProjects: Source = async (query, signal) => {
      try {
        const found = await projects(query, signal);
        return query ? found : [...found, ...actions(query)];
      } catch (error) {
        if (query) throw error;
        if (signal.aborted) return [];
        report(error); return actions(query);
      }
    };
    const places = [passages, projects, terms, notes];
    this.quick.show({label: 'Search', placeholder: commandsFirst ? 'Search passages, projects, terms, notes and commands' : 'Go to a passage by its number or words, or a note, term or project', empty: 'Nothing matches.', sources: commandsFirst ? [actions, ...places, whole] : [passages, switcherProjects, terms, notes, query => query ? actions(query) : [], whole]});
  }
  /** The passages Go to offers before any words: the active one and the next few, or the first few in view. */
  private nearPassages(viewport: TextViewport) {
    const items = viewport.items, from = this.active ?? viewport.visibleRange()?.first ?? items[0]?.segment_id;
    const at = Math.max(0, items.findIndex(item => item.segment_id === from));
    return items.slice(at, at + 6).map(item => item.segment_id);
  }
  private async goToPassage(id: number, level = true) {
    await this.jump(async () => {
      await this.closeGlossaryTable(false); await this.leavePublish(false); await this.closeFullscreen(false);
      if (!this.viewport?.contains(id)) await this.applyFind({...this.findState, query: '', filter: 'all'});
      await this.viewport?.jump(id); await this.activate(id); if (this.view === 'editor' && level) this.passageLevel(id);
    });
  }
  private async goToText(id: string) {await this.jump(() => this.openProject(id));}
  /** A passage a problem in Publish names: Translate, on the edition the publication uses, at that passage (E2). */
  private openProblem(edition: string | null, id: number) {
    return this.jump(async () => {
      const project = this.project?.project.project_id; if (!project) return;
      await this.openBookmark({project, ...edition ? {edition} : {}, view: 'editor'});
      await this.goToPassage(id);
    });
  }
  private async openBookmark(link: ProjectLink, recoverSurface = false, opening?: ReturnType<typeof Workbench.readProject>) {
    if (this.project?.project.project_id !== link.project) {
      try {await this.openProject(link.project, link, recoverSurface, opening);}
      catch (error) {
        if (error instanceof ApiError && error.status === 404) throw new Error('This linked project is unavailable in the current library.');
        throw error;
      }
    } else {
      if (this.project.project.archived) throw new Error('This linked project is unavailable in the current library.');
      if (link.edition && !this.project.editions.some(edition => edition.translation_edition_id === link.edition && edition.project_id === link.project && !edition.archived)) throw new Error('This linked edition is unavailable in the requested project.');
      await this.flush(); await this.closeGlossaryTable(false); await this.closeFullscreen(false);
      if (link.edition) await this.switchEdition(link.edition);
      if (link.view === 'publish') await this.publish();
      else if (link.view && (this.publishing || link.view !== this.view)) await this.switchView(link.view);
    }
    // Then the passage the link names, and the places over the text.
    if (this.project?.project.project_id !== link.project || !this.edition) return;
    const passage = link.passage, viewport = this.viewport;
    if (passage && viewport && !this.publishing) {
      if (!viewport.contains(passage) && this.searching) await this.clearFind();
      if (this.viewport === viewport && viewport.contains(passage)) {await viewport.jump(passage); await this.activate(passage);}
    }
    const place = link.place as View | undefined, child = link.child as View | undefined;
    if (place && views.includes(place)) await this.applySurface({place, ...(link.section ? {section: link.section} : {}), ...(child && views.includes(child) ? {child} : {}), ...(link.of ? {of: link.of} : {})});
  }
  /** Whether a history entry shows the same text as now, in the same mode and passage: only its places can differ. */
  private sameText(place: Place) {
    const now = this.place();
    return !!now && now.project === place.project && now.edition === place.edition && now.view === place.view && now.segment === place.segment;
  }
  private async switchEdition(id: string) {
    const project = this.project, next = project?.editions.find(e => e.translation_edition_id === id && !e.archived); if (!project || !next || this.edition?.translation_edition_id === id) return;
    await this.jump(async () => {await this.flush(); if (this.project !== project) return; this.edition = next; this.active = null; this.activeState = null; this.editingSelection = null; this.publication?.follow(project, next); this.rememberView(); this.renderHeader(); if (this.inspectorMotion.open) await this.renderPanel(); await this.loadRows(); await this.refreshEditionPlaces();});
  }

  // Back and forward: each jump leaves an entry in the window's history for where you were, and so does opening a place.
  private place(): Place | null {
    if (!this.project || !this.edition) return null;
    return {project: this.project.project.project_id, edition: this.edition.translation_edition_id, view: this.publishing ? 'publish' : this.view, segment: this.active, position: this.viewport?.location() ?? null, surface: this.surface()};
  }
  /** The places on screen, for the URL and history: the first place, its section and the child opened from it. */
  private surface(): Surface | null {
    const top = this.fullscreen; if (!top || top.name === 'golden') return null;
    const root = top.parent ?? top, child = top.parent ? top : null;
    // Settings is never its own child: a section and another project belong to whichever of the two is Settings.
    const settings = root.name === 'settings' ? root : child?.name === 'settings' ? child : null, section = root.section ?? child?.section;
    const of = settings?.project && settings.project !== this.project?.project.project_id ? settings.project : undefined;
    return {place: root.name, ...(section ? {section} : {}), ...(child ? {child: child.name} : {}), ...(of ? {of} : {})};
  }
  private remember(push = false) {
    const golden = this.fullscreen?.parent ?? this.fullscreen;
    if (golden?.name === 'golden' && golden.project) {
      if (push) this.depth++;
      history[push ? 'pushState' : 'replaceState']({depth: this.depth}, '', projectURL({project: golden.project}));
      return;
    }
    const place = this.place();
    if (!place) {if (!this.project) history.replaceState(null, '', projectURL(null)); return;}
    if (push) this.depth++;
    history[push ? 'pushState' : 'replaceState']({kanava: place, depth: this.depth} satisfies Visit, '', projectURL({...place, ...place.surface, passage: place.segment}));
  }
  /** Scrolling and activation keep the current entry up to date, so Back returns to where you actually were. */
  private scheduleRemember() {if (this.jumping || this.restoring) return; clearTimeout(this.historyTimer); this.historyTimer = window.setTimeout(() => {if (!this.jumping && !this.restoring) this.remember();}, 400);}
  private beforeJump() {if (this.jumping || this.restoring) return false; clearTimeout(this.historyTimer); this.remember(); this.departure = this.place(); this.jumping = true; return true;}
  /** A jump that went somewhere adds an entry; one that stayed in place does not. */
  private afterJump() {
    if (!this.jumping) return; this.jumping = false; const from = this.departure, to = this.place(); this.departure = null;
    if (this.fullscreen?.name === 'golden' && this.fullscreen.project) {
      this.remember(!!from && from.project !== this.fullscreen.project);
      return;
    }
    // Leaving a place is going somewhere too: Back returns to it.
    const same = !!from && !!to && from.project === to.project && from.edition === to.edition && from.view === to.view && from.segment === to.segment && from.position?.segment_id === to.position?.segment_id;
    if (to) this.remember(!!from && !(same && JSON.stringify(from.surface ?? null) === JSON.stringify(to.surface ?? null)));
  }
  private async jump<T>(go: () => Promise<T>) {const own = this.beforeJump(); try {return await go();} finally {if (own) this.afterJump();}}
  private back() {if (this.depth > 0) history.back(); else notify('No earlier place to go back to.');}
  private async restorePlace(visit: Visit | null) {
    this.depth = visit?.depth ?? 0; const place = visit?.kanava; if (!place) return;
    this.restoring = true; clearTimeout(this.historyTimer);
    const level = document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row');
    try {
      await this.flush(); await this.closeGlossaryTable(false); await this.closeFullscreen(false);
      if (this.project?.project.project_id !== place.project) await this.openProject(place.project, {project: place.project});
      const edition = this.project?.editions.find(item => item.translation_edition_id === place.edition && !item.archived);
      if (!edition) throw new Error('This history entry’s edition is unavailable in the requested project.');
      await this.switchEdition(edition.translation_edition_id);
      // A Publish entry keeps the text's own mode and place under it.
      const publish = place.view === 'publish';
      if (!publish && (this.publishing || place.view !== this.view)) await this.switchView(place.view);
      // A place outside the current find is shown by showing every passage again.
      const target = place.position?.segment_id ?? place.segment;
      if (target && this.viewport && !this.viewport.contains(target) && this.searching) await this.clearFind();
      const viewport = this.viewport;
      if (viewport && place.position && viewport.contains(place.position.segment_id)) await viewport.jump(place.position.segment_id, place.position);
      else if (viewport && place.segment && viewport.contains(place.segment)) await viewport.jump(place.segment);
      if (viewport && place.segment && viewport.contains(place.segment)) {await this.activate(place.segment); if (level && this.view === 'editor' && !publish) this.passageLevel(place.segment, false);}
      if (publish) await this.publish();
      await this.applySurface(place.surface ?? null);
    } finally {this.restoring = false;}
  }

  // Regions: F6 (or ⌘⌥.) moves between the bar, the toolbar, the text or a full-screen view, and the inspector.
  private regions() {
    const list = [this.appbar]; if (this.glossaryTable) return [...list, this.glossaryTable.root];
    if (this.fullscreen) list.push(this.fullscreen.root); else if (this.publishing && this.publication) list.push(this.publication.root); else {if (this.top.childElementCount) list.push(this.top); if (this.layout.rail !== 'none' && this.rail.node.checkVisibility()) list.push(this.rail.node); list.push(this.scroll);}
    if (this.inspectorMotion.open) list.push(this.inspector); return list;
  }
  private cycleRegion(direction: number) {
    const list = this.regions(), at = list.findIndex(region => region.contains(document.activeElement));
    this.enterRegion(at < 0 ? this.fullscreen?.root ?? (this.publishing ? this.publication?.root : undefined) ?? this.scroll : list[(at + direction + list.length) % list.length]);
  }
  private enterRegion(region: HTMLElement) {
    // The inspector is entered at its selected tab, unless focus was last on something inside the tab.
    const last = this.regionFocus.get(region);
    if (last?.isConnected && region.contains(last) && last.checkVisibility() && !last.closest('[inert]') && !last.matches('[role=tab]')) {
      if (!last.matches('.pair-row')) {last.focus({preventScroll: true}); return;}
      if (this.passageLevel(Number(last.dataset.segment))) return;
    }
    if (region === this.scroll) {const id = this.active ?? this.viewport?.segmentId; if (id && this.passageLevel(id)) return;}
    if (region === this.inspector) {this.tabs.get(this.tab)?.focus({preventScroll: true}); return;}
    const first = [...region.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]')].find(node => node.checkVisibility() && !node.closest('[inert]'));
    (first ?? region).focus({preventScroll: true});
  }

  // Passage level (navigation mode): Esc from the text focuses the passage itself, where single keys act on it.
  private passageKey(event: KeyboardEvent) {
    const row = event.target instanceof HTMLElement && event.target.matches('.pair-row') ? event.target : null;
    if (!row || !this.edition || event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.metaKey || event.ctrlKey || event.altKey) return;
    const id = Number(row.dataset.segment), eid = this.edition.translation_edition_id, key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const actions: Record<string, () => unknown> = {
      j: () => this.stepLevel(1), ArrowDown: () => this.stepLevel(1), k: () => this.stepLevel(-1), ArrowUp: () => this.stepLevel(-1), Enter: () => this.editPassage(id),
      r: () => this.readyFlow.mark(id), f: () => this.openTab('review', id, eid, '', false), w: () => this.openTab('words', id, eid, '', false), n: () => this.newNote(id, eid), h: () => this.openTab('history', id, eid, '', false),
      '/': () => this.openFind(), ']': () => this.moveUnresolved(1, true), '[': () => this.moveUnresolved(-1, true),
    };
    const action = actions[key]; if (!action) return;
    event.preventDefault(); event.stopPropagation(); if (event.repeat && !['j', 'k', 'ArrowDown', 'ArrowUp'].includes(key)) return;
    void Promise.resolve(action()).catch(report);
  }
  private async stepLevel(direction: number) {
    const focused = document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row') ? Number(document.activeElement.dataset.segment) : null, current = focused ?? this.active;
    const next = current ? this.viewport?.neighbour(current, direction) : undefined; if (!next || !this.viewport) return;
    await this.sessions.get(current!)?.flush();
    if (!this.scroll.querySelector(`.pair-row[data-segment="${next}"]`)) await this.viewport.jump(next);
    this.passageLevel(next); await this.activate(next);
  }
  /** Focuses a passage at passage level, keeping it in view. */
  private passageLevel(id: number, reveal = true) {
    const row = this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${id}"]`); if (!row) return false;
    row.tabIndex = -1; row.focus({preventScroll: true}); if (!reveal || this.focusMode) return true;
    const bounds = this.scroll.getBoundingClientRect(), box = row.getBoundingClientRect();
    if (box.top < bounds.top || box.bottom > bounds.bottom) row.scrollIntoView({block: box.height > bounds.height ? 'start' : 'nearest'});
    return true;
  }
  private editPassage(id: number) {
    const node = this.sessions.get(id)?.node; if (!node) return;
    node.focus({preventScroll: true}); const end = Array.from(readText(node)).length; restoreSelection(node, {start: end, end, text: ''});
  }

  // Find (⌘F): the find bar holds the words, the scope and the passage filter, with counts.
  private get searching() {return !!this.searchQuery || this.passageFilter !== 'all';}
  private get findState(): Find {return {query: this.searchQuery, scope: this.searchScope, filter: this.passageFilter};}
  private renderFind() {
    const trigger = this.top.querySelector<HTMLElement>('[data-command="find"]');
    if (!this.project || !this.edition || this.sourceEditor || !(this.findOpen || this.searching)) {this.findBar?.node.remove(); trigger?.setAttribute('aria-expanded', 'false'); return;}
    if (!this.findBar) this.findBar = new FindBar(this.findState, next => void this.applyFind(next).catch(report), () => void this.closeFind().catch(report), (query, scope) => void this.searchProject(query, scope).catch(report), this.commands.shortcut('find.project'), direction => void this.stepFind(direction).catch(report));
    else this.findBar.set(this.findState);
    if (this.findBar.node.parentElement !== this.top) this.top.append(this.findBar.node);
    if (this.viewport) this.findBar.counts(this.viewport.counts);
    this.markFind();
    trigger?.setAttribute('aria-expanded', 'true');
  }
  /** Find's marks and its place among them (coherence review W2): every occurrence in the passages on screen is marked, and
   * Enter steps through them in reading order, the Tibetan's before the translation's in each passage. */
  private findAt = 0;
  private findTotal() {return (this.viewport?.items ?? []).reduce((sum, item) => sum + (item.matches ?? 0), 0);}
  private markFind() {
    const total = this.findTotal(); if (this.findAt > total) this.findAt = 0;
    markFinds(this.scroll, this.searchQuery, this.searchScope); if (!this.searchQuery) markCurrent(null);
    this.findBar?.matches(this.findAt, total);
  }
  private async stepFind(direction: number) {
    const viewport = this.viewport, total = this.findTotal(); if (!viewport || !total) return;
    this.findAt = (((this.findAt ? this.findAt - 1 + direction : direction > 0 ? 0 : total - 1) % total) + total) % total + 1;
    let left = this.findAt - 1;
    const item = viewport.items.find(entry => {const here = entry.matches ?? 0; if (left < here) return true; left -= here; return false;}); if (!item) return;
    if (!this.scroll.querySelector(`[data-segment="${item.segment_id}"]`)) await viewport.jump(item.segment_id);
    const row = this.scroll.querySelector(`[data-segment="${item.segment_id}"]`), range = row ? findRanges(row, this.searchQuery, this.searchScope)[left] ?? null : null;
    markCurrent(range); this.markFind();
    if (range) {const box = range.getBoundingClientRect(), view = this.scroll.getBoundingClientRect(); if (box.top < view.top + 48 || box.bottom > view.bottom - 48) this.scroll.scrollBy({top: box.top - view.top - view.height / 3});}
  }
  private openFind() {this.findOpen = true; this.renderFind(); this.findBar?.focus();}
  private async closeFind() {
    const searching = this.searching; this.findOpen = false; this.findBar?.node.remove(); this.findBar = null;
    if (searching) await this.applyFind({...this.findState, query: '', filter: 'all'}); else this.renderFind();
    if (this.active && this.view === 'editor') this.passageLevel(this.active); else this.enterRegion(this.scroll);
  }
  private async applyFind(next: Find) {
    this.readyViewComplete = null;
    if (next.query !== this.searchQuery || next.scope !== this.searchScope) {this.findAt = 0; markCurrent(null);}
    this.searchQuery = next.query; this.searchScope = next.scope; this.passageFilter = next.filter; this.rememberView();
    this.active = null; this.activeState = null; if (this.inspectorMotion.open) await this.renderPanel(); await this.loadRows(); this.renderFind();
  }
  private async clearFind() {this.findOpen = false; await this.applyFind({...this.findState, query: '', filter: 'all'});}
  /** Search the whole project (⌘⇧F) opens its place with the words given, else the words being found in the text, else the last search. */
  private async searchProject(query?: string, scope?: string) {
    if (!this.project || !this.edition || this.sourceEditor) return;
    const find = !!this.searchQuery && query === undefined;
    this.projectQuery = {query: query ?? (find ? this.searchQuery : this.projectQuery.query), scope: scope ?? (find ? this.searchScope : this.projectQuery.scope)};
    if (this.fullscreen?.name === 'search' && this.projectSearch) {await this.projectSearch.show(this.projectQuery).catch(() => {}); return;}
    await this.openFullscreen('search');
  }
  private async searchPlace(body: HTMLElement, view: PlaceView) {
    const search = new ProjectSearch(this.project!.project.project_id, this.projectQuery, match => this.navigateProjectMatch(match), state => {this.projectQuery = state;});
    this.projectSearch = search; view.dispose = () => {search.dispose(); if (this.projectSearch === search) this.projectSearch = null;};
    await search.mount(body).catch(() => {});
  }
  /** No passage matches: say so, confirm the good news when a filter is empty, and offer the way back. */
  private emptyState(total: number, counts: Record<string, number>) {
    const box = el('div', 'empty-state'), query = this.searchQuery, filter = this.passageFilter, actions = el('div', 'panel-actions');
    const where = ({source: 'the Tibetan', target: 'the translation', annotations: 'notes'} as Record<string, string>)[this.searchScope] ?? 'the Tibetan, the translation and notes', matching = (counts.not_ready ?? 0) + (counts.ready ?? 0);
    const good: Record<string, [string, string]> = {
      untranslated: ['Every passage has a translation.', `None of the ${total} passages is waiting for one.`], draft: ['No drafts.', 'Every translation is an accepted revision.'],
      alignment: ['No passages need alignment.', `All ${total} are aligned.`], ai_findings: ['No findings.', ''],
      policy_updates: ['No changed instructions.', 'Every passage was translated and approved under the current glossary, guidelines and dictionaries.'],
      not_ready: ['Every passage is Ready.', `All ${total} are marked Ready.`], ready: ['No passage is Ready yet.', 'Mark one Ready from its Review tab, or with R at passage level.'],
    };
    let title: string, detail: string;
    if (!query) [title, detail] = good[filter] ?? ['No passages match.', ''];
    else if (!matching) [title, detail] = [`No passage contains “${query}”.`, `Searched ${where}: English in any case, Tibetan exactly, tsheg included.`];
    else [title, detail] = [good[filter]?.[0] ?? 'No passages match.', `Among the ${matching} ${matching === 1 ? 'passage' : 'passages'} that contain “${query}”.`];
    actions.append(button('Show all passages', () => this.clearFind(), 'primary'));
    if (query && matching && filter !== 'all') actions.append(button(`Show the ${matching} with “${query}”`, () => this.applyFind({...this.findState, filter: 'all'}), 'quiet'));
    else if (query) actions.append(button('Project search', () => this.searchProject(), 'quiet'));
    box.setAttribute('role', 'status'); box.append(el('p', 'empty-title', title), el('p', 'muted', detail), actions); return box;
  }

  // Formatting, text size and small helpers for commands.
  private formattable() {return this.view === 'editor' && !this.sourceEditor && !!this.editingSelection && this.editingSelection.range.start !== this.editingSelection.range.end;}
  private updateBubble() {
    const selection = getSelection(), anchor = selection?.anchorNode instanceof HTMLElement ? selection.anchorNode : selection?.anchorNode?.parentElement;
    const node = anchor?.closest<HTMLElement>('.target-text[contenteditable="true"]');
    // A selection in a passage's Tibetan offers a note; one in its translation offers formatting too.
    const source = !node ? anchor?.closest<HTMLElement>('.segment-row [data-side="source"]') : null;
    if (!selection || selection.isCollapsed || !selection.rangeCount || this.view !== 'editor' || !!this.sourceEditor || [...this.sessions.values()].some(session => session.composing)
      || (node ? document.activeElement !== node || !node.contains(selection.focusNode) : !source || !this.scroll.contains(source) || !source.contains(selection.focusNode))) {this.bubble.hide(); return;}
    const rect = selection.getRangeAt(0).getBoundingClientRect(), bounds = this.scroll.getBoundingClientRect();
    if (!rect.width || rect.bottom < bounds.top || rect.top > bounds.bottom) {this.bubble.hide(); return;}
    this.bubble.show(rect, !!node);
  }
  /** Everyday adjustments act on the text at once, at the layer each value comes from, and say what they did. */
  private step(keys: readonly (readonly [string, number])[], direction: number) {
    for (const [key, step] of keys) {
      const parameter = this.appearance.parameters.find(item => item.key === key); if (!parameter) continue;
      this.appearance.adjust(key, direction ? Math.round((Number(this.appearance.current(key)) + step * direction) * 100) / 100 : Number(parameter.default));
    }
  }
  private textSize(direction: number) {this.step([['bo-size', 2], ['target-size', 1], ['phonetic-size', 1]], direction); this.showHud(`Text · Tibetan ${this.appearance.current('bo-size')} px · translation ${this.appearance.current('target-size')} px`);}
  private lineSpacing(direction: number) {this.step([['bo-leading', .05], ['target-leading', .05], ['phonetic-leading', .05]], direction); this.showHud(`Line spacing · Tibetan ${this.appearance.current('bo-leading')} · translation ${this.appearance.current('target-leading')}`);}
  private measureStep(direction: number) {this.step([['target-width', 40]], direction); this.showHud(`Translation measure · ${this.appearance.current('target-width')} px`);}
  // Focus mode (stage 6, ⌘.): the bar and the rail step aside, the inspector closes and the text keeps the window.
  // The active passage is held on one line, about two fifths down, and the other passages are dimmed; in the
  // Reader the passage on that line is the held one. The window's top edge brings the bar back, as does a save
  // that needs attention, and Esc leaves once nothing else is open to close.
  private focusLine() { return Math.round(this.scroll.clientHeight * .38); }
  private async setFocus(on: boolean) {
    if (on === this.focusMode) return;
    if (on) await this.closePanel(false);
    const apply = () => {this.focusMode = on; this.root.toggleAttribute('data-focus', on); this.layout.focus = on; this.rail.open(false); this.layout.update();};
    if (this.viewport) this.viewport.relayout(apply); else apply();
    try { if (on) sessionStorage.setItem('kanava-focus', 'on'); else sessionStorage.removeItem('kanava-focus'); } catch { /* Focus mode lasts for this page. */ }
    this.syncChecks();
    if (!on) {this.scroll.querySelectorAll('[data-held]').forEach(node => node.removeAttribute('data-held')); return;}
    this.showHud(`Focus mode · Esc or ${this.commands.shortcut('focus')} to leave`); this.holdFocus();
  }
  /** Holds the active passage on the focus line, or makes the passage on that line the active one. */
  private holdFocus() {
    const viewport = this.viewport; if (!viewport) return;
    if (this.view === 'reader') {this.markHeld(); return;}
    const id = this.active && viewport.contains(this.active) ? this.active : viewport.heldAt(this.focusLine()) ?? viewport.mountedIds()[0];
    if (id === this.active) void viewport.hold(id, this.focusLine()); else if (id) void this.activate(id).catch(report);
  }
  private markHeld() {
    if (!this.focusMode || this.view !== 'reader' || !this.viewport) return;
    const id = String(this.viewport.heldAt(this.focusLine()));
    for (const node of this.scroll.querySelectorAll<HTMLElement>('.reading-unit')) node.toggleAttribute('data-held', node.dataset.segment === id);
  }
  private theme() { return String(this.appearance.parameters.length ? this.appearance.current('theme') : 'dark'); }
  /** Read's layout and review state, from the bar's Reading control. */
  private readingButton: HTMLButtonElement | null = null; private readingPanel: FloatingPanel | null = null;
  private readingMenu(trigger: HTMLButtonElement) {
    if (this.readingPanel?.trigger === trigger && this.readingPanel.open) {void this.readingPanel.set(false, true); return;}
    this.readingPanel?.dispose(); const menu = this.readingPanel = new FloatingPanel(trigger, 'Reading', true); menu.body.classList.add('app-menu');
    for (const [value, label] of Object.entries(layouts)) {
      const item = button(label, async () => {await menu.set(false, true); this.setReadingLayout(value as keyof typeof layouts);}, 'quiet');
      item.setAttribute('role', 'menuitemradio'); item.setAttribute('aria-checked', String(this.viewport?.readingLayout === value)); menu.body.append(item);
    }
    const review = button('Show review state', async () => {await menu.set(false, true); this.setReviewShown(!this.reviewShown);}, 'quiet');
    review.setAttribute('role', 'menuitemcheckbox'); review.setAttribute('aria-checked', String(this.reviewShown)); menu.body.append(el('div', 'menu-rule'), review);
    void menu.set(true, true);
  }
  private syncChecks() {
    if (this.readingButton) this.readingButton.textContent = layouts[this.viewport?.readingLayout ?? 'target_source'] ?? 'Reading';
    for (const [item, checked] of this.menuChecks) item.setAttribute('aria-checked', String(checked()));
    for (const [item, enabled] of this.menuEnabled) {const on = enabled(); item.setAttribute('aria-disabled', String(!on)); item.dataset.tooltip = on ? '' : item.dataset.command === 'manage' ? 'Open a project first' : 'Open a project with an edition first'; if (on) delete item.dataset.tooltip;}
  }
  private hudTimer = 0;
  private showHud(text: string) {this.hud.textContent = text; this.hud.dataset.shown = 'true'; clearTimeout(this.hudTimer); this.hudTimer = window.setTimeout(() => delete this.hud.dataset.shown, 1400);}
  /** The focused suggestion's button for a decision, found by what it decides (data-decision), never by its label
   * (#424). Inside a point, a suggestion is declined by keeping the wording, from the point's foot. */
  private focusedDecision(decision: 'accept' | 'decline') {
    const card = document.activeElement instanceof HTMLElement ? document.activeElement.closest('.suggestion, .conv-proposal') : null;
    const selector = `button[data-decision="${decision}"]`;
    const control = card?.querySelector<HTMLButtonElement>(selector) ?? (decision === 'decline' && card?.classList.contains('conv-proposal')
      ? [...card.closest('.conv-thread')?.querySelectorAll<HTMLButtonElement>(selector) ?? []].find(node => !node.closest('.conv-proposal')) : undefined);
    return control && !control.disabled && !control.closest('[hidden], [inert]') ? control : null;
  }
  private async setStyle(value: string) {
    const id = this.active, eid = this.edition?.translation_edition_id, row = id ? this.sessions.get(id)?.row : undefined, control = id ? this.scroll.querySelector<HTMLButtonElement>(`.pair-row[data-segment="${id}"] .style-action`) : null;
    if (id && eid && row && control) await this.changeFormatting(value, control, row, eid);
  }
  /** Publish, the mode beside Translate and Read: its view takes the text area, over the rail and the inspector, and
   * keeps its setup, preview and exports while you work in the other modes. The text stays where it was under it. */
  private async publish() {
    if (!this.project || !this.edition || this.sourceEditor) return;
    await this.closeGlossaryTable(false); await this.closeFullscreen(false);
    const project = this.project, edition = this.edition; if (!project || !edition) return;
    if (this.publication && this.publication.projectId !== project.project.project_id) this.closePublish();
    const view = this.publication ??= new Publications(project, edition, () => this.flush(true), this.appearance, (on, id) => this.openProblem(on, id));
    if (!view.root.isConnected) this.body.append(view.root);
    if (!this.publishing) {
      this.appearance.retainCaret(); this.publishInspector = this.inspectorMotion.open;
      if (this.inspectorMotion.open) void this.inspectorMotion.set(false);
      this.bubble.hide(); this.publishing = true; this.renderHeader();
      if (!this.restoring && !this.jumping) this.remember();
    }
    await this.syncPublish();
    if (this.publishing && !this.appbar.contains(document.activeElement) && !view.root.contains(document.activeElement)) view.root.focus({preventScroll: true});
  }
  /** Shows Publish while it is the mode and no place covers it. The text stays out of reach under Publish or a place over
   * it; the rail and the inspector only under Publish itself, so a place over Publish has the rail beside it as anywhere. */
  private async syncPublish() {
    const view = this.publication, shown = this.publishing && !this.fullscreen && !this.glossaryTable;
    for (const node of [this.rail.node, this.inspectorMotion.shell]) {node.inert = shown; if (shown) node.setAttribute('aria-hidden', 'true'); else node.removeAttribute('aria-hidden');}
    if (this.publishing) {this.top.inert = this.scroll.inert = true; this.top.setAttribute('aria-hidden', 'true'); this.scroll.setAttribute('aria-hidden', 'true');}
    else if (!this.fullscreen && !this.glossaryTable) {this.top.inert = this.scroll.inert = false; this.top.removeAttribute('aria-hidden'); this.scroll.removeAttribute('aria-hidden');}
    if (!view) return;
    if (shown) await view.show(); else view.hide();
  }
  /** Leaves Publish for the text's own mode. With restore, the text takes back its caret and the inspector that was open. */
  private async leavePublish(restore = true) {
    if (!this.publishing) return;
    const focused = !!this.publication?.root.contains(document.activeElement);
    this.publishing = false; await this.syncPublish(); this.renderHeader();
    const inspector = this.publishInspector; this.publishInspector = false;
    if (!restore) return;
    if (!this.appearance.restoreCaret() && focused) this.appbar.querySelector<HTMLElement>(`[data-command="${this.view === 'reader' ? 'view.reader' : 'view.editor'}"]`)?.focus({preventScroll: true});
    if (inspector && this.active) {await this.inspectorMotion.set(true); await this.renderPanel(); this.syncPairControls();}
  }
  /** The project closed: its Publish view goes with it. Exports it started keep running and show when it opens again. */
  private closePublish() {
    this.publication?.dispose(); this.publication = null;
    if (this.publishing) {this.publishing = false; this.publishInspector = false; void this.syncPublish();}
  }
  /** The AI review model's sign-in or API key, in Settings. The key is never shown again once saved. */
  private async aiReviewPanel(container: HTMLElement) {
    const settings = await api<{model: string; configured: boolean; transport?: 'antigravity' | 'cli' | 'claude'}>('/settings/ai-review');
    // What the section holds, said as every other section does (#428).
    container.append(el('p', 'muted settings-lead', 'The model that reviews translations, and how Kanava reaches it.'));
    if (settings.transport === 'claude') {
      container.append(el('p', '', settings.model + (settings.configured ? ' · Claude Code' : ' · Sign in to Claude Code on the Kanava host.')));
      return;
    }
    if (settings.transport === 'cli') {container.append(el('p', '', settings.model + ' · Codex')); return;}
    if (settings.transport === 'antigravity') {
      container.append(el('p', '', settings.model), el('p', 'muted', 'Kanava uses the managed Google sign-in through Antigravity.'));
      return undefined;
    }
    const state = el('p', '', settings.configured ? settings.model + ' · API key configured' : settings.model + ' · API key required');
    const key = input('', settings.configured ? 'Enter a new key to replace the saved key' : 'Enter a Gemini API key');
    key.type = 'password'; key.autocomplete = 'off'; key.spellcheck = false;
    const save = button('Save API key', async () => {
      save.disabled = true;
      try {
        await api('/settings/ai-review', 'PUT', {api_key: key.value.trim()});
        key.value = ''; key.placeholder = 'Enter a new key to replace the saved key'; state.textContent = settings.model + ' · API key configured'; notify('Gemini API key saved.');
      } finally {save.disabled = !key.value.trim();}
    }, 'primary');
    save.disabled = true; key.oninput = () => {save.disabled = !key.value.trim();};
    key.onkeydown = event => {if (event.key === 'Enter' && !save.disabled) save.click();};
    container.append(state, field('Gemini API key', key), actionBar(save));
    return () => {key.value = '';};
  }
  private async flush(includeAppearance = false) { await flushThreadInput(); await this.glossaryTable?.flush(); await flushPhonetics(); await flushWorkspace(); await flushPolicies(); await this.sourceEditor?.flush(); await this.viewport?.flush(); await Promise.all([...this.sessions.values()].map(s => s.flush()).concat(includeAppearance ? [this.appearance.save()] : [])); if ([...this.sessions.values()].some(s => s.conflicted)) throw new Error('Passage changed elsewhere. Draft stored in this browser.'); }
  private async reloadLibrary() {this.projects=await api<Project[]>('/projects');}
  /** The Library: its view over the open project, or the home page when none is open. */
  private async openLibrary() {
    if (this.project) {await this.openFullscreen('library'); return;}
    if (this.fullscreen) await this.closeFullscreen();
    if (this.libraryBrowser) this.libraryBrowser.focus();
    else this.scroll.querySelector<HTMLElement>('.library-home')?.focus({preventScroll: true});
  }
  /** Opens a project chosen in the Library; choosing the project already open closes the Library, as Close does. */
  private async openFromLibrary(id: string, reopen = false) {
    if (reopen || id !== this.project?.project.project_id) await this.goToText(id);
    if (this.fullscreen?.name === 'library') await this.closePlace();
  }
  /** The Library: one ledger of every project, at home and over an open text (one view, 5 Dec 2026). */
  private async libraryPlace(body: HTMLElement, actions: HTMLElement) {
    // The List/Table choice is gone; forget the layout an earlier version remembered.
    try {recoveryStorage.removeItem('kanava-library-layout');} catch { /* Nothing to forget. */ }
    this.libraryBrowser?.dispose();
    const content = el('div', 'library-ledger-place'); body.replaceChildren(content); body.dataset.layout = 'ledger';
    // The ledger takes the Library's own measure, wide enough for its columns; the header follows (places.css).
    const frame = body.closest<HTMLElement>('.fullscreen-view, .library-home'); if (frame) frame.dataset.width = 'ledger';
    // New project is the Library's own action: a Tibetan text, a Golden Edition or completed work.
    const create = this.commands.bind(button('New project', () => this.newProject('text'), 'primary library-new-project'), 'new');
    actions.prepend(create);
    const browser = new LibraryBrowser(content, this.project?.project.project_id ?? null, this.libraryHost((id, reopen) => this.project ? this.openFromLibrary(id, reopen) : this.goToText(id))); this.libraryBrowser = browser;
    await browser.mount(); if (body.isConnected && !body.closest('[inert]') && this.libraryBrowser === browser) browser.focus();
  }
  /** The bar marks the mode in use, unless a place covers the text: then the place's header says where you are, and a
   * mode closes it (weak spots E4). */
  private syncModes() {
    for (const control of this.appbar.querySelectorAll<HTMLElement>('.bar-mode')) {
      const mode = control.dataset.mode, current = !this.fullscreen && (mode === 'publish' ? this.publishing : !this.publishing && this.view === mode);
      if (current) control.setAttribute('aria-current', 'page'); else control.removeAttribute('aria-current');
    }
  }
  private syncToolbar() {
    const eid=this.edition?.translation_edition_id;
    const selection=this.editingSelection,session=selection?this.sessions.get(selection.id):null;
    const exact=!!selection&&selection.eid===eid&&!!session&&session.node.isConnected&&!session.conflicted&&readText(session.node)===selection.text;
    if(!exact)this.bubble.hide();
    // The menu marks the place that is open: the Library home counts as the Library, and Settings at a project section as Project settings.
    const top=this.fullscreen,here:string|null=top?.name==='settings'?(projectParts[top.section as SettingsSection]?'settings:project':'settings:other'):top?.name??(this.project?null:'library');
    for(const control of this.menu?.body.querySelectorAll<HTMLElement>('[data-panel]')??[])control.setAttribute('aria-current',String(here===control.dataset.panel));
    this.syncModes();
  }
  private formatSelection(command:'bold'|'italic'|'link') {
    const selection=this.editingSelection;if(!selection||selection.eid!==this.edition?.translation_edition_id||this.view!=='editor')return;
    const session=this.sessions.get(selection.id);if(!session||session.composing||session.conflicted||readText(session.node)!==selection.text)return;
    this.active=selection.id;session.node.focus({preventScroll:true});restoreSelection(session.node,selection.range);
    if(command==='link')this.linkDialog();else session.format(command);this.syncToolbar();requestAnimationFrame(()=>this.updateBubble());
  }
  private async keyboardResearch(keyboard = false) {
    const eid = this.edition?.translation_edition_id; if (!eid) return;
    const id = this.selectionEdition === eid ? this.selectionSegment ?? this.active : this.active;
    if (id) await this.activate(id, false);
    if (this.edition?.translation_edition_id !== eid) return;
    await this.openInspector('words', 'research'); if (keyboard && this.inspectorMotion.open) this.tabs.get('words')?.focus({preventScroll: true});
  }
  private empty() {
    this.closePublish(); if(this.focusMode)void this.setFocus(false);this.layout.view='other';this.layout.update();this.renderHeader();this.scroll.replaceChildren();
    // The home page is the Library, with the same header as every place.
    const section=el('section','library-home'),{header,actions}=placeHeader('Library',''),body=el('div','place-body');section.tabIndex=-1;section.setAttribute('aria-label','Library');section.append(header,body);this.scroll.append(section);
    void this.libraryPlace(body,actions).catch(report);
  }
  /** Leave the text workspace and its project controls before opening another kind of project. */
  private showLibraryHome() {
    this.disposeBoundaries();
    this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.phonetics.clear();
    this.project = null; this.edition = null; this.active = null; this.activeState = null; this.inspected = null;
    this.editingSelection = null; this.selected = null; this.railText = null; this.status = null; this.statusSignature = '';
    this.findOpen = false; this.top.replaceChildren(); delete this.scroll.dataset.mounted;
    this.clearInspector(); this.empty();
  }
  private get recentKey() {return `kanava-recent:${this.appearance.libraryId}`;}
  /** Texts opened most recently first, for the Library's Continue card. */
  private recent(): string[] {try {const value = JSON.parse(recoveryStorage.getItem(this.recentKey) ?? '[]'); return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : [];} catch {return [];}}
  private rememberText(id: string) {try {recoveryStorage.setItem(this.recentKey, JSON.stringify([id, ...this.recent().filter(item => item !== id)].slice(0, 8)));} catch { /* The Library falls back to the text edited last. */ }}
  private libraryHost(open: (id: string, reopen?: boolean) => Promise<void>) {return {open, focusOpened: () => this.appbar.querySelector<HTMLElement>('.bar-title')?.focus({preventScroll: true}), create: () => this.newProject('text'), settings: (id: string) => this.openSettings('general', id), recent: () => this.recent(),
    openPassage: (project: string, edition: string, segment: number) => this.jump(async () => {
      await this.closeFullscreen(false); await this.openBookmark({project, edition, view: 'editor', passage: segment});
      // Where the findings that wait for you are: the passage's Review.
      if (this.project?.project.project_id === project && this.edition?.translation_edition_id === edition && this.active === segment) await this.showFindings(segment, edition);
    })};}
  private goldenHost() {
    return {libraryId: this.appearance.libraryId, openProject: async (id: string) => {
      await this.closeFullscreen(false); await this.reloadLibrary(); await this.openProject(id);
    }};
  }
  private hasGoldenEvidence() {
    return !!this.edition && !!this.project?.golden_versions?.includes(this.edition.text_version_id);
  }
  private async openSourceEvidence(segmentId: number, tibetan?: string) {
    const edition = this.edition;
    if (!edition || !this.hasGoldenEvidence()) return;
    if (tibetan === undefined) {
      const row = await api<SegmentState>('/editions/' + edition.translation_edition_id + '/segments/' + segmentId);
      tibetan = row.segment.source_text;
    }
    await showSourceEvidence(this.goldenHost(), edition.project_id, edition.translation_edition_id, segmentId, tibetan);
  }
  /** New project: the one way in for every project, started from a Tibetan text to translate, a Golden Edition to prepare
   * from witnesses, or completed work to import. */
  private async newProject(way: NewWay = 'text') {
    const dictionaryAccess = await api<DictionaryAccess>('/dictionaries/access');
    const dictionaries = dictionaryChoices(dictionaryAccess);
    const modal = dialog('New project', true);
    const ways: [NewWay, string, string][] = [
      ['text', 'Tibetan text', 'Paste a Tibetan text or give a Lotsawa House link. Kanava divides it into passages and starts translating.'],
      ['golden', 'Golden Edition', 'Collate witnesses of a Tibetan text into one edited source first. Kanava makes the translation project when the edition is ready.'],
      ['import', 'Completed work', 'Bring in a finished translation from a Kanava completed-work file.']];
    const choices = el('div', 'segmented new-project-ways'), lead = el('p', 'muted new-project-lead');
    choices.setAttribute('role', 'group'); choices.setAttribute('aria-label', 'Start from');
    const title = input('', 'Text title'), author = input('', 'Author');
    const metadata = el('div', 'form-columns'); metadata.append(field('Title', title), field('Author', author));
    // A Tibetan text to translate.
    const mode = select([{label: 'Paste Tibetan text', value: 'paste'}, {label: 'Lotsawa House URL', value: 'url'}], 'paste');
    const text = el('div', 'source-import tibetan editable'); text.contentEditable = 'true'; text.role = 'textbox'; text.ariaMultiLine = 'true'; text.dataset.placeholder = 'Paste the Tibetan source here…'; text.setAttribute('aria-label', 'Tibetan source');
    text.addEventListener('paste', e => { e.preventDefault(); insertPlainText(text, e.clipboardData?.getData('text/plain') ?? ''); });
    const keepLines = el('input'); keepLines.type = 'checkbox';
    const lineBreaks = field('Keep source line breaks', keepLines, 'Each nonblank line becomes one passage. Kanava identifies titles, headings, and verse.');
    const url = input('', 'https://www.lotsawahouse.org/bo/…'); url.type = 'url'; url.hidden = true; mode.onchange = () => { text.hidden = lineBreaks.hidden = mode.value !== 'paste'; url.hidden = mode.value !== 'url'; };
    const processing = processingControls(), pipeline = pipelineDefaults(), controls = pipelineControls(pipeline);
    const includeWord = el('input'); includeWord.type = 'checkbox';
    // Word matching as Settings has it (cohesion C22): its own switch, after the pipeline's.
    const wordMatching = wordMatchingControl(true, enabled => enabled, false, wordMatchingHint + ' You can change this later in Settings.');
    const create = button('Create project', async () => {
      create.disabled = true;
      try {
        const stages = controls.fullyAutomatic ? {fully_automatic: true} : {
          auto_translate: pipeline.auto_translate, auto_review: pipeline.auto_review, final_edit: pipeline.final_edit,
        };
        const result = await api<{project: Project}>('/projects', 'POST', {
          title: title.value, author: author.value, text: mode.value === 'paste' ? readText(text) : null,
          url: mode.value === 'url' ? url.value : null, preserve_source_lines: mode.value === 'paste' && keepLines.checked,
          target_language: 'en', include_word_translation: includeWord.checked, ...(wordMatching.enabled ? {} : {word_matching: false}),
          processing: processing.value(),
          ...stages, prepare_signoff: pipeline.prepare_signoff, auto_fix: {enabled: pipeline.auto_fix, rounds: Number(controls.rounds.value)},
          reference_dictionaries: dictionaries.value(),
        });
        modal.close(); await this.reloadLibrary(); await this.openProject(result.project.project_id);
      } finally {create.disabled = false;}
    }, 'primary');
    const textPart = el('div', 'new-project-part'); textPart.dataset.way = 'text';
    textPart.append(field('Source', mode), text, url, lineBreaks, field('Include Word translation', includeWord, 'This choice is available only during project setup.'),
      processing.container, controls.section, wordMatching.section, dictionaries.root);
    // A Golden Edition: its place takes the witnesses and lists the preparations already started.
    const goldenPart = el('div', 'new-project-part'); goldenPart.dataset.way = 'golden';
    goldenPart.append(el('p', '', 'Golden Edition opens with this title and author. Add the witnesses there, then prepare the edition. Preparations already started are listed there to resume.'));
    const golden = button('Continue to Golden Edition', async () => {modal.close(); await this.openFullscreen('golden', {golden: {title: title.value, author: author.value}});}, 'primary');
    // Completed work, from a Kanava file.
    const importPart = el('div', 'new-project-part'); importPart.dataset.way = 'import';
    completedImportForm(modal, importPart, this.libraryHost((id, reopen) => this.project ? this.openFromLibrary(id, reopen) : this.goToText(id)));
    let footer: HTMLElement = el('div');
    const choose = (next: NewWay, focus = true) => {
      for (const choice of choices.querySelectorAll<HTMLElement>('[data-way]')) choice.setAttribute('aria-pressed', String(choice.dataset.way === next));
      lead.textContent = ways.find(([key]) => key === next)![2];
      textPart.hidden = next !== 'text'; goldenPart.hidden = next !== 'golden'; importPart.hidden = next !== 'import'; metadata.hidden = next === 'import';
      const actions = next === 'text' ? dialogActions(create) : next === 'golden' ? dialogActions(golden) : el('div', 'new-project-actions');
      footer.replaceWith(actions); footer = actions;
      if (focus) (next === 'text' ? text : next === 'golden' ? title : importPart.querySelector<HTMLElement>('input[type=file]'))?.focus();
    };
    for (const [value, label] of ways) {const choice = button(label, () => choose(value), 'segment'); choice.dataset.way = value; choices.append(choice);}
    // The Tibetan is what a new translation starts from, so it takes focus rather than the title.
    text.autofocus = way === 'text'; title.autofocus = way === 'golden';
    modal.append(choices, lead, metadata, textPart, goldenPart, importPart, footer);
    choose(way, false);
  }
  static readProject(id: string, view?: ProjectLink['view']) {
    const detail = retryRead<ProjectDetail>(`/projects/${id}`);
    const workspace = readWorkspace(id);
    const appearance = view === 'editor' || view === 'reader' ? Appearance.readContext(id, view) : undefined;
    // A missing bookmark or Golden Edition can leave optional reads unused.
    void detail.catch(() => {}); void workspace.catch(() => {}); void appearance?.catch(() => {});
    return {detail, workspace, appearance};
  }
  private async openProject(id: string, link?: ProjectLink, recoverSurface = false, opening?: ReturnType<typeof Workbench.readProject>) {
    const sequence = ++this.loadSequence;
    await this.flush();
    if (sequence !== this.loadSequence) return;
    const reads = opening ?? Workbench.readProject(id, link?.view);
    const project = await reads.detail;
    if (sequence !== this.loadSequence) return;
    if (link && (project.project.project_id !== id || project.project.archived)) throw new ApiError('NOT_FOUND', 'This linked project is unavailable in the current library.', 404);
    const linkedEdition = link?.edition ? project.editions.find(e => e.translation_edition_id === link.edition && e.project_id === id && !e.archived) : null;
    if (link?.edition && !linkedEdition) throw new Error('This linked project or edition is unavailable in the current library.');
    await this.closeGlossaryTable(false);
    clearAlignmentHighlight();
    if (sequence !== this.loadSequence) return;
    if (this.project?.project.project_id !== id) {
      await this.closeFullscreen(false);
      this.closePublish();
      await this.closePanel(false);
      this.clearInspector();
      this.findOpen = false;
    }
    if (sequence !== this.loadSequence) return;
    this.sourceEditor?.dispose(); this.sourceEditor = null;
    if (project.project.golden_preparation_id && !link?.edition) {
      await this.openFullscreen('golden', {project: id, golden: {preparationId: project.project.golden_preparation_id, title: project.project.title}});
      return;
    }
    let saved: {view?: 'editor' | 'reader'; editionId?: string; projectSourceId?: string; projectSourceVersion?: string; sourceDraftId?: string | null; searchQuery?:string; searchScope?:string; passageFilter?:string} = {};
    try { const parsed = JSON.parse(recoveryStorage.getItem(`kanava-workspace:${this.appearance.libraryId}:${id}`) ?? '{}'); if (parsed && typeof parsed === 'object') saved = parsed; } catch { /* Invalid navigation preferences do not block a project. */ }
    const remoteWorkspace = await reads.workspace; if (sequence !== this.loadSequence) return;
    const portable = await loadWorkspace(id, this.appearance.libraryId, remoteWorkspace); if (sequence !== this.loadSequence) return;
    if (portable.version > 0 || portable.preferences.editionId) saved = {...portable.preferences, editionId: portable.preferences.editionId ?? undefined, projectSourceId: portable.preferences.projectSourceId ?? undefined, projectSourceVersion: portable.preferences.projectSourceVersion ?? undefined};
    this.searchQuery=typeof saved.searchQuery==='string'?saved.searchQuery:'';this.searchScope=scopes.some(([value])=>value===saved.searchScope)?saved.searchScope!:'all';this.passageFilter=passageFilters.some(([value])=>value===saved.passageFilter)?saved.passageFilter!:'all';
    // A Publish link opens the text in its own mode under Publish.
    this.view = link?.view === 'editor' || link?.view === 'reader' ? link.view : saved.view === 'reader' ? 'reader' : 'editor';
    const edition = linkedEdition ?? (saved.projectSourceId === project.project.selected_source_edition_id && saved.projectSourceVersion === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id ? project.editions.find(e => !e.archived && e.translation_edition_id === saved.editionId) : null) ?? project.editions.find(e => !e.archived && e.source_edition_id === project.project.selected_source_edition_id && e.text_version_id === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id && e.purpose === 'readable') ?? project.editions.find(e => !e.archived) ?? null;
    // The incoming project's text is independent of the outgoing project's journals and the incoming typography.
    const text = edition && this.project?.project.project_id !== id
      ? readIndexForOpening(edition, this.appearance.libraryId, this.view, this.searchQuery, this.searchScope, this.passageFilter) : undefined;
    await this.appearance.setContext(id, this.view, reads.appearance); if (sequence !== this.loadSequence) return;
    this.project = project; this.edition = edition;
    this.active = null; this.activeState = null; this.editingSelection=null; this.selected = null; this.status = null; this.statusSignature = ''; recoveryStorage.setItem('kanava-project', id); this.rememberText(id);
    if (this.edition) this.publication?.follow(project, this.edition); else this.closePublish();
    this.renderHeader();
    // The bar's progress and processing status arrive at once rather than on the next poll.
    void this.pollProcessing().catch(() => {});
    if (!this.edition) { this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.top.replaceChildren(button('Project settings', () => {void this.openSettings('editions');}, 'primary')); this.scroll.replaceChildren(el('p', 'muted', 'Every edition of this project is archived. Restore one in Project settings › Editions.')); return; }
    // Explicit edition/view links show the requested surface; the stored source draft remains recoverable.
    const explicitView = !!(link?.edition || link?.view) && !recoverSurface;
    await this.loadRows(this.searchQuery, text);
    // A source draft that was open when the project was last left opens again in Edit source, over the text.
    if (saved.sourceDraftId && !explicitView && !link?.place && this.project?.project.project_id === id) { const draft = await api<SourceDraftState>(`/source-drafts/${saved.sourceDraftId}`).catch(() => null); if (draft?.project_id === id && draft.state === 'editing') { await this.startSourceDraft(draft); return; } }
    if (link?.view === 'publish' && this.project?.project.project_id === id) {await this.publish(); return;}
    const tableId=recoveryStorage.getItem(this.glossaryTableKey());if(tableId&&!explicitView&&this.project?.project.project_id===id)await this.openGlossaryTable(tableId);
  }
  /** One bar (stage 5): which text, edition and progress on the left; Translate · Read · Publish in the
   * centre; processing, the save state, the palette and the menu on the right. */
  private renderHeader() {
    // The bar is built again; a control that had focus keeps it, found by its command.
    const focused = this.appbar.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.command ?? null : null;
    // An open Application menu stays open across a rebuild: it keeps its panel and trigger, and only what it enables follows.
    const keptMenu = this.menu?.open ? this.menu : null; if (!keptMenu) this.menu?.dispose(); this.chipPanel?.dispose(); this.chipPanel = null; this.chip = null; this.chipRetry = null; this.barProgress = null; this.barSubtitle = null; this.appbar.replaceChildren();
    // The find bar keeps its place under the bar.
    for (const node of [...this.top.children]) if (node !== this.findBar?.node) node.remove();
    const project = this.project, edition = this.edition, bind = <T extends HTMLElement>(control: T, id: string) => this.commands.bind(control, id) as T;
    this.root.setAttribute('data-project', project?.project.project_id ?? ''); this.root.setAttribute('data-view', this.view);
    document.title = project ? `${project.project.title} — Kanava` : 'Library — Kanava'; this.main.setAttribute('aria-label', project?.project.title ?? 'Library');
    this.appbar.setAttribute('aria-label', 'Application bar');
    const place = el('div', 'bar-place');
    // The title opens the Library, where every project is; with no project open it names the app.
    const title = bind(button('', () => this.openLibrary(), 'quiet bar-title'), 'library');
    const name = el('span', 'bar-title-text', project?.project.title ?? 'Kanava');
    if (/[ༀ-࿿]/u.test(name.textContent ?? '')) name.lang = 'bo';
    title.dataset.tooltip = 'Library'; title.setAttribute('aria-description', 'Opens the Library');
    title.append(name); place.append(title);
    if (project) {
      this.barSubtitle = el('span', 'bar-subtitle'); title.append(this.barSubtitle);
      // Publish chooses what it publishes in its setup, editions and layout together: the bar shows no second edition
      // picker there (weak spots E6).
      if (edition && !this.publishing) {
        const editionMenu = select(project.editions.filter(e => !e.archived).map(e => ({label: editionLabel(e), value: e.translation_edition_id})), edition.translation_edition_id);
        editionMenu.className = 'edition-menu'; editionMenu.setAttribute('aria-label', 'Translation edition'); editionMenu.dataset.tooltip = `${edition.name} · ${edition.target_language}`;
        editionMenu.onchange = () => {
          const selected = editionMenu.value, outgoing = [...this.scroll.querySelectorAll<HTMLElement>('[contenteditable="true"]')];
          editionMenu.disabled = true; this.scroll.inert = true; outgoing.forEach(node => {node.contentEditable = 'false'; node.removeAttribute('role');});
          void this.switchEdition(selected).finally(() => {this.scroll.inert = !!this.fullscreen || this.publishing || !!this.glossaryTable; editionMenu.disabled = false; outgoing.filter(node => node.isConnected).forEach(node => {node.contentEditable = 'true'; node.role = 'textbox';});}).catch(report);
        };
        const meter = el('progress', 'bar-meter'), text = el('span', 'bar-progress-text'), draft = el('span', 'bar-draft', 'Draft'), progress = el('div', 'bar-progress');
        meter.setAttribute('aria-label', 'Passages Ready'); draft.hidden = true; progress.append(meter, text, draft); this.barProgress = {meter, text, draft};
        place.append(editionMenu, progress);
        // Read's options belong to Read: one control in the bar, like the edition menu (coherence review W8).
        if (this.view === 'reader' && !this.publishing) {
          const reading = button(layouts[this.viewport?.readingLayout ?? 'target_source'] ?? 'Reading', () => this.readingMenu(reading), 'quiet bar-reading');
          reading.setAttribute('aria-label', 'Reading layout'); this.readingButton = reading; place.append(reading);
        } else this.readingButton = null;
      }
    }
    // The modes work from anywhere: over a place, a mode closes it and shows the text in that mode.
    const modes = el('nav', 'bar-modes'); modes.setAttribute('aria-label', 'Mode');
    if (project && edition) {
      for (const [label, id, mode] of [['Translate', 'view.editor', 'editor'], ['Read', 'view.reader', 'reader'], ['Publish', 'publish', 'publish']] as const) {
        const control = bind(el('button', 'bar-mode', label), id); control.type = 'button'; control.dataset.mode = mode;
        control.addEventListener('click', () => void this.commands.run(id, control.matches(':focus-visible')).catch(report)); modes.append(control);
      }
    }
    const status = el('div', 'bar-status');
    if (project) {
      // Processing, at a glance; its popover shows the current run and what needs you.
      const chip = bind(el('button', 'quiet bar-chip'), 'processing.history'); chip.type = 'button';
      chip.append(el('span', 'chip-dot'), el('span', 'visually-hidden', 'Processing: '), el('span', 'chip-text', 'Idle'));
      this.chip = chip; this.chipPanel = new FloatingPanel(chip, 'Processing'); this.chipPanel.body.classList.add('processing-popover');
      chip.addEventListener('click', () => {this.renderChipPanel(); void this.chipPanel?.toggle();});
      const retry = button('Retry', async () => {await resumeProcessing(project.project.project_id); await this.pollProcessing();}, 'quiet bar-retry');
      retry.hidden = true; retry.dataset.tooltip = 'Start the stopped work again'; this.chipRetry = retry;
      status.append(chip, retry);
    }
    this.saveControl = bind(el('button', 'quiet bar-save'), 'save'); this.saveControl.type = 'button';
    this.saveControl.addEventListener('click', () => void this.saveAction().catch(report)); status.append(this.saveControl); this.renderSave(saveState.shown);
    const command = bind(el('button', 'bar-command'), 'palette'); command.type = 'button'; command.setAttribute('aria-haspopup', 'dialog');
    const glass = iconButton('search', '', () => {}).querySelector('svg')!; command.append(glass, el('span', 'bar-command-text', 'Search'), el('kbd', 'bar-command-keys', this.commands.shortcut('palette')));
    command.setAttribute('aria-label', 'Search'); command.addEventListener('click', () => this.palette()); delete command.dataset.shortcut;
    let menu: HTMLButtonElement;
    if (keptMenu) {menu = keptMenu.trigger; this.syncChecks(); queueMicrotask(() => {if (this.menu === keptMenu && keptMenu.open) void keptMenu.set(true);});}
    else {menu = bind(iconButton('menu', 'Application menu', () => this.toggleMenu()), 'menu'); this.menu = new FloatingPanel(menu, 'Application menu', true); this.menu.body.classList.add('app-menu'); this.buildMenu();}
    status.append(command, menu);
    this.appbar.append(place, modes, status);
    if (focused) this.appbar.querySelector<HTMLElement>(`[data-command="${focused}"]`)?.focus({preventScroll: true});
    this.renderStatus(); this.renderFind(); this.syncToolbar();
  }
  /** The menu is the index of everything: the Library and new projects, the open project's places and settings, every
   * setting, and how Kanava looks. Its shape stays the same; what needs an open project waits, disabled, until one is. */
  private buildMenu() {
    const panel = this.menu; if (!panel) return;
    type Item = {label: string; id: string; enabled?: () => boolean; checked?: () => boolean; radio?: boolean; run?: () => unknown; panel?: string};
    const open = () => !!this.project && !!this.edition, text = () => open() && !this.fullscreen && !this.glossaryTable && !this.publishing;
    const theme = (value: 'dark' | 'daylight' | 'system'): Item => ({label: themeLabels[value], id: `theme.${value}`, radio: true, checked: () => this.theme() === value, run: () => this.appearance.choose('theme', value)});
    const sections: {label?: string; items: Item[]}[] = [
      {items: [{label: 'Library', id: 'library', panel: 'library'}, {label: 'New project…', id: 'new'}]},
      {label: 'Project', items: [
        {label: 'Glossary', id: 'glossary', enabled: open, panel: 'glossary'}, {label: 'Guidelines', id: 'guidelines', enabled: open, panel: 'guidelines'},
        {label: 'References', id: 'references', enabled: open, panel: 'references'}, {label: 'Notes', id: 'notes', enabled: open, panel: 'notes'},
        {label: 'Processing', id: 'processing.history', enabled: open, panel: 'processing'}, {label: 'Project search', id: 'find.project', enabled: open, panel: 'search'},
        {label: 'Edit source', id: 'source.edit', enabled: () => open() && !this.project!.project.archived, panel: 'source'},
        {label: 'Project settings', id: 'manage', enabled: () => !!this.settingsProject(), panel: 'settings:project'}]},
      {items: [{label: 'Settings', id: 'settings', panel: 'settings:other'}, {label: 'Keyboard shortcuts', id: 'shortcuts'}]},
      {items: [{label: 'Focus mode', id: 'focus', checked: () => this.focusMode, enabled: () => this.focusMode || text()}]},
      {label: 'Theme', items: [theme('dark'), theme('daylight'), theme('system')]},
      ...(hostedAccount ? [{items: [{label: 'Sign out', id: 'account.signout', run: async () => {await this.flush(true); await signOut();}}]}] : []),
    ];
    this.menuChecks.clear(); this.menuEnabled.clear(); panel.body.replaceChildren();
    sections.forEach((section, index) => {
      if (index) {const rule = el('div', 'menu-rule'); rule.setAttribute('role', 'separator'); panel.body.append(rule);}
      let host: HTMLElement = panel.body;
      if (section.label) {host = el('div', 'menu-group'); host.setAttribute('role', 'group'); host.setAttribute('aria-label', section.label); const heading = el('span', 'menu-heading', section.label); heading.setAttribute('aria-hidden', 'true'); host.append(heading); panel.body.append(host);}
      for (const item of section.items) {
        const control = this.commands.bind(button(item.label, async () => {
          if (control.getAttribute('aria-disabled') === 'true') return;
          await this.menu?.set(false, true); await (item.run ? item.run() : this.commands.run(item.id));
        }, 'quiet'), item.id);
        control.setAttribute('role', item.radio ? 'menuitemradio' : item.checked ? 'menuitemcheckbox' : 'menuitem'); control.setAttribute('aria-label', item.label);
        if (item.checked) this.menuChecks.set(control, item.checked);
        if (item.enabled) this.menuEnabled.set(control, item.enabled);
        if (item.panel) control.dataset.panel = item.panel;
        const keys = this.commands.shortcut(item.id); if (keys) control.append(el('kbd', 'menu-keys', keys));
        host.append(control);
      }
    });
    this.syncChecks();
  }
  private toggleMenu() {if (!this.menu?.open) this.buildMenu(); return this.menu?.toggle();}
  /** A rename changes only names: the bar keeps its controls, and a menu or popover that is open stays open. */
  private renameBar() {
    const project = this.project; if (!project) return;
    const name = this.appbar.querySelector<HTMLElement>('.bar-title-text');
    if (name) {name.textContent = project.project.title; if (/[ༀ-࿿]/u.test(project.project.title)) name.lang = 'bo'; else name.removeAttribute('lang');}
    document.title = `${project.project.title} — Kanava`; this.main.setAttribute('aria-label', project.project.title);
    const menu = this.appbar.querySelector<HTMLSelectElement>('.edition-menu');
    for (const option of menu?.options ?? []) {const edition = project.editions.find(e => e.translation_edition_id === option.value); if (edition) option.textContent = editionLabel(edition);}
    if (menu && this.edition) menu.dataset.tooltip = `${this.edition.name} · ${this.edition.target_language}`;
  }
  /** The bar's progress, English title and processing chip, from the status poll. */
  private renderStatus() {
    const status = this.status, edition = this.edition, progress = status?.editions.find(item => item.translation_edition_id === edition?.translation_edition_id) ?? null;
    if (this.barSubtitle) {const title = progress?.title ?? status?.english_title ?? ''; this.barSubtitle.textContent = title; this.barSubtitle.hidden = !title;}
    if (this.barProgress) {
      const {meter, text, draft} = this.barProgress, total = progress?.total ?? 0, ready = progress?.ready ?? 0;
      meter.max = Math.max(1, total); meter.value = ready; text.textContent = total ? `${ready} / ${total} Ready` : '';
      meter.hidden = !total; meter.setAttribute('aria-valuetext', `${ready} of ${total} passages Ready`);
      // In Read mode a text that is not all Ready says so (spec §19): the Reader shows the working text.
      draft.hidden = !(this.view === 'reader' && !this.publishing && total && ready < total);
    }
    if (this.chip) {
      const {text, tone} = describe(status?.processing ?? null);
      this.chip.dataset.tone = tone; this.chip.querySelector('.chip-text')!.textContent = text; this.chip.setAttribute('aria-label', text.startsWith('Processing') ? text : `Processing: ${text}`);
      if (this.chipRetry) this.chipRetry.hidden = tone !== 'attention';
      if (this.chipPanel?.open) this.renderChipPanel();
    }
  }
  private renderChipPanel() {
    const panel = this.chipPanel, project = this.project; if (!panel || !project) return;
    // The popover shows the pipeline; Project settings changes it.
    processingPanel(panel.body, this.status?.processing ?? null, {projectId: project.project.project_id, pipeline: project.pipeline,
      history: async () => {await panel.set(false); await this.commands.run('processing.history');},
      settings: async () => {await panel.set(false); await this.openSettings('processing');},
      check: async () => {notify(connectionMessage(await api<ConnectionCheck>('/execution/preflight')));},
      changed: () => this.pollProcessing()});
  }
  private setPipeline(project: ProjectDetail, stage: PipelineStage) {
    const change = this.pipelineFlight.catch(() => {}).then(async () => {
      if (this.project !== project) return project.pipeline[stage];
      this.pipelineSaving = true; this.pipelineWrite++;
      try {
        const saved = await api<Pick<ProjectDetail, 'project' | 'pipeline'>>(`/projects/${project.project.project_id}/pipeline`, 'PATCH',
          {operation_id: operation(), stage, enabled: !project.pipeline[stage]});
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
    const control = this.saveControl; if (!control) return;
    const label = saveLabels[kind]; control.dataset.state = kind; control.textContent = label.text; control.dataset.tooltip = label.detail;
    // With no project open there is nothing to say until something is saving or has failed.
    control.hidden = !this.project && kind === 'saved';
    control.setAttribute('aria-label', `${label.text}. ${label.detail}`);
  }
  private async saveAction() {
    const conflicted = [...this.sessions.entries()].find(([, session]) => session.conflicted || session.failed);
    if (conflicted) {
      const [id] = conflicted; await this.goToPassage(id, false);
      this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${id}"] .recovery`)?.focus({preventScroll: true}); return;
    }
    // The bar already says Saving… then Saved; a toast would only repeat it.
    await this.flush(true);
  }
  private rememberView(view = this.view) {
    if (!this.project || !this.edition) return;
    const value = {view, searchQuery: this.searchQuery, searchScope: this.searchScope, passageFilter: this.passageFilter,
      editionId: this.edition.translation_edition_id, projectSourceId: this.project.project.selected_source_edition_id,
      projectSourceVersion: this.project.source_editions.find(s => s.source_edition_id === this.project!.project.selected_source_edition_id)?.active_text_version_id ?? null,
      sourceDraftId: this.sourceEditor?.id ?? null};
    updateWorkspace(this.project.project.project_id, value);
    try { recoveryStorage.setItem(`kanava-workspace:${this.appearance.libraryId}:${this.project.project.project_id}`, JSON.stringify(value)); }
    catch { notify('View settings could not be saved in this browser.', true); }
  }
  /** Changes run one after another, so a second press waits for the first; the mode buttons stay usable and keep focus.
   * From Publish, the text comes back in the mode asked for, where it was. */
  private switchView(view: 'editor' | 'reader' | 'publish', position?: ReadingPosition) {
    if (view === 'publish') return this.publish();
    const project = this.project?.project.project_id, edition = this.edition?.translation_edition_id;
    const change = this.viewFlight.catch(() => {}).then(async () => {
      if (this.project?.project.project_id !== project || this.edition?.translation_edition_id !== edition) return;
      const publishing = this.publishing, inspector = publishing && this.publishInspector;
      await this.leavePublish(view === this.view && !position);
      // Keep native mode-transition/recovery timing; changing mode updates this
      // bookmark rather than introducing an extra navigation jump.
      if (!publishing || view !== this.view || position) await this.changeView(view, position);
      if (inspector && !this.inspectorMotion.open && this.active && this.project?.project.project_id === project && this.edition?.translation_edition_id === edition) {
        await this.inspectorMotion.set(true); await this.renderPanel(); this.syncPairControls();
      }
      if (!this.restoring && !this.jumping) this.remember();
    });
    this.viewFlight = change; return change;
  }
  private async changeView(view: 'editor' | 'reader', position?: ReadingPosition) {
    if (!this.project || !this.edition) return; this.rememberView(view);
    const project = this.project.project.project_id, edition = this.edition.translation_edition_id;const current = () => this.project?.project.project_id === project && this.edition?.translation_edition_id === edition;
    const anchor = position ?? (this.view === 'reader' ? this.viewport?.location() : null); const selected = this.selected && this.selectionSegment === anchor?.segment_id && this.selectedSide === 'target' ? this.selected : null;
    const first = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(node => node.getBoundingClientRect().bottom > this.scroll.getBoundingClientRect().top);
    const activeRow = this.active ? this.scroll.querySelector<HTMLElement>(`[data-segment="${this.active}"]`) : null;
    const bounds = this.scroll.getBoundingClientRect(); const activeVisible = activeRow && activeRow.getBoundingClientRect().bottom > bounds.top && activeRow.getBoundingClientRect().top < bounds.bottom;
    const id = anchor?.segment_id ?? (activeVisible ? this.active! : Number(first?.dataset.segment ?? 1));
    const controls = this.scroll.querySelector<HTMLElement>('.reading-toolbar'); if (controls) controls.hidden = true;
    try {
    const appearance = this.appearance.prepareContext(project, view);
    await this.flush();if (!current()) return;this.view = view;
    await this.appearance.setContext(project, view, appearance?.());if (!current()) return;this.rememberView();this.renderHeader();await this.loadRows();if (!current()) return;
    const viewport = this.viewport;
    // A passage outside what Find shows (or a Find that matches nothing) is not gone to: Find's own empty state or
    // results speak, never a second notice from the change of mode (#430).
    if (!viewport?.contains(id)) return;
    if (view === 'reader') { if (!viewport.location() || id > 1) await viewport.jump(id); }
    else { await viewport?.jump(id, anchor ?? undefined);if (!current() || this.viewport !== viewport) return;await this.activate(id);if (!current() || this.viewport !== viewport) return;
      // Native centering loses large virtual-document offsets. Place the
      // target's logical text point through the measured viewport instead.
      const location = viewport?.location();if (location) await viewport!.jump(id, {...location, side: 'target', offset: anchor?.side === 'target' ? anchor.offset : 0, inset: this.scroll.clientHeight / 2});
      if (!current() || this.viewport !== viewport) return;const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .target-text`); if (position && node) { node.focus({preventScroll: true}); if (selected) restoreSelection(node, selected); } }
    } finally { if (controls) controls.hidden = false; }
  }
  /** What Project settings changes in the rest of the workbench. */
  private projectSettingsHost() {
    return {renamed: async (id: string) => {
      await this.reloadLibrary(); this.settingsRefreshPicker?.();
      if (this.project?.project.project_id !== id) return;
      const detail = await api<ProjectDetail>(`/projects/${id}`); if (this.project?.project.project_id !== id) return;
      this.project = detail; this.edition = detail.editions.find(e => e.translation_edition_id === this.edition?.translation_edition_id) ?? this.edition; this.renameBar();
    }, changed: async (id: string, archived?: boolean) => {
      await this.flush(); await this.reloadLibrary();
      if (this.project?.project.project_id === id && archived) {
        // The open project went to the archive: open another, or the Library when none is left.
        await this.closeFullscreen(false);
        const next = this.projects.find(p => !p.archived)?.project_id;
        if (next) await this.openProject(next);
        else {await this.closePanel(false); this.showLibraryHome();}
        return;
      }
      const shown = this.fullscreen?.name === 'settings' ? this.fullscreen : this.fullscreen?.parent?.name === 'settings' ? this.fullscreen.parent : null;
      // The project opens again under Settings, which stays where it was and reads the project again.
      if (this.project?.project.project_id === id) await this.openProject(id);
      if (shown?.project === id) await this.settingsReload?.();
    }, pipeline: (id: string, saved: Pick<ProjectDetail, 'project' | 'pipeline'>) => {
      const project = this.project; if (project?.project.project_id !== id) return;
      this.pipelineWrite++; project.pipeline = saved.pipeline; project.project = saved.project;
      this.renderChipPanel(); void this.pollProcessing().catch(() => {});
    }, editSource: async (id: string, draft: SourceDraftState, fresh: boolean) => {
      // A new draft opens at the passage that was in view, when the draft edits the source version on screen.
      let passage: number | undefined;
      if (this.project?.project.project_id === id) {
        const root = this.fullscreen?.parent ?? this.fullscreen, here = this.active ?? root?.anchor?.id;
        if (fresh && draft.base_text_version_id === this.edition?.text_version_id) passage = here ?? undefined;
      } else {await this.closeFullscreen(false); await this.openProject(id);}
      await this.startSourceDraft(draft, passage);
    }, showSource: async (id: string, sourceId: string, version: string) => {
      await this.closeFullscreen(false); await this.leavePublish(false); await this.openProject(id);
      const project = this.project; if (project?.project.project_id !== id) return;
      const editions = project.editions.filter(e => e.source_edition_id === sourceId && !e.archived);
      const chosen = editions.find(e => e.text_version_id === version && e.purpose === 'readable') ?? editions.find(e => e.text_version_id === version);
      // Never another version in its place: one with no unarchived edition says so.
      if (!chosen) {notify('No unarchived edition translates that source version. Restore one in Project settings › Editions.', true); return;}
      if (this.edition?.translation_edition_id !== chosen.translation_edition_id) {await this.flush(); this.edition = chosen; this.publication?.follow(project, chosen); this.rememberView(); this.renderHeader(); await this.loadRows();}
    }, policies: async (id: string, editionId: string, place: 'glossary' | 'guidelines') => {
      // Glossary and Guidelines open from Settings as its child: Close returns to the edition they came from.
      if (this.project?.project.project_id !== id) {await this.closeFullscreen(false); await this.openProject(id);}
      if (this.project?.project.project_id !== id) return;
      if (this.edition?.translation_edition_id !== editionId) await this.switchEdition(editionId);
      await this.openFullscreen(place, {child: true});
    }, current: (id: string) => this.project?.project.project_id === id ? this.edition : null};
  }
  /** Opens Settings at one of the open project's sections, then does what the command asked there. */
  private async projectSettingsAt(section: SettingsSection, then?: (settings: ProjectSettings) => unknown) {
    if (!await this.openSettings(section)) return;
    const settings = this.projectSettings; if (settings && then) await then(settings);
  }
  /** Finish or Abandon ended the source draft: the place goes, and the project opens again on the source it left. */
  private async endSourceEdit() {
    if (!this.project) return; const id = this.project.project.project_id, editor = this.sourceEditor;
    await editor?.flush().catch(report);
    // The text under Edit source changes to the new source first, then Edit source closes over it, as Close does.
    const place = this.fullscreen?.name === 'source' ? this.fullscreen : null; if (place) {place.dispose?.(); place.dispose = undefined;}
    if (this.sourceEditor === editor) {editor?.dispose(); this.sourceEditor = null;}
    this.rememberView(); await this.openProject(id);
    if (place && this.fullscreen === place) await this.closePlace();
  }
  private async loadRows(query = this.searchQuery, opening?: ReturnType<typeof readIndexForOpening>) {
    clearAlignmentHighlight();
    if (!this.edition) return; await this.flush(); const sequence = ++this.loadSequence;
    this.readyViewComplete = null;
    this.disposeBoundaries(); this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.phonetics.clear(); delete this.scroll.dataset.mounted;
    this.scroll.replaceChildren(el('p', 'muted', 'Loading text…'));
    // The text block's width is settled before the viewport measures a row.
    this.layout.view = this.view === 'editor' ? 'pairs' : 'reader'; this.layout.update();
    this.recoveries = await pendingDrafts(); if (sequence !== this.loadSequence) return;
    const viewportEdition = this.edition.translation_edition_id;
    const viewport = new TextViewport(this.scroll, this.edition, this.appearance.libraryId,
      async (id, pane) => { await this.activate(id, !pane); if (pane) await this.openInspector(pane === 'notes' ? 'review' : pane === 'history' ? 'history' : 'words'); },
      position => this.switchView('editor', position), this.view === 'editor' ? {
        mount: (row, unit) => this.renderRow(row, unit),
        update: (row, unit) => { const session = this.sessions.get(row.segment.segment_id); session?.receive(row);
          const article = session?.node.closest<HTMLElement>('.segment-row');
          if (article && session) {
            const ready = unit.ready && session.revision === (row.head?.revision ?? 0) && session.sequence === (row.draft?.sequence ?? 0) && !session.dirty;
            session.review(ready); article.dataset.ready = String(ready); article.dataset.findings = String(row.findings ?? 0); readyState(article.querySelector('.ready-action'), ready); this.syncPairControls(article);
            if ((row.formatting_revision ?? 0) >= (session.row.formatting_revision ?? 0) && row.formatting !== session.row.formatting) { session.row.formatting = row.formatting; session.row.formatting_revision = row.formatting_revision; this.formatRow(article,row.formatting ?? row.segment.initial_formatting); }
          }
          const phonetic = this.scroll.querySelector<HTMLElement>(`[data-phonetic-segment="${row.segment.segment_id}"]`);
          if (phonetic && !getSelection()?.containsNode(phonetic, true)) phonetic.textContent = unit.phonetic_text ?? ''; return session?.row ?? row; },
        retain: id => { const session = this.sessions.get(id); return !!session && (this.active === id || this.boundary?.id === id && this.boundary.wanted || session.dirty || session.composing || session.conflicted); },
        release: id => { if (this.boundary?.id === id) this.disposeBoundaries(); this.sessions.get(id)?.dispose(); this.sessions.delete(id); },
      } : undefined, async()=>{
        if(this.viewport!==viewport)return;const position=viewport.location();await this.flush();if(this.viewport!==viewport)return;
        if (this.passageFilter !== 'all') {
          const {query, scope, filter: status} = this.findState, readyChanges = this.readyChanges;
          const index = await api<ReadingIndex>(`/editions/${viewportEdition}/reading-index?${new URLSearchParams({query, scope, status})}`);
          if (this.viewport !== viewport || this.searchQuery !== query || this.searchScope !== scope || this.passageFilter !== status || this.readyChanges !== readyChanges) return;
          if (this.pendingPassageEdits()) {this.scheduleFilterRefresh(); return;}
          if (viewport.replaceIndex(index)) {
            if (index.items.some(item => item.statuses?.includes('not_ready'))) this.readyViewComplete = null;
            this.renderFind(); this.syncInspector(); await viewport.refreshMounted(); return;
          }
        }
        await this.loadRows();if(position&&this.viewport?.contains(position.segment_id))await this.viewport.jump(position.segment_id,position);
      });
    void this.refreshNoteCounts(true).catch(report);
    viewport.emptyState = (total, counts) => this.emptyState(total, counts); viewport.bare = true; viewport.onRender = () => {this.rail.update(); this.markHeld(); if (this.searchQuery) markFinds(this.scroll, this.searchQuery, this.searchScope);};
    // The Reader's estimate knows whether each passage's state line is in the flow before it measures one.
    if (this.view === 'reader') this.scroll.dataset.review = String(this.reviewShown); else delete this.scroll.dataset.review;
    this.viewport = viewport; await viewport.mount(query,this.searchScope,this.passageFilter,opening);
    if (sequence !== this.loadSequence) {viewport.dispose(); return;}
    viewport.setSegmentationStatus(segmentationStatus(this.status?.source_status));
    this.scroll.dataset.mounted = 'true'; this.syncToolbar(); this.renderFind(); this.railControls(); await this.refreshRail();
    if (this.focusMode) this.holdFocus(); else if (remembered('kanava-focus')) await this.setFocus(true);
  }
  /** The rail's map covers the whole text: the view's own passages when nothing is found, otherwise every passage fetched apart. */
  private async refreshRail(fresh = false) {
    const edition = this.edition, viewport = this.viewport; if (!edition || !viewport) return;
    if (!this.searching) {
      // The view's index was read as it opened. After a change, the edition's count of reviews made under earlier
      // instructions is read again on its own (a guidelines save or Review again changes it; weak spots T6).
      const earlier = !fresh ? viewport.reviewedBefore : await api<ReadingIndex>(`/editions/${edition.translation_edition_id}/reading-index?query=&scope=all&status=all&items=false`)
        .then(index => ({count: index.reviewed_before ?? 0, changes: index.policy_changes ?? []}));
      if (this.edition !== edition || this.viewport !== viewport || this.searching) return;
      this.railText = {edition: edition.translation_edition_id, items: [...viewport.items], total: viewport.total, earlier};
    } else {
      const index = await api<ReadingIndex>(`/editions/${edition.translation_edition_id}/reading-index?query=&scope=all&status=all`);
      if (this.edition !== edition) return;
      this.railText = {edition: edition.translation_edition_id, items: index.items, total: index.total, earlier: {count: index.reviewed_before ?? 0, changes: index.policy_changes ?? []}};
    }
    this.rail.set(this.railText.items, this.railText.total, this.railText.earlier);
  }
  /** After a change of state the map is read again, once things settle. */
  private scheduleRailRefresh() {clearTimeout(this.railTimer); this.railTimer = window.setTimeout(() => void this.refreshRail(true).catch(() => {}), 1200);}
  /** The rail's toggle: a column collapses to its strip; a strip collapsed by choice returns to its column where one fits,
   * and otherwise opens or closes over the text. */
  private toggleRail() {
    if (this.layout.rail === 'column') { this.rail.open(false); this.layout.railCollapsed = true; return; }
    if (this.layout.railCollapsed && this.layout.railFits) { this.rail.open(false); this.layout.railCollapsed = false; return; }
    this.rail.open(this.rail.node.dataset.open !== 'true');
  }
  private openRail() {
    // Contents shows the rail: a column collapsed by choice comes back where it fits.
    if (this.layout.rail === 'strip' && this.layout.railCollapsed && this.layout.railFits) this.layout.railCollapsed = false;
    else if (this.layout.rail === 'strip') this.rail.open(true);
    const target = this.rail.node.querySelector<HTMLElement>('.rail-heading[aria-current]') ?? this.rail.node.querySelector<HTMLElement>('.rail-heading') ?? this.rail.node.querySelector<HTMLElement>('.rail-map');
    target?.focus({preventScroll: true});
  }
  /** In Read mode the rail holds the reading layout and whether review state shows. */
  /** The rail is the same in every mode: Read's options are in the menu and in Search. */
  private railControls() {this.rail.controls(null);}
  private renderRow(row: Row, unit: ViewUnit) {
    const eid = this.edition!.translation_edition_id;
      const article = el('article', 'segment-row pair-row'); article.classList.toggle('active', this.active === row.segment.segment_id); article.dataset.segment = String(row.segment.segment_id); article.dataset.edition = eid; article.dataset.kind = row.segment.type; article.dataset.ready = String(unit.ready); article.dataset.findings = String(row.findings ?? 0);
      article.setAttribute('aria-label', `Passage ${row.segment.segment_id}`); article.setAttribute('aria-keyshortcuts', passageKeys);
      // A row takes focus only at passage level, from the keyboard, and keeps it through a dialog or the pane; a press never lands on it.
      article.addEventListener('pointerdown', () => article.removeAttribute('tabindex'), {capture: true});
      // The gutter carries the passage's number and state. Its controls serve the pointer; the translation is the passage's one tab stop.
      const rail = el('div', 'segment-rail'), heading = el('div', 'rail-line'), marks = el('div', 'passage-marks'); const number = button(String(row.segment.segment_id).padStart(2, '0'), () => this.activate(row.segment.segment_id), 'segment-number'); number.setAttribute('aria-label', `Select passage ${row.segment.segment_id}`); number.tabIndex = -1;
      const state = glyph('translated'); state.classList.add('passage-state'); state.setAttribute('role', 'img'); heading.append(number, state); marks.append(el('span', 'style-tag')); rail.append(heading, marks);
      const source = el('div', 'source-text tibetan'); source.lang = 'bo'; source.dataset.side = 'source'; source.textContent = row.segment.source_text; source.addEventListener('mouseup', () => void this.activate(row.segment.segment_id).catch(report));
      const targetWrap = el('div', 'target-wrap'); const target = el('div', 'target-text editable'); target.lang = this.edition!.target_language; target.dataset.side = 'target'; target.dataset.placeholder = 'No translation yet.'; target.setAttribute('aria-label', `Translation passage ${row.segment.segment_id}`);
      const status = el('span', 'save-status'); // A draft that only repeats the accepted revision is not a Draft stage (the Reader's rule: unit.draft_ref).
      const passage = new PassageStatus(state, status, stageOf(unit.ready, !!unit.draft_ref, !!row.head), row.draft?.alignment_valid ?? true);
      {
        target.contentEditable = 'true'; target.role = 'textbox'; target.ariaMultiLine = 'true';
        const session = new DraftSession(eid, row, target, passage, () => { if (this.active === row.segment.segment_id) this.activeState = null; article.dataset.ready = 'false'; readyState(article.querySelector('.ready-action'), false); },this.appearance.libraryId); this.sessions.set(row.segment.segment_id, session);
        target.addEventListener('input',()=>{article.dataset.ready = 'false'; readyState(article.querySelector('.ready-action'), false); clearAlignmentHighlight();if(this.active===row.segment.segment_id&&this.inspectorMotion.open)this.inspectorContext.textContent=readText(target)||'Not translated yet';const editor=this.active===row.segment.segment_id&&this.tab==='words'&&this.inspectorMotion.open?this.inspectorBody.querySelector<HTMLElement>('.alignment-editor'):null;if(editor&&!editor.querySelector('.alignment-stale')&&readText(target)!==(this.activeState?.draft?.text??this.activeState?.head?.target_text??'')){editor.replaceChildren(el('p','finding alignment-stale','The translation changed since its words were linked.'),button('Update alignment',()=>this.refreshMapping(row.segment.segment_id),'primary'));}});
        target.addEventListener('kanava:undo', event => void this.undoEdition((event as CustomEvent<boolean>).detail).catch(report));
        target.addEventListener('kanava:next-passage', () => void this.moveEditor(row.segment.segment_id, 1).catch(report));
        target.addEventListener('keydown', event => this.editorKey(event, row.segment.segment_id));
        target.addEventListener('focus', () => { if(this.active!==row.segment.segment_id||!this.activeState)void this.activate(row.segment.segment_id).catch(report); });
        const actions = el('div', 'row-actions'), tools = el('div', 'pair-tools');
        tools.setAttribute('role', 'toolbar'); tools.setAttribute('aria-label', `Passage ${row.segment.segment_id} tools`); tools.setAttribute('aria-keyshortcuts', 'Control+Alt+P Meta+Alt+P');
        // The ring says whether the passage is Ready and opens its Review tab, where Mark Ready is; R marks it from here.
        const ready = pairTool('ready', 'Not Ready', () => this.openTab('review', row.segment.segment_id, eid, '', false)); readyState(ready, unit.ready);
        const map = pairTool('alignment', 'Alignment', () => this.toggleTab('words', row.segment.segment_id, eid, 'alignment'));
        // The tooltips teach the chords that do the same for the active passage.
        ready.dataset.shortcut = this.commands.shortcut('tab.review'); map.dataset.shortcut = this.commands.shortcut('alignment');
        map.setAttribute('aria-expanded', 'false'); map.setAttribute('aria-controls', 'passage-inspector');
        const boundaries = pairTool('boundaries', 'Word boundaries', () => this.editWordBoundaries(row.segment.segment_id, eid));
        boundaries.setAttribute('aria-expanded', 'false'); boundaries.setAttribute('aria-controls', `word-boundaries-${eid}-${row.segment.segment_id}`);
        const style=pairTool('style','Passage style',()=>this.styleMenu(style,session.row,eid));style.removeAttribute('aria-pressed');style.setAttribute('aria-haspopup','menu');style.setAttribute('aria-expanded','false');
        const annotations=pairTool('annotations','Review',()=>this.toggleTab('review',row.segment.segment_id,eid));
        annotations.setAttribute('aria-expanded','false');annotations.setAttribute('aria-controls','passage-inspector');
        const versions=pairTool('versions','History',()=>this.toggleTab('history',row.segment.segment_id,eid));versions.setAttribute('aria-expanded','false');versions.setAttribute('aria-controls','passage-inspector');
        tools.append(boundaries, map, annotations, versions, ready, style); tools.addEventListener('keydown', event => toolbarKey(event, tools, target)); actions.append(status, tools);
        const conflict = button('Resolve save conflict', async () => {
          if (session.failed) { await session.flush(); conflict.hidden = !session.failed && !session.conflicted; return; }
          const modal = dialog('Resolve saved and local text', true);
          const local = el('div', 'translation-preview editable'); local.contentEditable = 'true'; local.role = 'textbox'; local.ariaMultiLine = 'true'; local.setAttribute('aria-label', 'Text to keep'); renderText(local, readText(target), extractMarks(target));
          const state = await api<SegmentState>(`/editions/${eid}/segments/${row.segment.segment_id}`);
          modal.append(el('h3', '', 'Saved text'), el('div', 'translation-preview', state.draft?.text ?? state.head?.target_text ?? ''), el('h3', '', 'Local draft · edit to merge'), local,
            button('Keep this text as a new draft', async () => { session.rebase(state); renderText(target, readText(local), extractMarks(local)); session.changed(); await session.flush(); conflict.hidden = !session.conflicted; if (!session.conflicted) modal.close(); }, 'primary'));
        }, 'recovery'); conflict.hidden = true; target.addEventListener('kanava:save-conflict', () => { conflict.textContent = session.failed ? 'Retry save' : 'Resolve save conflict'; conflict.hidden = false; });
        targetWrap.append(target, actions, conflict);
        const recoveries=this.recoveries.filter(p=>p.editionId===eid&&p.segmentId===row.segment.segment_id&&(!p.library||p.library===this.appearance.libraryId));
        for(const pending of recoveries){
          const differs=pending.attempt||pending.text!==(row.draft?.text??row.head?.target_text??'')||JSON.stringify(pending.marks??[])!==JSON.stringify(row.draft?.marks??row.marks??[])||JSON.stringify(pending.alignment??null)!==JSON.stringify(row.draft?row.draft.alignment:row.head?.alignment??null);
          if(!differs)continue;
          const label='Review recovered local draft'+(recoveries.length>1?(pending.client===clientId?' · this window':' · another window'):'');
          const recover=button(label,()=>{
            const modal=dialog('Recover local draft',true);
            modal.append(el('h3','','Current saved text'),el('div','translation-preview',readText(target)),el('h3','','Local recovery copy'),el('div','translation-preview',pending.text),
              button('Restore as a new draft',async()=>{
                session.conflicted=false;session.recover(pending);await session.flush();
                if(session.conflicted)throw new Error('The saved text changed. Resolve the draft conflict before completing recovery.');
                await forgetPending(pending);recover.remove();modal.close();
              },'primary'));
          },'recovery');recover.dataset.recoveryKey=pending.key;targetWrap.append(recover);
        }
      }
      const header = sourceHeader(row.segment.source_content); if (header) article.append(header);
      const sourceWrap = el('div', 'source-wrap'); sourceWrap.append(sourceObject(source, row.segment.source_content));
      if (this.hasGoldenEvidence()) sourceWrap.append(button('Source readings', () =>
        this.openSourceEvidence(row.segment.segment_id, row.segment.source_text), 'quiet golden-source-link'));
      article.append(rail, sourceWrap, targetWrap); this.syncPairControls(article); if (row.segment.boundary_uncertain) article.title = row.segment.boundary_reason ?? 'Uncertain source boundary'; this.formatRow(article, row.formatting ?? row.segment.initial_formatting); return article;
  }
  private linkDialog() {
    const session = this.active ? this.sessions.get(this.active) : null; if (!session || session.composing) return;
    const selected = capture(session.node); if (!selected || selected.start === selected.end) { notify('Select translation text to link.'); return; }
    const modal = dialog('Edit text link'); const url = input('', 'https://');
    modal.append(field('Link URL', url), button('Apply link', async () => {
      if (!/^(https?:|mailto:)/i.test(url.value)) throw new Error('Use an http, https or mailto link.');
      modal.close(); session.node.focus({preventScroll: true}); restoreSelection(session.node, selected); session.format('createLink', url.value);
    }, 'primary'), button('Remove link', () => { modal.close(); session.node.focus({preventScroll: true}); restoreSelection(session.node, selected); session.format('unlink'); }, 'quiet')); url.focus();
  }
  private undoFlight: Promise<void> | null = null;
  private async undoEdition(redo = false) {
    if (this.undoFlight) await this.undoFlight;
    if (!this.edition || [...this.sessions.values()].some(session => session.composing || session.conflicted)) return;
    const id = undoPassage(this.edition.translation_edition_id, redo); if (id === null) return;
    this.undoFlight = (async () => { await this.viewport?.jump(id); this.sessions.get(id)?.undo(redo); await this.activate(id); })();
    try { await this.undoFlight; } finally { this.undoFlight = null; }
  }
  private async moveFinding(direction: number) {
    const edition = this.edition, viewport = this.viewport; if (!edition || !viewport) return;
    const from = this.active ?? viewport.visibleRange()?.first ?? 0;
    const result = await api<{segment_id: number | null; remaining: number}>(`/editions/${edition.translation_edition_id}/unresolved?after=${from}&direction=${direction}&query=&scope=all&status=ai_findings`);
    if (this.edition !== edition) return;
    if (result.segment_id === null) {notify(result.remaining ? `No ${direction > 0 ? 'later' : 'earlier'} passage with findings.` : 'No passage has findings to review.'); return;}
    await this.goToPassage(result.segment_id, document.activeElement instanceof HTMLElement && document.activeElement.matches('.pair-row'));
  }
  private async moveUnresolved(direction:number,level=false,afterReady?:number) {
    if(!this.edition||!this.viewport||this.unresolvedFlight||[...this.sessions.values()].some(s=>s.composing))return;
    return this.jump(()=>this.nextUnresolved(direction,level,afterReady));
  }
  private pendingPassageEdits() {
    return threadComposing() || [...this.sessions.values()].some(session => session.dirty || session.composing || session.conflicted);
  }
  private async nextUnresolved(direction:number,level:boolean,afterReady?:number) {
    if(!this.edition||!this.viewport)return;
    const original = this.viewport, automatic = afterReady !== undefined;
    const eid=this.edition.translation_edition_id,query=this.searchQuery,scope=this.searchScope,status=this.passageFilter;
    const focused=document.activeElement?.closest<HTMLElement>('[data-segment]');
    const from=afterReady??(focused&&this.scroll.contains(focused)?Number(focused.dataset.segment):this.viewport.segmentId);
    const activation=this.activationIntent, view=this.view;
    const current=()=>this.edition?.translation_edition_id===eid&&this.view===view&&this.searchQuery===query&&this.searchScope===scope&&this.passageFilter===status&&
      (!automatic||this.active===afterReady&&this.activationIntent===activation&&!this.fullscreen&&!this.publishing&&!this.pendingPassageEdits());
    this.unresolvedFlight=true;
    try {
      // Mark Ready has already flushed the work. Yield to any fresh typing while it was saving.
      if (!automatic) await this.flush();
      if (!current()) return;
      const wrap = automatic ? '&wrap=true' + (status !== 'all' ? '&include_index=true' : '') : '';
      const result=await api<{segment_id:number|null;remaining:number;index?:ReadingIndex}>(`/editions/${eid}/unresolved?after=${from}&direction=${direction}&query=${encodeURIComponent(query)}&scope=${scope}&status=${status}${wrap}`);
      if(!current())return;
      let prepared: SegmentState | undefined;
      if (automatic) {
        if (this.viewport !== original) return;
        if (result.segment_id !== null) {
          const next = result.segment_id;
          [prepared] = await Promise.all([
            api<SegmentState>(`/editions/${eid}/segments/${next}`),
            (original.contains(next) || result.index) ? original.prepare(next) : undefined,
          ]);
        }
        if (!current() || this.viewport !== original) return;
        if (result.index && original.replaceIndex(result.index, result.segment_id ?? undefined)) this.renderFind();
        else if (status !== 'all') return;
        if (result.segment_id === null) {
          if (!result.remaining) {this.readyViewComplete = original; this.syncInspector();}
          return true;
        }
      }
      if(result.segment_id===null){if(afterReady===undefined)notify(result.remaining?`No ${direction>0?'later':'earlier'} unresolved passage in these results.`:'No unresolved passages in these results.');return;}
      if(!this.viewport?.contains(result.segment_id))await this.loadRows();
      const viewport=this.viewport;
      if(!current()||!viewport?.contains(result.segment_id))return;
      if (!automatic) await viewport.jump(result.segment_id);
      else if (!this.focusMode || view !== 'editor') await viewport.reveal(result.segment_id, view === 'reader' && viewport.readingLayout === 'source' ? 'source' : 'target', false, true);
      if(!current()||this.viewport!==viewport)return;
      if (automatic) {
        void this.activate(result.segment_id, true, prepared).catch(report);
        if (this.view === 'editor') this.passageLevel(result.segment_id, false);
        return true;
      }
      await this.activate(result.segment_id);
      if(this.active!==result.segment_id||this.viewport!==viewport)return;
      if(this.view==='editor'&&level)this.passageLevel(result.segment_id);
      else if(this.view==='editor'){const target=this.sessions.get(result.segment_id)?.node;if(target){target.focus({preventScroll:true});restoreSelection(target,{start:0,end:0,text:''});}}
    }finally{this.unresolvedFlight=false;}
  }
  private async moveEditor(id: number, direction: number) {
    const next = this.viewport?.neighbour(id, direction); if (!next) return;
    await this.sessions.get(id)?.flush(); this.sessions.get(id)?.node.blur(); await this.viewport?.reveal(next, 'target', direction < 0);
    const node = this.sessions.get(next)?.node; if (!node) return; node.focus({preventScroll: true});
    const offset = direction < 0 ? Array.from(readText(node)).length : 0; restoreSelection(node, {start: offset, end: offset, text: ''});
    await this.activate(next);
  }
  private editorKey(event: KeyboardEvent, id: number) {
    const session = this.sessions.get(id); if (!session || session.composing || event.isComposing || event.keyCode === 229) return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'z' || event.ctrlKey && event.key.toLowerCase() === 'y') { event.preventDefault(); void this.undoEdition(event.shiftKey || event.key.toLowerCase() === 'y').catch(report); return; }
    if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') { const range = capture(session.node); if (range && range.start !== range.end) { event.preventDefault(); event.stopPropagation(); this.linkDialog(); } return; }
    if (event.key === 'Escape' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) { event.preventDefault(); this.bubble.hide(); this.passageLevel(id); return; }
    if (event.key === 'Enter' && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) { event.preventDefault(); void this.moveEditor(id, 1).catch(report); }
    if (['ArrowUp', 'ArrowDown'].includes(event.key) && !event.shiftKey && !event.metaKey && !event.ctrlKey && !event.altKey) {
      const range = capture(session.node); const end = Array.from(readText(session.node)).length;
      if (range && range.start === range.end && (event.key === 'ArrowUp' ? range.start === 0 : range.end === end)) { event.preventDefault(); void this.moveEditor(id, event.key === 'ArrowUp' ? -1 : 1).catch(report); }
    }
  }
  private showAlignedSelection(){
    clearAlignmentHighlight();if(this.sourceEditor||!this.activeState||!this.active)return;const selection=getSelection(),parent=selection?.anchorNode instanceof HTMLElement?selection.anchorNode:selection?.anchorNode?.parentElement;
    const selected=parent?.closest<HTMLElement>('[data-side]'),row=selected?.closest<HTMLElement>('[data-segment]');if(!selected||!row||!this.scroll.contains(row)||Number(row.dataset.segment)!==this.active)return;
    const session=this.sessions.get(this.active);if(session&&(session.dirty||session.composing||session.conflicted||session.sequence!==(this.activeState.draft?.sequence??0)))return;
    const source=row.querySelector<HTMLElement>('[data-side="source"]'),target=row.querySelector<HTMLElement>('[data-side="target"]');if(source&&target)highlightAlignment(this.activeState,source,target,selected);
  }
  private async activate(id: number, render = true, prepared?: SegmentState):Promise<void> {
    const ticket=++this.activationIntent;
    if (!this.edition) return; if (this.selectionSegment !== id || this.selectionEdition !== this.edition.translation_edition_id) this.selected = null; const moved = this.active !== id; this.active = id; this.scroll.querySelectorAll('.segment-row').forEach(row => row.classList.toggle('active', (row as HTMLElement).dataset.segment === String(id)));
    // A selection left in another passage is no longer what Words answers, so it does not stay marked there.
    if (moved) {const chosen = getSelection(), row = this.scroll.querySelector(`.segment-row[data-segment="${id}"]`); if (chosen?.rangeCount && chosen.anchorNode && row && !row.contains(chosen.anchorNode) && this.scroll.contains(chosen.anchorNode)) chosen.removeAllRanges();}
    if (moved && this.focusMode && this.view === 'editor') void this.viewport?.hold(id, this.focusLine(), !!prepared);
    const eid = this.edition.translation_edition_id; const state = prepared ?? await api<SegmentState>(`/editions/${eid}/segments/${id}`); if (ticket!==this.activationIntent||this.active !== id || this.edition?.translation_edition_id !== eid) return;
    const local=this.sessions.get(id);if(local&&((state.draft?.sequence??0)<local.sequence||(state.head?.revision??0)<local.revision))return this.activate(id,render);
    this.activeState = state; this.inspected = state; this.syncToolbar(); this.scheduleRemember();
    this.showAlignedSelection();
    this.syncPairControls();this.syncToolbar();
    // A new passage, or a changed revision, draft or word grouping, renders the tab again; Review and Notes refresh themselves.
    if (render && this.inspectorMotion.open && (this.renderedPanel !== this.binding() || this.renderedState !== stateKey(state) && (this.tab === 'words' || this.tab === 'history'))) await this.renderPanel(!prepared);
    else {
      if (render && this.tab === 'words' && termsKey(state) !== this.renderedTerms) this.refreshWords(true);
      if (render && this.inspectorMotion.open && this.tab !== 'review') this.countWaiting();
      this.syncInspector();
    }
  }
  private formatRow(article: HTMLElement, format: string) {
    article.dataset.format = format;const name=passageStyles.find(([value])=>value===format)?.[1]??format;
    const tag=article.querySelector<HTMLElement>('.style-tag');if(tag){tag.hidden=!styleTags[format];tag.textContent=styleTags[format]??'';tag.dataset.tooltip=`Style · ${name}`;}
    const style=article.querySelector<HTMLElement>('.style-action');if(style)style.dataset.tooltip=`Passage style · ${name}`;
    const rank = /^h([1-5])$/.exec(format)?.[1];
    for (const node of article.querySelectorAll<HTMLElement>('.source-text, .target-text')) {
      if (rank && node.contentEditable !== 'true') { node.setAttribute('role','heading'); node.setAttribute('aria-level',rank); }
      else { node.removeAttribute('aria-level'); if (node.getAttribute('role') === 'heading') node.removeAttribute('role'); }
    }
  }
  private styleMenu(trigger:HTMLButtonElement,row:Row,eid:string) {
    if(this.styles?.trigger===trigger&&this.styles.open){void this.styles.set(false,true);return;}
    this.styles?.dispose();const menu=this.styles=new FloatingPanel(trigger,'Passage style',true);menu.body.classList.add('app-menu','style-menu');
    const current=row.formatting??row.segment.initial_formatting;
    for(const [value,label] of passageStyles){const item=button(label,async()=>{await menu.set(false,true);await this.changeFormatting(value,trigger,row,eid);},'quiet');item.setAttribute('role','menuitemradio');item.setAttribute('aria-checked',String(value===current));menu.body.append(item);}
    // The menu belongs to its passage's place on the page; scrolling dismisses it.
    this.scroll.addEventListener('scroll',()=>{if(this.styles===menu)void menu.set(false);},{once:true,passive:true});void menu.set(true,true);
  }
  private async changeFormatting(value:string,control:HTMLButtonElement,row:Row,eid:string) {
    const edition=this.edition;if(!edition||edition.translation_edition_id!==eid)return;
    const id=row.segment.segment_id,old=row.formatting??row.segment.initial_formatting,version=row.formatting_revision??0;
    if(value===old)return;control.disabled=true;
    try {
      await this.flush();if(this.edition?.translation_edition_id!==eid)return;
      const result=await api<{formatting:string;formatting_revision:number}>(`/sources/${edition.text_version_id}/segments/${id}/formatting`,'PUT',{operation_id:operation(),expected_revision:version,old_formatting:old,new_formatting:value,reason:`Changed passage ${id} style from ${old} to ${value} in the editor.`});
      if(this.edition?.text_version_id!==edition.text_version_id)return;
      const live=this.sessions.get(id)?.row;if(live)Object.assign(live,result);Object.assign(row,result);
      this.viewport?.formatting(id,result.formatting);
      const article=this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);if(article&&this.view==='editor')this.formatRow(article,result.formatting);
      if(this.active===id&&this.activeState)Object.assign(this.activeState,result);
    } finally{control.disabled=false;}
  }
  private syncMarks(row: HTMLElement) {
    const marks=row.querySelector<HTMLElement>('.passage-marks'),id=Number(row.dataset.segment),eid=row.dataset.edition??'';if(!marks)return;
    const findings=Number(row.dataset.findings??0),notes=this.noteCountEdition===eid?this.noteCounts.get(id):undefined,signature=`${findings}:${notes?.total??0}:${notes?.open??0}`;
    if(marks.dataset.signature===signature)return;marks.dataset.signature=signature;marks.querySelectorAll('.passage-mark').forEach(node=>node.remove());
    const mark=(kind:'finding'|'note',count:number,label:string,action:()=>Promise<void>)=>{const control=button('',action,'passage-mark');control.dataset.mark=kind;control.tabIndex=-1;control.setAttribute('aria-label',label);control.dataset.tooltip=label;control.append(glyph(kind),el('span','mark-count',String(count)));control.addEventListener('mousedown',event=>{if(event.button===0)event.preventDefault();});marks.append(control);return control;};
    if(findings)mark('finding',findings,`${count(findings,'finding')} to review`,()=>this.showFindings(id,eid));
    if(notes?.total)mark('note',notes.total,`${count(notes.total,'note')}, ${notes.open} open`,()=>this.showNotes(id,eid)).dataset.open=String(!!notes.open);
  }
  private async showFindings(id:number,eid:string){if(!(this.inspectorMotion.open&&this.tab==='review'&&this.active===id))await this.openTab('review',id,eid);}
  private async showNotes(id:number,eid:string){if(!(this.inspectorMotion.open&&this.tab==='review'&&this.active===id))await this.openTab('review',id,eid);}
  private focusTools(){
    const tools=this.active?this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${this.active}"] .pair-tools`):null;
    if(!tools){notify('Select a passage to reach its tools.');return;}tools.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({preventScroll:true});
  }
  private syncPairControls(only?: HTMLElement) {
    const rows = only ? [only] : [...this.scroll.querySelectorAll<HTMLElement>('.pair-row')];
    for (const row of rows) {
      const id = Number(row.dataset.segment), eid = this.edition?.translation_edition_id;
      const boundaries = this.boundary?.wanted && this.boundary.id === id && this.boundary.eid === eid;
      // A tool is pressed while its tab shows its passage, or is opening for it.
      const open = (tab: InspectorTab, focus?: WordsFocus) => this.tabIntent ? this.tabIntent.tab === tab && this.tabIntent.id === id && this.tabIntent.eid === eid && (focus === undefined || this.tabIntent.focus === focus)
        : this.inspectorMotion.open && this.tab === tab && this.active === id && (focus === undefined || this.wordsFocus === focus);
      const alignment = open('words', 'alignment'), versions = open('history');
      toolState(row.querySelector('.source-word-action'), !!boundaries, boundaries ? 'Close word boundaries' : 'Word boundaries');
      toolState(row.querySelector('.alignment-action'), alignment, alignment ? 'Close alignment' : 'Alignment');
      toolState(row.querySelector('.version-action'), versions, versions ? 'Close history' : 'History');
      const notes=open('review');
      const control=row.querySelector<HTMLElement>('.annotation-action'),count=this.noteCountEdition===eid?this.noteCounts.get(id):undefined;
      toolState(control,!!notes,(notes?'Close review':'Review')+(count?` · ${count.total} ${count.total===1?'note':'notes'}, ${count.open} open`:''));
      if(control){control.dataset.hasNotes=String(!!count?.total);control.dataset.open=String(!!count?.open);}
      this.syncMarks(row);

    }
  }
  /** A passage's tool opens its tab; the same tool again closes the inspector. */
  private async toggleTab(tab: InspectorTab, id: number, eid: string, focus: WordsFocus = '', keyboard?: boolean) {
    if (this.edition?.translation_edition_id !== eid) return;
    const intent = this.tabIntent;
    if (intent ? intent.tab === tab && intent.id === id && intent.eid === eid && intent.focus === focus : this.inspectorMotion.open && this.tab === tab && this.active === id && (!focus || this.wordsFocus === focus)) {await this.closePanel(); return;}
    await this.openTab(tab, id, eid, focus, keyboard);
  }
  /** Opening a tab from the keyboard moves focus to it; passage-level keys leave focus on the passage. */
  private async openTab(tab: InspectorTab, id: number, eid: string, focus: WordsFocus = '', keyboard?: boolean) {
    if (this.edition?.translation_edition_id !== eid) return;
    // A tool takes no focus from the pointer, so a focused tool was used from the keyboard; its tab then takes focus.
    keyboard ??= !!document.activeElement?.closest('.pair-tools, .passage-marks');
    const intent = {tab, id, eid, focus}; this.tabIntent = intent; this.syncPairControls();
    try {
      await this.sessions.get(id)?.flush(); if (this.tabIntent !== intent) return;
      await this.activate(id, false); if (this.tabIntent !== intent || this.edition?.translation_edition_id !== eid) return;
      await this.openInspector(tab, focus);
      if (keyboard && this.inspectorMotion.open && this.tab === tab) this.tabs.get(tab)?.focus({preventScroll: true});
    } finally {if (this.tabIntent === intent) this.tabIntent = null; this.syncPairControls();}
  }
  /** Where each tool lives now: a tab of the passage inspector, a dialog, or a full-screen view. */
  private async openPanel(name: string) {
    if (name === 'glossary' || name === 'guidelines') return this.openFullscreen(name);
    if (name === 'appearance' || name === 'backups' || name === 'dictionaries') return this.openSettings(name);
    if (name === 'processing') return this.openFullscreen('processing');
    if (name === 'notes') {await this.projectNotes(); return;}
    return this.openInspector(name === 'history' ? 'history' : name === 'annotations' || name === 'review' ? 'review' : 'words', name === 'alignment' || name === 'phonetics' || name === 'research' ? name : '');
  }
  private binding() {return `${this.tab}:${this.edition?.translation_edition_id}:${this.active}`;}
  /** Tab content belongs to one project's passage: it goes when the project changes or source editing begins. */
  private clearInspector() {
    this.conversation?.dispose(); this.conversation = null; this.summary = null; this.dropCounter(); this.versionsPane?.dispose(); this.versionsPane = null; this.answers?.dispose(); this.answers = null;
    this.inspectorBody.replaceChildren(); this.renderedPanel = ''; this.renderedState = '';
  }
  private async openInspector(tab: InspectorTab, focus: WordsFocus = '') {
    await this.closeFullscreen(false); await this.closeGlossaryTable(false);
    const ticket = ++this.panelIntent;
    await flushPolicies(); if (ticket !== this.panelIntent) return;
    if (!this.inspector.contains(document.activeElement)) this.returnFocus = document.activeElement as HTMLElement;
    this.tab = tab; this.wordsFocus = tab === 'words' ? focus : '';
    const moving = this.inspectorMotion.set(true); this.keepInspector(tab); this.syncPairControls(); this.syncToolbar();
    await this.renderPanel(); await moving;
  }
  /** Whether this window's inspector is open, and on which tab, kept across a reload (weak spots X4): a reload that
   * returns to a passage opens it again as it was. */
  private keepInspector(tab: InspectorTab | null) {
    try {const key = `kanava-inspector:${this.appearance.libraryId}`; if (tab) sessionStorage.setItem(key, tab); else sessionStorage.removeItem(key);} catch { /* It lasts for this page. */ }
  }
  private keptInspector(): InspectorTab | null {
    try {const tab = sessionStorage.getItem(`kanava-inspector:${this.appearance.libraryId}`); return inspectorTabs.find(([value]) => value === tab)?.[0] ?? null;} catch {return null;}
  }
  private async closePanel(restoreFocus = true) {
    await flushThreadInput();
    this.panelIntent++; this.tabIntent = null; this.dropCounter();
    const focused = this.inspector.contains(document.activeElement);
    const moving = this.inspectorMotion.set(false); this.syncPairControls(); this.syncToolbar(); clearAlignmentHighlight();
    if (restoreFocus && focused) this.returnFocus?.focus({preventScroll: true});
    return moving;
  }
  private async renderPanel(animate = true) {
    if (!this.inspectorMotion.open) return;
    // The count of what waits stays with its passage until it is counted again, so changing tabs never blanks it.
    this.conversation?.dispose(); this.conversation = null; this.versionsPane?.dispose(); this.versionsPane = null; this.answers?.dispose(); this.answers = null;
    const replacement = el('div', 'inspector-body pane-body'); replacement.id = 'inspector-tabpanel'; replacement.setAttribute('role', 'tabpanel'); replacement.setAttribute('aria-labelledby', `inspector-tab-${this.tab}`);
    this.inspectorBody.replaceWith(replacement); this.inspectorBody = replacement;
    if (this.active && this.edition && this.activeState?.segment.segment_id !== this.active) await this.activate(this.active, false);
    if (replacement !== this.inspectorBody || !this.inspectorMotion.open) return;
    const binding = this.binding();
    if (binding !== this.renderedPanel) {
      this.renderedPanel = binding;
      if (animate) requestAnimationFrame(() => {if (replacement.isConnected && replacement.childElementCount && this.inspectorMotion.open) replacement.animate({opacity: [.45, 1]}, motion('fast'));});
    }
    this.renderedState = stateKey(this.activeState); this.answersKey = ''; this.inspector.inert = false; this.inspector.dataset.tab = this.tab; this.syncInspector();
    if (!this.active || !this.edition || !this.activeState) {this.dropCounter(); replacement.append(el('p', 'pane-empty', 'Select a passage to inspect it.')); return;}
    if (this.tab === 'review') {this.dropCounter(); await this.reviewTab(); return;}
    if (this.tab === 'words') this.wordsTab(); else await this.historyTab();
    if (replacement === this.inspectorBody) this.countWaiting();
  }
  /** Words and History count what waits from the passage's conversation too (#403), kept out of sight: hidden and never
   * placed in the page, it marks nothing as seen and does not poll. It counts again when what the conversation shows of
   * the passage changes (activate), when the passage's notes do (refreshNoteCounts), and each time the inspector opens. */
  private countWaiting() {
    const id = this.active, eid = this.edition?.translation_edition_id, state = this.activeState, project = this.project?.project.project_id;
    if (!id || !eid || !state || !project) {this.dropCounter(); return;}
    const key = JSON.stringify([project, eid, id, conversationSignature(state)]);
    if (this.counter && this.counterKey === key) return;
    this.dropCounter();
    const counter = new PassageConversation(this.conversationHost(project, eid, id, false), state);
    counter.root.hidden = true; this.counter = counter; this.counterKey = key;
    void counter.mount();
  }
  private dropCounter() {this.counter?.dispose(); this.counter = null; this.counterKey = '';}
  /** The header names the passage and its translation, the tabs count what each holds, and the footer carries Ready. */
  private syncInspector() {
    const id = this.active, state = this.shownState(id), eid = this.edition?.translation_edition_id;
    this.inspectorTitle.textContent = id ? passageLabel(id) : 'Passage inspector';
    // The translation line follows the text as it is typed.
    const live = id ? this.sessions.get(id)?.node : undefined;
    this.inspectorContext.textContent = live?.isConnected ? readText(live) || 'Not translated yet' : state ? (state.draft?.text ?? state.head?.target_text ?? '') || 'Not translated yet' : '';
    // What waits for you is one count on every tab (#403): the open threads of the passage's conversation, which the
    // Review tab lists and Words and History count out of sight (countWaiting). Nothing shows until it has counted.
    const summary = this.summary?.segmentId === id && this.summary.editionId === eid ? this.summary : null;
    const notes = id && this.noteCountEdition === eid ? this.noteCounts.get(id) : undefined;
    const waiting = summary ? summary.yours + summary.translator + summary.open : 0;
    const counts: Record<InspectorTab, number> = {review: state?.ready ? 0 : waiting, words: 0, history: state?.head?.revision ?? 0};
    // Each count says what it counts where you point at it (#420): the gutter's ◆ counts findings, Review what is open.
    const units: Record<InspectorTab, string> = {review: summary && counts.review ? `${openItems(summary.kinds)} open` : '', words: '',
      history: counts.history ? count(counts.history, 'accepted revision') : ''};
    for (const [tab, control] of this.tabs) {
      const selected = tab === this.tab; control.setAttribute('aria-selected', String(selected)); control.tabIndex = selected ? 0 : -1;
      const badge = control.querySelector<HTMLElement>('.tab-count')!; badge.textContent = counts[tab] ? String(counts[tab]) : '';
      badge.dataset.tooltip = units[tab]; control.setAttribute('aria-label', units[tab] ? `${control.querySelector('.tab-label')!.textContent} · ${units[tab]}` : control.querySelector('.tab-label')!.textContent!);
    }
    const draft = this.tab === 'review' ? state?.ready_draft : null;
    this.readyButton.textContent = draft ? (draft.status === 'needs_links' ? 'Check word links' : 'Accept and mark Ready')
      : state?.ready ? 'Reopen review' : 'Mark Ready';
    this.readyButton.classList.toggle('primary', !state?.ready); this.readyButton.classList.toggle('quiet', !!state?.ready);
    this.syncFoot(state, summary, notes?.open ?? 0);
    const enabled = draft ? draft.status === 'ready' || draft.status === 'needs_links' && !!state?.source_tokens
      : !!(state?.head || (state && this.acceptsOnReady(state)));
    this.readyButton.disabled = !enabled || this.readyFlow.busy(eid, id);
    this.readyButton.title = state && !draft && !state.head && !this.acceptsOnReady(state) ? 'Accept an aligned translation revision before marking Ready.' : '';
    this.pin.hidden = !this.layout.crowded; this.pin.setAttribute('aria-pressed', String(this.layout.pinned));
    this.previous.disabled = !id || !this.viewport?.neighbour(id, -1); this.next.disabled = !id || !this.viewport?.neighbour(id, 1);
    this.edge.setAttribute('aria-valuenow', String(Math.round(this.layout.width)));
  }
  /** The passage state the inspector shows: the active passage's, or, while a save has set that aside to be read again, the one last inspected. */
  private shownState(id = this.active) {return [this.activeState, this.inspected].find(value => value?.segment.segment_id === id) ?? null;}
  /** Where the passage stands, in a heading, and what Mark Ready will do, in a sentence (passage_ready.ts). */
  private syncFoot(state: SegmentState | null, summary: PassageSummary | null, notes: number) {
    const fix = state?.fix, active = !!fix && ['queued', 'running', 'paused', 'blocked', 'failed'].includes(fix.state ?? '');
    const draft = this.tab === 'review' ? state?.ready_draft ?? null : null;
    const {head, sentence, working} = footWords(state, summary, {draft, acceptsOnReady: !!state && this.acceptsOnReady(state), notes,
      complete: !!this.viewport && this.readyViewComplete === this.viewport});
    this.footStanding.textContent = head; this.footStanding.dataset.working = String(working);
    if (this.footSentence.textContent !== sentence) this.footSentence.textContent = sentence;
    this.footStanding.hidden = !head; this.footSentence.hidden = !sentence;
    this.reviseButton.hidden = !!draft || !state?.head || state.ready || active || !fix?.review_event_id;
    this.reviseButton.textContent = fix?.stage === 'fix_limit' ? 'Allow another round' : 'Ask the translator to revise';
    this.fixControl.hidden = !active || !fix?.job_id;
    this.fixControl.textContent = fix?.state === 'paused' ? 'Resume' : fix?.state === 'failed' || fix?.state === 'blocked' ? 'Try again' : 'Pause';
  }
  private async footerReady(advance = true) {
    const id = this.active, state = this.shownState(id); if (!id || !state) return;
    const option = this.tab === 'review' ? state.ready_draft : null;
    if (option && state.draft) {
      if (option.status === 'ready') {
        await this.readyFlow.mark(id, advance, {revision: state.head?.revision ?? 0, sequence: state.draft.sequence,
          alignment_request_id: option.alignment_request_id});
      } else if (option.status === 'needs_links' && state.source_tokens && !this.readyButton.disabled) {
        const eid = this.edition?.translation_edition_id;
        this.readyButton.disabled = true;
        try {
          await this.flush();
          if (!eid || this.edition?.translation_edition_id !== eid || this.active !== id) return;
          // A flush that saved pending edits moved the draft on: ask for links on the draft as it now stands (#374).
          const session = this.sessions.get(id);
          const sequence = Math.max(session?.sequence ?? 0, state.draft.sequence), revision = Math.max(session?.revision ?? 0, state.head?.revision ?? 0);
          await api(`/editions/${eid}/segments/${id}/alignment-proposals`, 'POST', {
            operation_id: operation(), expected_sequence: sequence, expected_parent_revision: revision,
            expected_source_snapshot_id: state.source_tokens.token_snapshot_id,
          });
          if (this.edition?.translation_edition_id === eid && this.active === id) await this.activate(id);
        } finally {this.syncInspector();}
      }
      return;
    }
    // The foot already says what Ready keeps.
    await this.readyFlow.mark(id, advance);
  }
  private togglePin() {this.layout.pinned = !this.layout.pinned;}
  private async stepPassage(direction: number) {
    const id = this.active, next = id ? this.viewport?.neighbour(id, direction) : undefined; if (!next || !this.viewport) return;
    await this.sessions.get(id!)?.flush(); await this.viewport.reveal(next, 'target', direction < 0); await this.activate(next);
  }
  /** The inspector's one width: drag its edge, or focus the edge and use ← and → (Shift for larger steps), Home and End. It is saved as the inspector-width parameter. */
  private resizeEdge(edge: HTMLElement) {
    edge.setAttribute('role', 'separator'); edge.setAttribute('aria-orientation', 'vertical'); edge.setAttribute('aria-label', 'Inspector width'); edge.setAttribute('aria-controls', 'passage-inspector'); edge.tabIndex = 0;
    const limits = () => {const parameter = this.appearance.parameters.find(p => p.key === 'inspector-width'); return [parameter?.minimum ?? 280, parameter?.maximum ?? 640];};
    const clamp = (value: number) => {const [min, max] = limits(); return Math.round(Math.min(max, Math.max(min, value)));};
    const preview = (value: number) => {document.documentElement.style.setProperty('--inspector-width', clamp(value) + 'px'); this.layout.update();};
    edge.addEventListener('pointerdown', event => {
      if (event.button !== 0) return; event.preventDefault(); edge.setPointerCapture(event.pointerId); edge.dataset.dragging = 'true';
      const from = this.layout.width, start = event.clientX;
      const move = (next: PointerEvent) => preview(from + start - next.clientX);
      const end = () => {edge.removeEventListener('pointermove', move); edge.removeEventListener('pointerup', end); edge.removeEventListener('pointercancel', end); delete edge.dataset.dragging; this.appearance.adjust('inspector-width', clamp(this.layout.width));};
      edge.addEventListener('pointermove', move); edge.addEventListener('pointerup', end); edge.addEventListener('pointercancel', end);
    });
    edge.addEventListener('keydown', event => {
      const [min, max] = limits(), step = event.shiftKey ? 64 : 16, width = this.layout.width;
      const value = event.key === 'ArrowLeft' ? width + step : event.key === 'ArrowRight' ? width - step : event.key === 'Home' ? min : event.key === 'End' ? max : null;
      if (value === null) return; event.preventDefault(); this.appearance.adjust('inspector-width', clamp(value));
    });
    document.addEventListener('kanava:after-appearance', () => {const [min, max] = limits(); edge.setAttribute('aria-valuemin', String(min)); edge.setAttribute('aria-valuemax', String(max));});
  }

  /** Review: the passage conversation (passage_conversation.ts). Suggestions keep the draft session's guards. */
  private async reviewTab() {
    const project = this.project!.project.project_id, eid = this.edition!.translation_edition_id, id = this.active!, state = this.activeState!;
    const conversation = new PassageConversation(this.conversationHost(project, eid, id), state);
    this.conversation = conversation;
    if (this.hasGoldenEvidence()) this.inspectorBody.append(button('Golden Edition readings', () =>
      this.openSourceEvidence(id, state.segment.source_text), 'quiet golden-source-link'));
    this.inspectorBody.append(conversation.root);
    if (this.noteIntent) {conversation.show(this.noteIntent); this.noteIntent = '';}
    await conversation.mount();
    if (this.composeIntent && this.conversation === conversation) {const intent = this.composeIntent; this.composeIntent = false; conversation.focusComposer(intent === true ? undefined : intent);}
  }
  /** What a passage's conversation asks of the workbench. Counting out of sight (countWaiting), it marks no words. */
  private conversationHost(project: string, eid: string, id: number, shown = true): ConversationHost {
    return {projectId: project, editionId: eid, libraryId: this.appearance.libraryId, segmentId: id,
      prepare: async () => {await this.flush(); if (this.project?.project.project_id !== project || this.edition?.translation_edition_id !== eid) throw new Error('Draft retained. Reopen its project and edition to send it.');},
      decide: (proposalId, decision) => this.decideSuggestion(id, eid, proposalId, decision),
      useMemory: (recordId, seen) => this.useMemorySuggestion(id, eid, recordId, seen),
      changed: fresh => {
        // A review that arrives while the tab is open updates the counts and the foot. After a save has set the active
        // passage's state aside to be read again, the shown state still follows, so the foot and its controls agree.
        if (this.active !== id || this.edition?.translation_edition_id !== eid) return;
        const newer = (current: SegmentState | null) => !current || current.segment.segment_id !== id
          || (fresh.head?.revision ?? 0) >= (current.head?.revision ?? 0) && (fresh.draft?.sequence ?? 0) >= (current.draft?.sequence ?? 0);
        if (this.activeState?.segment.segment_id === id && newer(this.activeState)) this.activeState = fresh;
        if (newer(this.inspected)) this.inspected = fresh;
        this.syncInspector();
      },
      summarized: summary => {this.summary = summary; this.syncInspector();},
      allNotes: async () => {await this.projectNotes();}, references: async () => {await this.openFullscreen('references');}, notes: this.noteTools(),
      currentPassage: async () => {if (this.edition?.translation_edition_id === eid) await this.viewport?.reveal(id, 'target', false);},
      highlight: shown ? spans => {if (this.active === id && this.edition?.translation_edition_id === eid) this.highlightThread(spans);} : undefined,
      // An answered point changes what the gutter and Contents count.
      answered: () => {if (this.edition?.translation_edition_id === eid) {void this.viewport?.refreshMounted().catch(() => {}); this.scheduleRailRefresh();}}};
  }
  private async decideSuggestion(id: number, eid: string, proposalId: string, decision: 'accept' | 'decline') {
    let session: DraftSession | undefined;
    if (decision === 'accept') {
      session = await this.editableSession(id, eid); await session.flush();
      if (session.conflicted) throw new Error('Resolve the draft conflict before accepting a suggestion.');
      if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session) throw new Error('The edition changed. Reopen this suggestion in its original edition.');
    }
    const result = await api<{draft: Draft | null}>('/proposals/decide', 'POST', {operation_id: operation(), client_id: clientId, proposal_ids: [proposalId], decision});
    if (result.draft && session && this.edition?.translation_edition_id === eid && this.sessions.get(id) === session) {session.replace(result.draft); if (this.active === id) await this.activate(id);}
  }
  /** Translation memory: take one offered earlier wording as a guarded working draft (carry_forward.py). The guards are the
   * draft and revision the suggestion was compared with, as this editor holds them; a newer draft from anywhere else is refused. */
  private async useMemorySuggestion(id: number, eid: string, recordId: string, seen: {sequence: number; revision: number}) {
    const session = await this.editableSession(id, eid); await session.flush();
    if (session.conflicted) throw new Error('Resolve the draft conflict before using the earlier wording.');
    if (this.edition?.translation_edition_id !== eid || this.sessions.get(id) !== session) throw new Error('The edition changed. Reopen this passage in its original edition.');
    if (session.sequence !== seen.sequence || session.revision !== seen.revision) throw new Error('This passage changed since the earlier wording was offered. Check the current wording, then choose again.');
    const draft = await api<Draft>(`/editions/${eid}/segments/${id}/memory-suggestions`, 'POST', {operation_id: operation(), record_id: recordId,
      client_id: clientId, expected_sequence: seen.sequence, expected_parent_revision: seen.revision});
    if (this.edition?.translation_edition_id === eid && this.sessions.get(id) === session) {session.replace(draft); if (this.active === id) await this.activate(id);}
  }
  /** One more round from the foot: the translator revises from the current review's findings and the reviewer checks it. */
  private async requestFix() {
    const id = this.active, eid = this.edition?.translation_edition_id, current = this.shownState(id);
    if (!id || !eid || !current) return;
    const session = this.sessions.get(id);
    if (session) await session.flush();
    if (session?.conflicted || this.edition?.translation_edition_id !== eid || !current.head || !current.fix?.review_event_id) {
      throw new Error('Open the current, accepted revision before requesting a fix.');
    }
    const path = `/editions/${eid}/segments/${id}`, latest = await api<SegmentState>(path);
    if (this.edition?.translation_edition_id !== eid || this.active !== id ||
        latest.head?.revision !== current.head.revision || latest.fix?.review_event_id !== current.fix.review_event_id) {
      throw new Error('The passage or review changed. Open the current review before requesting a fix.');
    }
    this.reviseButton.disabled = true;
    try {
      await api(path + '/fix', 'POST', {operation_id: operation(),
        expected_revision: current.head.revision, expected_draft_sequence: latest.draft?.sequence ?? 0,
        review_event_id: current.fix.review_event_id});
    } finally {this.reviseButton.disabled = false;}
    if (this.project) void this.pollProcessing().catch(report);
    await this.conversation?.refresh();
  }
  /** Pause, resume or retry the passage's correction round. */
  private async controlFix() {
    const fix = this.shownState()?.fix; if (!fix?.job_id) return;
    const action = fix.state === 'paused' ? 'resume' : fix.state === 'failed' || fix.state === 'blocked' ? 'retry' : 'pause';
    await api(`/jobs/${fix.job_id}/control`, 'POST', {action});
    if (this.project) void this.pollProcessing().catch(report);
    await this.conversation?.refresh();
  }
  /** N: the Review tab, with its new thread field focused; with words selected, the note is about them. */
  private async composeThread(id: number, eid: string, anchor?: NoteAnchor | null) {
    if (this.inspectorMotion.open && this.tab === 'review' && this.active === id && this.conversation) {this.conversation.focusComposer(anchor); return;}
    this.composeIntent = anchor ?? true;
    await this.openTab('review', id, eid, '', false);
    if (this.composeIntent && this.conversation && this.active === id) {const intent = this.composeIntent; this.composeIntent = false; this.conversation.focusComposer(intent === true ? undefined : intent);}
  }
  /** A new note in the Review tab, about the words selected in the passage now, if there are any. */
  private async newNote(id: number, eid: string) {
    const live = !!getSelection()?.toString().trim();
    await this.composeThread(id, eid, live ? await this.selectionAnchor(id, eid).catch(() => null) : null);
  }
  /** The selection bubble's Note: the passage the selection is in, with the selected words as the note's anchor. */
  private async noteOnSelection() {
    const id = this.selectionSegment, eid = this.edition?.translation_edition_id;
    if (!id || !eid || this.selectionEdition !== eid) return;
    const anchor = await this.selectionAnchor(id, eid); this.bubble.hide();
    if (this.active !== id) await this.activate(id, false);
    await this.composeThread(id, eid, anchor);
  }
  /** The words selected in a passage as a new note's anchor, checked against the passage as saved: offsets in the
   * Tibetan, or in the translation's working draft or accepted revision. Null when the selection no longer matches. */
  private async selectionAnchor(id: number, eid: string): Promise<NoteAnchor | null> {
    const selected = this.selected, side = this.selectedSide;
    if (!selected || !selected.text.trim() || this.selectionSegment !== id || this.selectionEdition !== eid) return null;
    await this.flush();
    const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`);
    const text = side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    if (this.selectionBase !== text || side === 'target' && !state.draft && !state.head) return null;
    return {side, start: selected.start, end: selected.end, text: selected.text, revision: state.head?.revision ?? null,
      draft_sequence: side === 'target' ? state.draft?.sequence ?? null : null};
  }
  /** Marks the words a thread is about in the active passage, where they still read as they did. */
  private highlightThread(spans: AnchorSpan[] | null) {
    if (typeof Highlight === 'undefined' || !CSS.highlights) return;
    const row = this.active ? this.scroll.querySelector(`[data-segment="${this.active}"]`) : null;
    const ranges = (spans ?? []).flatMap(span => {
      const node = row?.querySelector<HTMLElement>(`[data-side="${span.side}"]`); if (!node) return [];
      const text = readText(node), chars = Array.from(text);
      if (chars.slice(span.start, span.end).join('') !== span.text || span.start >= span.end) return [];
      const range = document.createRange(); range.setStart(...textPoint(node, span.start)); range.setEnd(...textPoint(node, span.end)); return [range];
    });
    if (ranges.length) CSS.highlights.set('kanava-note', new Highlight(...ranges)); else CSS.highlights.delete('kanava-note');
  }
  /** The selection in the active passage. A selection made before the passage's text changed has no counterpart. */
  private wordsSelection(state: SegmentState): WordsSelection | null {
    const selected = this.selected; if (!selected || this.selectionSegment !== this.active || this.selectionEdition !== this.edition?.translation_edition_id) return null;
    const base = this.selectedSide === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    return this.selectionBase === base ? {text: selected.text, side: this.selectedSide, start: selected.start, end: selected.end} : {text: selected.text, side: this.selectedSide, start: -1, end: -1};
  }
  private answersKey = ''; private renderedTerms = '';
  private words(state: SegmentState) {
    const selection = this.wordsSelection(state), answers = selectionAnswers({editionId: this.edition!.translation_edition_id, textVersionId: this.edition!.text_version_id, segmentId: this.active!, state, selection,
      addTerm: (tibetan, english) => this.addTerm(tibetan, english), catalogue: () => this.openSettings('dictionaries').then(() => {}), open: entry => this.openOrigin(entry)});
    this.answersKey = selection ? `${selection.side}:${selection.start}:${selection.end}:${selection.text}` : ''; return answers;
  }
  /** Words leads with what applies to the passage (weak spots E3): the selection, the glossary terms, earlier
   * translations and the word links; the dictionaries, research and phonetics follow. A section with nothing to show is
   * hidden, and every section is named the same way: a noun, with its count. */
  private wordsTab() {
    const state = this.activeState!, answers = this.words(state); this.answers = answers; this.renderedTerms = termsKey(state);
    const groups = state.draft ? state.draft.alignment ?? [] : state.head?.alignment ?? [];
    this.inspectorBody.append(answers.selection, passageTerms(state.terms ?? [], answers.tibetan, answers.english), answers.memory,
      this.wordsSection('alignment', `Alignment · ${count(groups.length, 'link')}`, body => {const editor = el('div', 'alignment-editor'); body.append(editor); this.alignmentPanel(editor);}),
      answers.lookup, this.wordsSection('research', 'Research', body => this.researchPanel(body)), this.phoneticsSection());
    const focus = this.wordsFocus ? this.inspectorBody.querySelector<HTMLElement>(`.words-${this.wordsFocus}`) : null;
    if (focus) requestAnimationFrame(() => {if (focus.isConnected) focus.scrollIntoView({block: this.wordsFocus === 'research' ? 'nearest' : 'start'});});
  }
  /** A Words section that builds its contents the first time it opens. */
  private wordsSection(kind: 'research' | 'alignment' | 'phonetics', label: string, mount: (body: HTMLElement) => void) {
    const details = el('details', `pane-section words-section words-${kind}`), body = el('div', 'words-section-body'); let mounted = false;
    details.append(el('summary', 'pane-section-label', label), body);
    const build = () => {if (details.open && !mounted) {mounted = true; mount(body);}};
    details.addEventListener('toggle', () => {build(); if (details.open) this.wordsFocus = kind; else if (this.wordsFocus === kind) this.wordsFocus = this.inspectorBody.querySelector('.words-alignment[open]') ? 'alignment' : ''; this.syncPairControls();});
    details.open = this.wordsFocus === kind; build(); return details;
  }
  /** Phonetics opens as Alignment and Research do: a section that builds its editor the first time it opens (cohesion C7). */
  private phoneticsSection() {
    const edition = this.edition!, segment = this.active!;
    return this.wordsSection('phonetics', 'Phonetics', body => {
      const root = el('div', 'phonetic-workbench'); body.append(root);
      void phoneticEditor(root, this.appearance.libraryId, edition.source_edition_id, edition.text_version_id, segment, async () => {
        if (this.edition?.translation_edition_id !== edition.translation_edition_id || this.active !== segment) return; await this.viewport?.refresh();}).catch(report);
    });
  }
  private mappingStep(direction: number) {
    if (this.tab !== 'words' || !this.inspectorMotion.open) return;
    const section = this.inspectorBody.querySelector<HTMLDetailsElement>('.words-alignment'); if (!section) return;
    if (!section.open) {section.open = true; section.dispatchEvent(new Event('toggle'));}
    this.inspectorBody.querySelector('.mapping-navigation')?.dispatchEvent(new CustomEvent('kanava-mapping-step', {detail: direction}));
  }
  private scheduleWords() {clearTimeout(this.wordsTimer); this.wordsTimer = window.setTimeout(() => this.refreshWords(), 120);}
  /** A new selection in the active passage replaces the answers, without rebuilding the rest of Words. */
  private refreshWords(termsChanged = false) {
    const state = this.activeState;
    if (!this.inspectorMotion.open || this.tab !== 'words' || !this.answers?.selection.isConnected || !state || state.segment.segment_id !== this.active || !termsChanged && this.selectionSegment !== this.active) return;
    const selection = this.wordsSelection(state), key = selection ? `${selection.side}:${selection.start}:${selection.end}:${selection.text}` : '', moved = key !== this.answersKey;
    if (!moved && !termsChanged) return;
    this.renderedTerms = termsKey(state);
    const previous = this.answers, answers = this.words(state); this.answers = answers;
    previous.selection.replaceWith(answers.selection); previous.memory.replaceWith(answers.memory); previous.lookup.replaceWith(answers.lookup); previous.dispose();
    this.inspectorBody.querySelector('.words-terms')?.replaceWith(passageTerms(state.terms ?? [], answers.tibetan, answers.english));
    // Words for a link are chosen on the passage text itself: an open alignment editor takes the new selection (E3).
    if (selection && moved) this.inspectorBody.querySelector('.alignment-editor')?.dispatchEvent(new Event('kanava-text-selection'));
  }
  private async refreshMapping(id: number) {
    await this.sessions.get(id)?.flush(); await this.activate(id, false);
    if (this.active === id && this.inspectorMotion.open) {this.wordsFocus = 'alignment'; await this.renderPanel();}
  }
  /** Adds a selection as a glossary term: the Glossary view opens with both words in its quick entry. */
  private async addTerm(tibetan: string, english: string) {
    if (!this.project || !this.edition) return;
    const overview = await api<{selected_id: string | null; collections: {id: string; kind: string; editable: boolean; active: boolean}[]}>(`/projects/${this.project.project.project_id}/glossary?edition_id=${this.edition.translation_edition_id}`);
    const destination = overview.collections.find(c => c.id === overview.selected_id && c.kind === 'glossary' && c.editable && c.active);
    if (destination) {
      const key = `kanava-glossary-quick:${this.appearance.libraryId}:${clientId}:${destination.id}`; let quick: {cells?: string[]; attempt?: unknown} | null = null;
      try {quick = JSON.parse(recoveryStorage.getItem(key) ?? 'null');} catch {/* The glossary keeps an unreadable entry for recovery. */}
      if (quick?.attempt || quick?.cells?.some(value => value)) notify('Finish the word already in the glossary’s quick entry, then add this one.', true);
      else recoveryStorage.setItem(key, JSON.stringify({cells: [tibetan, english, '', '', '', '', '', '']}));
    }
    await this.openFullscreen('glossary');
    this.fullscreen?.body.querySelector<HTMLInputElement>('.glossary-quick-fields input[aria-label="English"]')?.focus({preventScroll: true});
  }
  /** History: one timeline of the passage's versions, review rounds and decisions (translation_versions.ts, passage_history.ts). */
  private async historyTab() {
    const eid = this.edition!.translation_edition_id, id = this.active!, state = this.activeState;
    const pane = new TranslationVersionsPane(eid, id, {restore: revision => this.restoreRevision(id, eid, revision)}); this.versionsPane = pane; this.inspectorBody.append(pane.root);
    const events = async () => {
      if (!state || state.segment.segment_id !== id) return;
      const revisions = await api<Revision[]>(`/editions/${eid}/segments/${id}/history`);
      if (this.versionsPane === pane) pane.setEvents(passageEvents([...revisions].sort((a, b) => a.revision - b.revision), state));
    };
    await Promise.all([pane.mount(), events().catch(report)]);
  }

  /** The passage the Appearance preview shows: the active one, or the first in view. */
  private sample() {
    const id = this.active ?? this.viewport?.segmentId, row = id ? this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`) : null;
    const source = row?.querySelector<HTMLElement>('[data-side="source"]'), target = row?.querySelector<HTMLElement>('[data-side="target"]');
    if (!id || !source || !target) return undefined;
    return {label: passageLabel(id), source: readText(source), target: readText(target), phonetic: this.phonetics.get(id)?.output_text ?? ''};
  }
  /** Settings, at a section; a project section shows the open project, or the project asked for. Opened from the Library
   * for one project, or from a Golden Edition, Settings is that place's child and Close returns there. */
  private openSettings(section?: SettingsSection, project?: string) {
    const root = this.fullscreen?.parent ?? this.fullscreen;
    const target = project ?? (section && projectParts[section] ? this.settingsProject() ?? undefined : undefined);
    return this.openFullscreen('settings', {section, project: target, child: root?.name === 'golden' || root?.name === 'source' || (!!project && root?.name === 'library')});
  }
  /** The project Project settings opens: the open project, or the project a Golden Edition place shows. */
  private settingsProject(): string | null {
    const root = this.fullscreen?.parent ?? this.fullscreen;
    if (root?.name === 'golden') return root.project ?? null;
    return this.project?.project.project_id ?? null;
  }
  /** Publication typography has one home, in Publish beside its preview. */
  private async publicationTypography() {await this.goToMode('publish'); if (this.publishing) await this.publication?.openTypography();}
  /** Every setting in one place, one section at a time beside a list of every section, grouped by whom it applies to:
   * one project (the open one, or another chosen in the list), every project in this library, and you. */
  private async settingsPlace(body: HTMLElement, view: PlaceView, section?: SettingsSection) {
    const nav = el('nav', 'settings-nav'), content = el('div', 'settings-content'); nav.setAttribute('aria-label', 'Settings sections');
    body.replaceChildren(nav, content);
    let leave: (() => void) | undefined, ticket = 0, current: SettingsSection | null = null, mounted = false;
    let settings: ProjectSettings | null = null, settingsFor = '';
    const projectHost = el('div', 'settings-project');
    const picker = el('select', 'settings-project-picker'); picker.setAttribute('aria-label', 'Project');
    const fillPicker = () => {
      const chosen = view.project ?? '', listed = this.projects.filter(p => !p.archived || p.project_id === chosen);
      if (chosen && !listed.some(p => p.project_id === chosen)) listed.unshift({project_id: chosen, title: this.project?.project.project_id === chosen ? this.project.project.title : 'This project'} as Project);
      picker.replaceChildren(...[...(chosen ? [] : [{title: 'Choose a project', project_id: ''}]), ...listed].map(p => {const option = el('option', '', p.title); option.value = p.project_id; if (/[ༀ-࿿]/u.test(p.title)) option.lang = 'bo'; return option;}));
      picker.value = chosen; picker.disabled = !listed.length;
    };
    const mountProject = async (id: string) => {
      if (settings && settingsFor === id) return settings;
      settings?.dispose(); settings = null; this.projectSettings = null; settingsFor = id;
      projectHost.replaceChildren(el('p', 'muted', 'Loading project settings…'));
      const detail = await api<ProjectDetail>(`/projects/${id}`);
      if (settingsFor !== id || !view.root.isConnected) return null;
      const root = el('div'), created = new ProjectSettings(root, detail, this.projectSettingsHost());
      projectHost.replaceChildren(root); await created.mount();
      if (settingsFor !== id) {created.dispose(); return null;}
      settings = created; this.projectSettings = created; return created;
    };
    const show = async (next: SettingsSection) => {
      const own = ++ticket, moved = current !== null && current !== next; leave?.(); leave = undefined; current = next; this.settingsSection = next; view.section = next;
      // Another section opens at its top, not at the depth the last one was read to, and with its own save line.
      if (moved) {body.scrollTop = 0; placeSave(view.save, '');}
      for (const link of nav.querySelectorAll<HTMLElement>('[data-section]')) {if (link.dataset.section === next) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');}
      const title = settingsSections.find(([key]) => key === next)![1], panel = el('section', 'settings-panel'), parts = projectParts[next];
      // A project section's own parts are its regions (General, Processing…); other sections are one region each.
      if (!parts) panel.setAttribute('aria-label', title); panel.dataset.section = next;
      if (parts) {
        content.replaceChildren(panel);
        const id = view.project;
        if (!id) panel.append(el('h3', 'settings-title', title), el('p', 'muted', this.projects.length ? 'Choose a project in the list to see its settings.' : 'No projects yet. Start one with New project.'));
        else {panel.append(projectHost); const loaded = await mountProject(id); if (own === ticket) loaded?.only(parts);}
      } else {
        content.replaceChildren(el('h3', 'settings-title', title), panel);
        const done = await this.settingsPanel(next, panel);
        if (own === ticket && view.root.isConnected) leave = done; else done?.();
      }
      if (mounted && own === ticket && !this.restoring) this.remember();
    };
    for (const group of settingsGroups) {
      const box = el('div', 'settings-group'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', group.title);
      box.append(el('p', 'settings-group-title', group.title));
      if (group.group === 'project') box.append(picker);
      for (const [key, title] of group.sections) {
        if ((key === 'access' || key === 'agents') && !hostedAccount) continue;
        const link = button(title, () => show(key), 'quiet settings-link'); link.dataset.section = key; box.append(link);
      }
      nav.append(box);
    }
    picker.onchange = async () => {
      const id = picker.value; if (!id || id === view.project) return;
      view.project = id; fillPicker(); await show(current && projectParts[current] ? current : 'general');
    };
    fillPicker();
    this.settingsShow = show; this.settingsRefreshPicker = fillPicker;
    this.settingsReload = async () => {
      if (!view.root.isConnected) return;
      await this.reloadLibrary(); fillPicker();
      const id = view.project, parts = current ? projectParts[current] : undefined, old = settings;
      if (!parts) return;
      if (!id || !old || settingsFor !== id) {await show(current!); return;}
      // The section stays on screen while its new state loads beside it, hidden, then changes at once where it was.
      const own = ticket, detail = await api<ProjectDetail>(`/projects/${id}`);
      if (own !== ticket || settingsFor !== id || settings !== old || !view.root.isConnected) return;
      const root = el('div'), created = new ProjectSettings(root, detail, this.projectSettingsHost());
      root.hidden = true; projectHost.append(root); await created.mount();
      if (own !== ticket || settingsFor !== id || settings !== old || !view.root.isConnected) {created.dispose(); root.remove(); return;}
      created.only(parts); old.dispose(); settings = created; this.projectSettings = created;
      for (const node of [...projectHost.children]) if (node !== root) node.remove();
      root.hidden = false;
    };
    view.dispose = () => {
      leave?.(); leave = undefined; ticket++; settings?.dispose(); settings = null; this.projectSettings = null;
      if (this.settingsShow === show) {this.settingsShow = null; this.settingsReload = null; this.settingsRefreshPicker = null;}
    };
    await show(section ?? this.settingsSection ?? (view.project ? 'general' : 'appearance')); mounted = true;
  }
  private async settingsPanel(section: SettingsSection, panel: HTMLElement): Promise<(() => void) | undefined> {
    const saveAppearance = () => {void this.appearance.save().catch(report);};
    if (section === 'appearance') {await this.appearance.viewPanel(panel, this.sample(), this.project && this.edition ? () => this.publicationTypography() : undefined); return saveAppearance;}
    if (section === 'workspace') {workspacePanel(panel, this.appearance); return saveAppearance;}
    if (section === 'models') {await modelsPanel(panel); return;}
    if (section === 'ai-review') return this.aiReviewPanel(panel);
    if (section === 'dictionaries') {await new DictionaryPane().mount(panel); return undefined;}
    if (section === 'backups') {await this.flush(); await new BackupPane().mount(panel, () => this.flush(true)); return undefined;}
    if (section === 'agents') {await agentAccessPanel(panel); return undefined;}
    keyboardHelp(this.commands, panel); return undefined;
  }
  /** The project's notes; choosing a thread opens its passage's Review tab. */
  private projectNotes() {return this.openFullscreen('notes');}
  private async notesPlace(body: HTMLElement, view: PlaceView) {
    if (!this.project || !this.edition) return;
    const project = this.project.project.project_id, edition = this.edition, root = el('section', 'notes-workbench'); body.replaceChildren(root);
    const pane = new ThreadPane(root, {projectId: project, editionId: edition.translation_edition_id, libraryId: this.appearance.libraryId, segmentId: null, notes: this.noteTools(),
      prepare: async () => {await this.flush(); if (this.project?.project.project_id !== project || this.edition?.translation_edition_id !== edition.translation_edition_id) throw new Error('Draft retained. Reopen its project and edition to send it.');},
      allNotes: async () => {}, references: async () => {await this.openFullscreen('references', {child: true});}, navigate: note => this.jump(async () => {await this.closeFullscreen(false); await this.showNote(note);})});
    this.threadPane = pane; view.dispose = () => {pane.dispose(); if (this.threadPane === pane) this.threadPane = null;}; await pane.mount();
  }
  /** References: the project's bibliography and its witnesses, the sources its notes cite. */
  private async referencesPlace(body: HTMLElement, view: PlaceView, kind: 'bibliography' | 'witness') {
    if (!this.project || !this.edition) return;
    const tools = this.noteTools(), choices = el('div', 'segmented'), content = el('div', 'references-list');
    choices.setAttribute('role', 'group'); choices.setAttribute('aria-label', 'References');
    let ticket = 0;
    const show = async (next: 'bibliography' | 'witness') => {
      const own = ++ticket; view.section = next === 'witness' ? 'witnesses' : 'bibliography';
      for (const choice of choices.querySelectorAll<HTMLElement>('[data-kind]')) choice.setAttribute('aria-pressed', String(choice.dataset.kind === next));
      content.replaceChildren(); content.setAttribute('aria-label', next === 'witness' ? 'Witnesses' : 'Bibliography');
      await tools.mountResources(content, next);
      // Adding to the list is the place's own action, in its header beside the list it adds to.
      if (own === ticket) {view.actions.querySelector('.references-new')?.remove(); const create = content.querySelector<HTMLElement>('.references-new'); if (create) choices.after(create);}
      if (own === ticket && view.root.isConnected && this.fullscreen === view && !this.restoring && view.root.dataset.mounted) this.remember();
    };
    for (const [value, label] of [['bibliography', 'Bibliography'], ['witness', 'Witnesses']] as const) {const choice = button(label, () => show(value), 'segment'); choice.dataset.kind = value; choices.append(choice);}
    content.setAttribute('role', 'region');
    view.actions.prepend(choices); body.replaceChildren(content);
    const golden = this.project.golden_versions?.length ? el('p', 'muted references-golden', 'Collation witnesses for the Golden Edition are in its Sources view.') : null;
    if (golden) body.append(golden);
    this.referencesShow = show; view.dispose = () => {ticket++; if (this.referencesShow === show) this.referencesShow = null;};
    await show(kind); view.root.dataset.mounted = 'true';
  }
  /** Edit source: the project's source draft, resumed, or started from the source edition the text reads. */
  private async editSource() {
    if (!this.project || !this.edition || this.project.project.archived) return;
    await this.openFullscreen('source');
  }
  private async sourceDraft(): Promise<SourceDraftState> {
    const project = this.project!, edition = this.edition!;
    const drafts = await api<SourceDraftState[]>(`/projects/${project.project.project_id}/source-drafts`);
    const source = project.source_editions.find(s => s.source_edition_id === edition.source_edition_id) ?? project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id);
    const editing = drafts.filter(d => d.state === 'editing');
    const pending = editing.find(d => source && [d.parent_source_edition_id, d.working_source_edition_id].includes(source.source_edition_id)) ?? editing[0];
    if (pending) return pending;
    if (!source) throw new Error('This project has no source edition to edit.');
    return api<SourceDraftState>(`/source-editions/${source.source_edition_id}/drafts/open`, 'POST', {operation_id: operation(), base_text_version_id: source.active_text_version_id});
  }
  private async startSourceDraft(draft: SourceDraftState, passage?: number) {
    if (!this.project || draft.project_id !== this.project.project.project_id) return;
    await this.openFullscreen('source', {draft, passage});
  }
  /** The source editor, in its place over the text. Close keeps the draft; Finish and Abandon end it. */
  private async sourcePlace(body: HTMLElement, view: PlaceView, options: PlaceOptions) {
    const project = this.project!, workspace = el('div', 'source-edit-workspace'); body.replaceChildren(workspace);
    const draft = options.draft ?? await this.sourceDraft(); if (this.fullscreen !== view) return;
    const source = project.source_editions.find(s => s.source_edition_id === draft.parent_source_edition_id);
    const context = view.root.querySelector<HTMLElement>('.pane-context'); if (context && source) context.textContent = `${project.project.title} · ${source.name}`;
    const edition = project.editions.find(e => e.source_edition_id === draft.parent_source_edition_id && e.text_version_id === draft.base_text_version_id && e.purpose === 'readable') ?? this.edition!;
    this.sourceEditor?.dispose();
    const editor = new SourceEditor(workspace, draft, edition, this.appearance.libraryId, () => this.endSourceEdit(), () => this.rememberView());
    this.sourceEditor = editor; this.rememberView();
    // The source is edited in Translate's typography, whichever mode is under it, and follows Settings while it is open.
    const typography = () => this.appearance.scope(view.root, 'editor'); typography(); document.addEventListener('kanava:after-appearance', typography);
    view.dispose = () => {document.removeEventListener('kanava:after-appearance', typography); void editor.flush().catch(report).finally(() => editor.dispose()); if (this.sourceEditor === editor) {this.sourceEditor = null; this.rememberView();}};
    // Where the draft stands is the place's save line, in its header.
    if (view.save) {const status = editor.statusNode; status.classList.add('place-save'); view.save.replaceWith(status); view.save = status;}
    await editor.mount(options.passage);
  }
  /** A mode from anywhere: places over the text close first, then the text shows in that mode. */
  private async goToMode(view: Mode) {
    if (!this.project || !this.edition) return;
    const current = view === 'publish' ? this.publishing : this.view === view && !this.publishing;
    if (this.glossaryTable) await this.closeGlossaryTable(current);
    if (this.fullscreen) await this.closeFullscreen(current);
    if (current) {if (!this.restoring && !this.jumping) this.remember(); return;}
    if (view === 'publish') await this.publish(); else await this.switchView(view);
  }
  /** Read's options, from the menu or Search: the reading layout and whether each passage's review state shows. */
  private setReadingLayout(layout: keyof typeof layouts) {this.viewport?.setLayout(layout); this.syncChecks();}
  private setReviewShown(shown: boolean) {
    this.reviewShown = shown; this.viewport?.setReview(shown); this.syncChecks();
    try { recoveryStorage.setItem('kanava-reader-review', String(shown)); } catch { /* The choice lasts for this window. */ }
  }
  /** Opens a note's passage at its Notes tab. */
  private async showNote(note: Note) {
    await this.navigateNote(note); if (!note.segment_id || this.edition?.text_version_id !== note.text_version_id) return;
    const root = note.parent_annotation_id ?? note.annotation_id;
    if (this.inspectorMotion.open && this.tab === 'review' && this.active === note.segment_id && this.conversation) {this.conversation.show(root); return;}
    this.noteIntent = root; await this.openInspector('review');
  }

  private scrollAnchor() {
    const bounds = this.scroll.getBoundingClientRect(), row = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(node => node.getBoundingClientRect().bottom > bounds.top);
    return row ? {id: Number(row.dataset.segment), top: row.getBoundingClientRect().top - bounds.top, scroll: this.scroll.scrollTop} : null;
  }
  /** Places take the text area, each with one header: what it is, whose it is, and Close. A place opened from inside
   * another is its child: the header names the parent, and Close, Esc and Back return there, as it was. A first place
   * closes back to the same passage, selection and place in the text. A place for the project needs that project open. */
  private async openFullscreen(name: View, options: PlaceOptions = {}): Promise<boolean> {
    if (projectPlaces.has(name) && (!this.project || !this.edition)) return false;
    const project = name === 'settings' ? options.project ?? this.settingsProject() ?? undefined : name === 'golden' ? options.project : undefined;
    const top = this.fullscreen;
    // A child opens over the place it came from, one level deep; a first place replaces whatever places are open.
    const child = !!options.child && !!top && top.name !== name && name !== 'golden' && name !== 'library';
    const already = () => this.fullscreen?.name === name && this.fullscreen.project === project && !options.draft &&
      (!options.golden || (options.golden.preparationId && this.fullscreen.preparation === options.golden.preparationId));
    if (already()) {
      if (options.section) await this.placeSection(options.section);
      this.fullscreen!.root.focus({preventScroll: true}); if (!this.restoring && !this.jumping) this.remember(); return true;
    }
    // A view still fading out goes at once; the new view takes over what it was to restore.
    const leaving = this.leaving; if (leaving) {leaving.root.remove(); this.leaving = null;}
    if (name === 'settings' || name === 'golden' || name === 'source') await this.flush(); else await flushPolicies();
    await this.closeGlossaryTable(false);
    if (already()) {this.fullscreen!.root.focus({preventScroll: true}); return true;}
    const switchingToGolden = name === 'golden' && !!this.project;
    const returnTo = switchingToGolden && this.project && this.edition ? {title: this.project.project.title, link: {project: this.project.project.project_id,
      edition: this.edition.translation_edition_id, view: this.publishing ? 'publish' as const : this.view, passage: this.active}} : undefined;
    const parent = child ? (this.fullscreen!.parent ?? this.fullscreen!) : undefined;
    // A child replaces another child; the place under both stays as it was.
    if (child && this.fullscreen!.parent) await this.disposePlace(this.fullscreen!);
    const previous = child ? null : this.fullscreen ?? leaving;
    const anchor = switchingToGolden ? null : parent ? parent.anchor : previous ? previous.anchor : this.scrollAnchor();
    const focus = switchingToGolden ? null : parent ? document.activeElement as HTMLElement | null : previous ? previous.focus : document.activeElement as HTMLElement | null;
    const inspector = !switchingToGolden && (parent ? parent.inspector : previous ? previous.inspector : this.inspectorMotion.open);
    const chosen = parent ? getSelection() : null, selection = chosen?.rangeCount ? chosen.getRangeAt(0).cloneRange() : null;
    // Opening over the text, or opening a child, adds a history entry, so Back closes it; switching places replaces the entry.
    const push = (child || !previous) && parent?.name !== 'golden' && options.history !== false && !this.restoring && !this.jumping;
    const pushed = child ? push : previous ? previous.pushed : push;
    if (child) {parent!.root.hidden = true; parent!.root.inert = true;}
    else if (this.fullscreen) await this.closeFullscreen(false, true); else if (!leaving) this.appearance.retainCaret();
    if (switchingToGolden) {
      this.loadSequence++;
      await this.closePanel(false);
      await this.appearance.setContext(null, 'reader').catch(report);
      this.showLibraryHome();
    }
    const title = placeTitles[name];
    const context = name === 'library' || name === 'settings' || name === 'golden' ? '' : this.project?.project.title ?? '';
    const close = () => this.closePlace();
    const {header, actions, titles, save} = placeHeader(title, context, close, parent ? {title: placeTitles[parent.name], back: close} : returnTo ? {title: returnTo.title, back: close} : undefined);
    const root = el('section', 'fullscreen-view'), body = el('div', 'pane-body fullscreen-body');
    root.dataset.view = name; root.setAttribute('role', 'region'); root.setAttribute('aria-label', title); root.tabIndex = -1;
    // A workspace (Edit source, a Golden Edition) takes the whole width; the Library's table sets its own (libraryPlace).
    root.dataset.width = name === 'source' || name === 'golden' ? 'full' : 'form';
    if (name === 'glossary') {const info = iconButton('info', 'About Glossary', () => {body.querySelector('.glossary-pane')?.dispatchEvent(new Event('glossary:help'));}); info.classList.add('glossary-info'); info.setAttribute('aria-pressed', 'false'); info.setAttribute('aria-expanded', 'false'); actions.prepend(info);}
    root.append(header, body);
    const view: PlaceView = {name, root, body, actions, save, project, preparation: options.golden?.preparationId, inspector, focus, anchor, parent, pushed, depth: previous?.depth ?? 0, selection, returnTo};
    // What the place's content says about its own unsaved or unapplied work shows in the header (client.ts announceSave).
    root.addEventListener('kanava:place-save', event => {const {text, state} = (event as CustomEvent<PlaceSave>).detail; placeSave(view.save, text, state);});
    this.fullscreen = view;
    this.top.inert = this.scroll.inert = true; this.top.setAttribute('aria-hidden', 'true'); this.scroll.setAttribute('aria-hidden', 'true'); void this.syncPublish();
    if (this.inspectorMotion.open) void this.inspectorMotion.set(false);
    this.main.append(root); this.syncToolbar();
    if (!previous && !child) root.animate({opacity: [0, 1], transform: ['translateY(4px)', 'translateY(0)']}, motion());
    if (name === 'golden') {
      const subtitle = el('p', 'pane-context');
      titles.append(subtitle);
      view.dispose = prepareGoldenEdition(body, actions, subtitle, {...this.goldenHost(), showProject: id => {
        if (this.fullscreen === view && id && view.project !== id) {view.project = id; this.remember();}
      }}, options.golden);
    } else await this.mountPlace(view, options);
    if (this.fullscreen === view && !root.contains(document.activeElement)) root.focus({preventScroll: true});
    if (this.fullscreen === view && options.history !== false && !this.restoring && !this.jumping) {this.remember(push); if (push) view.depth = this.depth;}
    return true;
  }
  /** What a place shows; drawn again when the edition it shows changes. */
  private async mountPlace(view: PlaceView, options: PlaceOptions = {}) {
    const {name, body, actions} = view;
    if (name === 'library') {view.dispose = () => {this.libraryBrowser?.dispose(); this.libraryBrowser = null;}; await this.libraryPlace(body, actions);}
    else if (name === 'settings') await this.settingsPlace(body, view, isSettingsSection(options.section) ? options.section : undefined);
    else if (name === 'notes') await this.notesPlace(body, view);
    else if (name === 'processing') await this.processingPanel(body);
    else if (name === 'search') await this.searchPlace(body, view);
    else if (name === 'references') await this.referencesPlace(body, view, options.references ?? (options.section === 'witnesses' ? 'witness' : 'bibliography'));
    else if (name === 'source') await this.sourcePlace(body, view, options);
    else if (name === 'glossary' || name === 'guidelines') await this.policyPanel(body, name);
  }
  /** A section of the place on screen: Settings' sections, or References' lists. */
  private async placeSection(section: string) {
    const view = this.fullscreen; if (!view) return;
    if (view.name === 'settings' && isSettingsSection(section)) await this.settingsShow?.(section);
    else if (view.name === 'references' && (section === 'bibliography' || section === 'witnesses')) await this.referencesShow?.(section === 'witnesses' ? 'witness' : 'bibliography');
  }
  /** Places that show the bar's edition are drawn again for the edition it now shows. */
  private async refreshEditionPlaces() {
    for (const view of [this.fullscreen?.parent, this.fullscreen]) if (view && editionPlaces.has(view.name)) {
      view.dispose?.(); view.dispose = undefined; view.body.replaceChildren(); if (view.name === 'glossary') this.glossaryPane = null;
      await this.mountPlace(view, {section: view.section});
    }
  }
  private async disposePlace(view: PlaceView) {
    view.dispose?.(); view.dispose = undefined; view.root.remove();
    if (view.name === 'glossary') this.glossaryPane = null;
  }
  /** Close, Esc and Back, one level: a child returns to the place it was opened from, a first place to the text. */
  private async closePlace(fromHistory = false) {
    const view = this.fullscreen; if (!view) return;
    // Opening it added a history entry: the place closes at once, and Back takes the entry away; the popstate that follows
    // finds the window already as the entry says.
    const state = (history.state as Visit | null)?.kanava?.surface;
    const ours = !!state && (view.parent ? state.child === view.name : state.place === view.name && !state.child);
    const back = !fromHistory && view.pushed && ours && this.depth > 0 && this.depth === view.depth;
    if (back) {this.skipPop++; history.back();}
    if (!view.parent) {
      this.closingPlace = true; try {await this.closeFullscreen();} finally {this.closingPlace = false;}
      // A Golden Edition started from a text closes back to that text, at its passage.
      if (view.returnTo && !this.fullscreen && !this.project) await this.openBookmark(view.returnTo.link).catch(report);
      if (!fromHistory && !back && !this.restoring) this.remember(); return;
    }
    await flushPolicies(); if (this.fullscreen !== view) return;
    const parent = view.parent; await this.disposePlace(view);
    parent.root.hidden = false; parent.root.inert = false; this.fullscreen = parent; this.syncToolbar();
    if (parent.name === 'settings') await this.settingsReload?.();
    // Focus and the selection go back to where they were in the parent, as the source editor's caret.
    const range = view.selection?.startContainer.isConnected && parent.root.contains(view.selection.startContainer) ? view.selection : null;
    const start = range ? range.startContainer instanceof HTMLElement ? range.startContainer : range.startContainer.parentElement : null;
    const target = (view.focus?.isConnected && parent.root.contains(view.focus) ? view.focus : null) ?? start?.closest<HTMLElement>('[contenteditable="true"]') ?? parent.root;
    target.focus({preventScroll: true});
    if (range) {const current = getSelection(); current?.removeAllRanges(); current?.addRange(range);}
    if (!fromHistory && !back && !this.restoring) this.remember();
  }
  /** Shows exactly these places over the text, as a link, a reload, Back or Forward ask; history is left as it is. */
  private async applySurface(target: Surface | null) {
    const top = this.fullscreen, root = top?.parent ?? top;
    if (!target) {if (top && root?.name !== 'golden') {if (top.parent) await this.closePlace(true); if (this.fullscreen) await this.closeFullscreen();} return;}
    // The section and the other project belong to whichever place is Settings, or else to the first place.
    const forChild = target.child === 'settings', rootOptions = forChild ? {} : {section: target.section, project: target.of};
    if (!root || root.name !== target.place || (!forChild && target.of && root.project !== target.of)) {
      if (!await this.openFullscreen(target.place, {...rootOptions, history: false})) return;
    } else {
      if (top !== root && top?.name !== target.child) await this.closePlace(true);
      if (!forChild && target.section && root.section !== target.section) await this.placeSection(target.section);
    }
    const now = this.fullscreen, child = now?.parent ? now : null;
    if (target.child && child?.name !== target.child) await this.openFullscreen(target.child, {child: true, history: false, ...(forChild ? {section: target.section, project: target.of} : {})});
    else if (!target.child && child) await this.closePlace(true);
  }
  private async closeFullscreen(restore = true, switching = false) {
    let view = this.fullscreen; if (!view) return;
    await flushPolicies(); if (this.fullscreen !== view) return;
    // A child goes at once; the place under it closes as a first place does.
    if (view.parent) {const parent = view.parent; await this.disposePlace(view); parent.root.hidden = false; this.fullscreen = view = parent;}
    view.dispose?.(); view.dispose = undefined;
    this.fullscreen = null; this.glossaryPane = null; view.root.inert = true; this.syncModes();
    if (view.name === 'golden' && !this.jumping && !this.restoring) this.remember();
    // Closed by anything but Close (a project opened from it, a mode chosen), it leaves no entry that would open it again.
    else if (!switching && !this.closingPlace && !this.jumping && !this.restoring && (history.state as Visit | null)?.kanava?.surface) this.remember();
    // The text comes back at once, with its place, caret and focus; the view fades out over it, inert.
    const fade = restore ? view.root.animate({opacity: [1, 0], transform: ['translateY(0)', 'translateY(3px)']}, motion('fast')).finished.catch(() => {}) : null;
    if (restore) this.leaving = view;
    // Over Publish, the place closes back to Publish, where it was.
    if (!switching && this.publishing) {
      await this.syncPublish();
      const publish = this.publication?.root;
      if (restore && publish && !this.fullscreen) (view.focus?.isConnected && publish.contains(view.focus) ? view.focus : publish).focus({preventScroll: true});
    } else if (!switching) {
      this.top.inert = this.scroll.inert = false; this.top.removeAttribute('aria-hidden'); this.scroll.removeAttribute('aria-hidden');
      // A place may have changed the text's instructions (Guidelines, Glossary): Contents reads its count again.
      if (this.viewport) this.scheduleRailRefresh();
      if (restore) {
        const anchor = view.anchor, row = anchor ? this.scroll.querySelector<HTMLElement>(`[data-segment="${anchor.id}"]`) : null;
        if (anchor && row) this.scroll.scrollTop += row.getBoundingClientRect().top - this.scroll.getBoundingClientRect().top - anchor.top; else if (anchor) this.scroll.scrollTop = anchor.scroll;
        if (!this.appearance.restoreCaret() && view.focus?.isConnected && !view.focus.closest('[inert]')) view.focus.focus({preventScroll: true});
        else if (!this.project) this.scroll.querySelector<HTMLElement>('.library-home')?.focus({preventScroll: true});
      } else document.dispatchEvent(new CustomEvent('kanava:retain-selection', {detail: null}));
    }
    await fade;
    view.root.remove(); if (this.leaving === view) this.leaving = null; this.syncToolbar();
    // A view opened while this one faded out has taken over.
    if (switching || this.fullscreen || !restore || this.publishing) return;
    if (view.inspector && this.active) {await this.inspectorMotion.set(true); await this.renderPanel(); this.syncPairControls();}
  }
  private disposeBoundaries() {
    this.styles?.dispose(); this.styles = null;
    const slot = this.boundary; if (!slot) return;
    if (slot.wanted) slot.editor?.persist(); slot.editor?.restore(); slot.disclosure.dispose(); this.boundary = null; this.syncPairControls();
  }
  private async closeWordBoundaries(slot = this.boundary, persist = true) {
    if (!slot) return;
    // Leaving saves the changes, as Done does; if that fails they stay in local recovery.
    if (persist) { slot.editor?.persist(); try { await slot.editor?.finish(); } catch (error) { report(error); } }
    slot.wanted = false;
    const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${slot.id}"]`), line = row?.querySelector<HTMLElement>('[data-side="source"]');
    if (slot.disclosure.node.contains(document.activeElement) || line?.contains(document.activeElement)) row?.querySelector<HTMLElement>('.source-word-action')?.focus({preventScroll: true});
    slot.editor?.restore(); if (row) this.formatRow(row, row.dataset.format ?? 'body');
    this.viewport?.preserveLayout(); this.syncPairControls();
    await slot.disclosure.set(false);
    if (!slot.wanted) {slot.disclosure.dispose(); if (this.boundary === slot) this.boundary = null;}
  }
  private async editWordBoundaries(id: number, eid: string) {
    if (this.edition?.translation_edition_id !== eid || this.sourceEditor) return;
    const previous = this.boundary;
    if (previous?.id === id && previous.eid === eid && previous.wanted) {await this.closeWordBoundaries(previous); return;}
    if (previous) void this.closeWordBoundaries(previous);
    const slot = {id, eid, disclosure: new PairDisclosure(`word-boundaries-${eid}-${id}`), wanted: true, editor: undefined as ReturnType<typeof wordBoundaries> | undefined};
    this.boundary = slot; this.syncPairControls();
    const control = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .source-word-action`);
    control?.setAttribute('aria-busy', 'true');
    try {
      const session = await this.editableSession(id, eid); await session.flush();
      if (session.conflicted) throw new Error('Resolve the translation draft before changing its word grouping.');
      if (this.boundary !== slot || !slot.wanted) return;
      await this.activate(id,false);
      if(this.boundary!==slot||!slot.wanted||this.edition?.translation_edition_id!==eid)return;
      // Boundary editing owns its snapshot independently of the currently
      // focused inspector. A simultaneous Alignment load may supersede activation.
      // An editor cancelled meanwhile takes up no recovery copy, which stays for the window that opens it.
      const wanted = () => this.boundary === slot && slot.wanted && this.edition?.translation_edition_id === eid;
      const state=await api<SegmentState>(`/editions/${eid}/segments/${id}`); if (!wanted()) return;
      const recovery=await boundaryRecovery(`kanava-word-boundaries:${this.appearance.libraryId}:${eid}:${id}`, wanted);
      if (!wanted()) return;
      const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`), source = row?.querySelector<HTMLElement>('[data-side="source"]');
      if (!row || !source) return;
      slot.editor = wordBoundaries(source, state, recovery, async (boundaries, reason) => {
        await session.flush(); if (session.conflicted) throw new Error('Resolve the translation draft before saving word boundaries.');
        const result = await api<{draft: Draft}>(`/editions/${eid}/segments/${id}/source-tokens`, 'POST', {
          operation_id: operation(), client_id: clientId, expected_sequence: state.draft?.sequence ?? 0,
          expected_parent_revision: state.head?.revision ?? 0, expected_source_snapshot_id: state.source_tokens?.token_snapshot_id ?? null,
          expected_preference_version: state.source_token_preference_version, boundaries, reason});
        session.replace(result.draft);
        if (this.boundary === slot && this.edition?.translation_edition_id === eid && this.active === id) {await this.activate(id, false); await this.openInspector('words', 'alignment');}
        notify('Word grouping saved. Check the word links before accepting the revision.');
      }, () => {void this.closeWordBoundaries(slot, false);});
      slot.disclosure.content.append(slot.editor.node); row.append(slot.disclosure.node);
      this.viewport?.preserveLayout(); slot.editor.focus(); await slot.disclosure.set(true);
    } catch (error) {if (this.boundary === slot) await this.closeWordBoundaries(slot); throw error;}
    finally {control?.removeAttribute('aria-busy'); this.syncPairControls();}
  }
  private alignmentPanel(container: HTMLElement) {
    const state = this.activeState; if (!this.edition || !this.active) return; const eid = this.edition.translation_edition_id, id = this.active;
    const live=this.sessions.get(id);if(!state||live&&(live.dirty||live.composing||live.conflicted||readText(live.node)!==(state.draft?.text??state.head?.target_text??''))){container.append(el('p','finding alignment-stale','The translation changed since its words were linked.'),button('Update alignment',()=>this.refreshMapping(id),'primary'));return;}
    const sourceIds = new Set<number>(), targetIds = new Set<number>(); let groups: Alignment[] = structuredClone(state.draft ? state.draft.alignment ?? [] : state.head?.alignment ?? []);
    const saveDraft=async()=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict before changing its alignment.');if(readText(session.node)!==(state.draft?.text??state.head?.target_text??'')||session.sourceSnapshot!==(state.source_tokens?.token_snapshot_id??null)&&session.sourceSnapshot!==null)throw new Error('The text or word grouping changed. Reopen Alignment before saving.');if(!state.source_tokens)throw new Error('Set the Tibetan word boundaries before linking words.');session.setAlignment(groups,state.source_tokens.token_snapshot_id);await session.flush();clearAlignmentHighlight();};
    if(this.selected&&this.selectionSegment===id&&this.selectionEdition===eid&&this.selectionBase===(this.selectedSide==='source'?state.segment.source_text:state.draft?.text??state.head?.target_text??'')){const tokens=this.selectedSide==='source'?state.source_tokens?.tokens??[]:state.target_tokens,chosen=this.selectedSide==='source'?sourceIds:targetIds;for(const token of tokens)if(token.kind!=='whitespace'&&token.start<this.selected.end&&token.end>this.selected.start)chosen.add(token.token_id);for(const group of groups)if((this.selectedSide==='source'?group.source_token_ids:group.target_token_ids).some(t=>chosen.has(t)))for(const token of this.selectedSide==='source'?group.target_token_ids:group.source_token_ids)(this.selectedSide==='source'?targetIds:sourceIds).add(token);}
    const adoption=wordAdoption(state,async()=>{
      const session=await this.editableSession(id,eid);await session.flush();
      if(session.conflicted)throw new Error('Resolve the draft conflict before adopting word groupings.');
      if(this.edition?.translation_edition_id!==eid||this.sessions.get(id)!==session)throw new Error('The edition changed. Reopen Alignment to adopt its word grouping.');
      const result=await api<{draft:Draft}>(`/editions/${eid}/segments/${id}/source-tokens/adopt`,'POST',{
        operation_id:operation(),client_id:clientId,expected_sequence:state.draft?.sequence??0,expected_parent_revision:state.head?.revision??0,
        expected_source_snapshot_id:state.source_tokens?.token_snapshot_id??null,expected_preference_version:state.source_token_preference_version,
        preferred_snapshot_id:state.preferred_source_snapshot_id});
      if(this.edition?.translation_edition_id===eid&&this.sessions.get(id)===session){session.replace(result.draft);if(this.active===id)await this.activate(id);}
      notify('Word grouping adopted. Review the proposed alignment before saving a revision.');
    });if(adoption)container.append(adoption);
    container.append(el('p', 'muted', 'Select Tibetan and translation words, in the passage or below, then link them. Every word needs one link.'));
    const banks = el('div', 'token-banks'); const relationships = el('div', 'relationships');
    const renderTokens = (tokens: Token[], chosen: Set<number>, label: string, tibetan: boolean) => { const section = el('section'); section.append(el('h3', 'eyebrow', label)); const bank = el('div', 'token-bank' + (tibetan ? ' tibetan' : ''));
      for (const token of tokens.filter(t => t.kind !== 'whitespace')) { const b = button(token.text, () => { if (chosen.has(token.token_id)) chosen.delete(token.token_id); else chosen.add(token.token_id); b.classList.toggle('selected', chosen.has(token.token_id)); b.setAttribute('aria-pressed', String(chosen.has(token.token_id))); }, 'token'); b.dataset.tokenId=String(token.token_id);b.classList.toggle('selected',chosen.has(token.token_id));b.setAttribute('aria-pressed',String(chosen.has(token.token_id)));bank.append(b); } section.append(bank); return section; };
    banks.append(renderTokens(state.source_tokens?.tokens ?? [], sourceIds, 'Source', true), renderTokens(state.target_tokens, targetIds, 'Translation', false));
    // Weak spots E3: words are chosen on the passage text as well as here. A selection in the passage takes the place of
    // the words chosen on its side and leaves the other side's, so: select the Tibetan, then the English, then link.
    container.addEventListener('kanava-text-selection', () => {
      const source = this.selectedSide === 'source', selected = this.selected, base = source ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
      if (!selected || this.selectionSegment !== id || this.selectionEdition !== eid || this.selectionBase !== base) return;
      const chosen = source ? sourceIds : targetIds; chosen.clear();
      for (const token of source ? state.source_tokens?.tokens ?? [] : state.target_tokens) if (token.kind !== 'whitespace' && token.start < selected.end && token.end > selected.start) chosen.add(token.token_id);
      for (const chip of banks.querySelectorAll<HTMLElement>('.token')) {const on = (chip.closest('.token-bank.tibetan') ? sourceIds : targetIds).has(Number(chip.dataset.tokenId)); chip.classList.toggle('selected', on); chip.setAttribute('aria-pressed', String(on));}
    });
    const kind = select(['lexical', 'punctuation', 'target_grammar', 'source_implicit','transliteration'].map(x => ({label: x.replaceAll('_', ' '), value: x})), 'lexical'); const reason = input('', 'Reason for grammar or implicit meaning');const tag=select(['name','mantra','unknown','untranslatable'].map(value=>({label:value,value})),'name');const tagField=field('Transliteration use',tag);tagField.hidden=true;kind.onchange=()=>tagField.hidden=kind.value!=='transliteration';const selectGroup=(group:Alignment)=>{sourceIds.clear();targetIds.clear();group.source_token_ids.forEach(id=>sourceIds.add(id));group.target_token_ids.forEach(id=>targetIds.add(id));kind.value=group.kind;reason.value=group.reason??'';tag.value=group.transliteration_tag??'name';tagField.hidden=group.kind!=='transliteration';banks.replaceChildren(renderTokens(state.source_tokens?.tokens??[],sourceIds,'Source',true),renderTokens(state.target_tokens,targetIds,'Translation',false));};
    const renderGroups = () => { relationships.replaceChildren(); groups.forEach((group, index) => { const left = (state.source_tokens?.tokens ?? []).filter(t => group.source_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const right = state.target_tokens.filter(t => group.target_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const item = el('div', 'relationship'); item.append(el('span', 'tibetan', left || '∅'), el('span', 'mapping-arrow', '↔'), el('span', '', right || '∅'), button('Edit link',()=>navigation.show(index),'quiet'),button('Remove', async () => { groups.splice(index, 1);await saveDraft();renderGroups(); }, 'quiet')); if (group.reason) item.title = group.reason; relationships.append(item); }); navigation.refresh(); };
    const navigation = mappingNavigation(state, () => groups, () => {
      const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
      const source = row?.querySelector<HTMLElement>('.source-text'), target = row?.querySelector<HTMLElement>('.target-text');
      return source && target ? {source, target} : null;
    }, () => this.edition?.translation_edition_id === eid && this.active === id && !this.sessions.get(id)?.composing && !this.sessions.get(id)?.dirty, selectGroup);
    const link = button('Link selected words', async () => { if (!sourceIds.size && !targetIds.size) return; groups = groups.filter(g => !g.source_token_ids.some(t => sourceIds.has(t)) && !g.target_token_ids.some(t => targetIds.has(t))); groups.push({source_token_ids: [...sourceIds].sort((a,b) => a-b), target_token_ids: [...targetIds].sort((a,b) => a-b), kind: kind.value as Alignment['kind'], reason: reason.value || null, transliteration_tag:kind.value==='transliteration'?tag.value:null,transliteration_profile_ref:kind.value==='transliteration'?state.transliteration_profile_ref:null});await saveDraft();sourceIds.clear(); targetIds.clear(); banks.querySelectorAll('.selected').forEach(x => { x.classList.remove('selected'); x.setAttribute('aria-pressed', 'false'); }); renderGroups(); }, 'primary');
    const save = button('Accept revision', async () => { const session = await this.editableSession(id, eid); await session.flush(); if (session.conflicted) return; if (readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '')||session.sourceSnapshot!==(state.source_tokens?.token_snapshot_id??null)&&session.sourceSnapshot!==null) { await this.activate(id); throw new Error('The translation changed. Check its updated word links before accepting the revision.'); } const draft = await api<Draft>(`/editions/${eid}/segments/${id}/draft`, 'PUT', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: readText(session.node), source_token_snapshot_id: state.source_tokens?.token_snapshot_id, alignment: groups, marks: session.draft?.marks ?? [], origin: 'human', provenance_ref: null}); session.replace(draft);
      if (draft.alignment_valid) { const result = await api<{revision: Pair; draft: Draft}>(`/editions/${eid}/segments/${id}/commit`, 'POST', {operation_id: operation(), expected_sequence: draft.sequence, expected_parent_revision: session.revision, reason: 'Manual alignment review'}); session.replace(result.draft, result.revision); notify('Revision accepted.'); } else notify(draft.diagnostics.map(d => d.message).join(' '), true); await this.activate(id); }, 'primary');
    const proposals=alignmentProposals(eid,id,{
      prepare:async()=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict before requesting an alignment.');const fresh=await api<SegmentState>(`/editions/${eid}/segments/${id}`);if(!fresh.source_tokens)throw new Error('Define the source word grouping first.');await api(`/editions/${eid}/segments/${id}/alignment-proposals`,'POST',{operation_id:operation(),expected_sequence:fresh.draft?.sequence??0,expected_parent_revision:fresh.head?.revision??0,expected_source_snapshot_id:fresh.source_tokens.token_snapshot_id});},
      decide:async(requestId,decision)=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict first.');const result=await api<{draft:Draft|null}>(`/alignment-proposals/${requestId}/decide`,'POST',{operation_id:operation(),client_id:clientId,decision});if(result.draft&&this.edition?.translation_edition_id===eid&&this.sessions.get(id)===session){session.replace(result.draft);if(this.active===id)await this.activate(id);}notify(decision==='accept'?'Suggested links saved to the draft.':'Suggested links declined.');}
    });
    container.append(proposals);
    container.append(navigation.root, banks, field('Kind of link', kind), field('Explanation', reason),tagField,link,relationships,save); renderGroups();
  }
  /** A passage filter stays current on its own: after work elsewhere changes passages, it is read again once
   * things settle, keeping the place, but never while a passage is being edited. */
  private filterTimer = 0;
  private scheduleFilterRefresh() {
    clearTimeout(this.filterTimer); if (this.passageFilter === 'all') return;
    this.filterTimer = window.setTimeout(() => {
      const editing = [...this.sessions.values()].some(session => session.dirty || session.composing) || !!document.activeElement?.closest('.pair-row, .inspector, dialog');
      if (this.passageFilter === 'all' || !this.viewport) return; if (editing) {this.scheduleFilterRefresh(); return;}
      void this.viewport.refresh()?.catch(() => {});
    }, 2500);
  }
  /** Word matching off: Mark Ready on an edited passage first accepts the edit, which needs no word links. */
  private acceptsOnReady(state: SegmentState) {return !state.ready && !!state.draft && this.project?.pipeline.word_matching === false;}
  /** Ready was saved or removed (passage_ready.ts): the row, the counts and, when advancing, the next passage follow. */
  private async readySettled(id: number, eid: string, state: SegmentState, ready: boolean, advance: boolean) {
    if (this.edition?.translation_edition_id !== eid) return;
    this.readyChanges++;
    const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
    if (article) article.dataset.ready = String(ready);
    readyState(article?.querySelector('.ready-action') ?? null, ready);
    this.sessions.get(id)?.status.set({stage: stageOf(ready, !!state.draft, !!state.head)});
    // The Ready is saved. What follows only moves on and refreshes, so a failure there is a plain notice that never
    // rejects the completed Ready, and the passage filter still drops the readied passage (#360, #362).
    const settled = <T>(step: () => Promise<T>) => step().then(value => ({ok: true, value}), () => ({ok: false, value: undefined}));
    let updated = false, failure = ''; const saved = ready ? 'Ready is saved' : 'Ready is removed';
    if (ready && advance && this.active === id && this.edition?.translation_edition_id === eid) {
      const moved = await settled(() => this.moveUnresolved(1, true, id));
      if (moved.ok) updated = moved.value ?? false; else failure = 'Ready is saved. The next passage could not be opened.';
    }
    if (this.active === id && this.edition?.translation_edition_id === eid && !(await settled(() => this.activate(id))).ok) failure ||= `${saved}. The passage could not be refreshed.`;
    // Refresh progress after the navigation lookup so it can settle first.
    void this.pollProcessing().catch(() => {}); this.scheduleRailRefresh();
    if (failure) notify(failure);
    if (!updated && this.passageFilter !== 'all' && this.edition?.translation_edition_id === eid) {
      const active = this.active, focused = document.activeElement?.matches(`.pair-row[data-segment="${active}"]`);
      if (!(await settled(async () => this.viewport?.refresh())).ok) {notify(`${saved}. Refresh the filter to update the list.`); return;}
      if (active && focused && this.active === active && this.edition?.translation_edition_id === eid) this.passageLevel(active, false);
    }
  }
  private async editableSession(id: number, editionId: string) {
    if (this.edition?.translation_edition_id !== editionId) throw new Error('The translation edition changed. Reopen this action in its original edition.');
    if (this.view !== 'editor') await this.switchView('editor', {text_version_id: this.edition.text_version_id, segment_id: id, side: 'target', offset: 0, inset: 0, layout: 'target_source'});
    if (!this.sessions.has(id)) await this.viewport?.jump(id);
    const session = this.sessions.get(id); if (!session) throw new Error('This passage could not be opened for editing.'); return session;
  }
  /** An accepted revision, back as a new draft over the current one; the draft it replaces stays in History. */
  private async restoreRevision(id: number, eid: string, revision: number) {
    const session = await this.editableSession(id, eid); await session.flush();
    const draft = await api<Draft>(`/editions/${eid}/segments/${id}/restore/${revision}`, 'POST', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: '', alignment: null, marks: [], origin: 'human', provenance_ref: null});
    session.replace(draft); notify('Earlier text restored as a draft.');
  }
  private researchPanel(container: HTMLElement) {
    if (!this.project || !this.edition || !this.active) return;
    const projectId = this.project.project.project_id, edition = this.edition, segmentId = this.active;
    const selected = this.selected ? {...this.selected} : null, side = this.selectedSide, selectionBase = this.selectionBase;
    const bound = this.selectionSegment === segmentId && this.selectionEdition === edition.translation_edition_id;
    let session = this.sessions.get(segmentId);
    this.research.mount(container, {projectId, editionId: edition.translation_edition_id, segmentId, language: edition.target_language,
      selectedText: bound && selected ? selected.text : '', side, textVersionId: edition.text_version_id,
      sourceFocusStart: bound && side === 'source' ? selected?.start : undefined,
      prepare: async action => {
        if (!bound || !selected) throw new Error('Select words in this passage to research them.');
        await session?.flush(); if (session?.conflicted) throw new Error('Resolve the draft conflict before researching this passage.');
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${segmentId}`);
        const text = side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
        if (text !== selectionBase) throw new Error('The selected text changed. Select the words again.');
        const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        const hash = Array.from(new Uint8Array(bytes), value => value.toString(16).padStart(2, '0')).join('');
        await api(`/projects/${projectId}/research`, 'POST', {operation_id: operation(), action, translation_edition_id: edition.translation_edition_id,
          segment_id: segmentId, side, start: selected.start, end: selected.end, selected_text: selected.text, base_text_sha256: hash,
          expected_revision: state.head?.revision ?? 0, expected_draft_sequence: state.draft?.sequence ?? 0});
      },
      decide: async (proposalId, decision) => {
        if (decision === 'accept') session = await this.editableSession(segmentId, edition.translation_edition_id);
        await session?.flush(); const result = await api<{draft?: Draft}>('/proposals/decide', 'POST', {operation_id: operation(), client_id: clientId, proposal_ids: [proposalId], decision});
        if (result.draft && this.edition?.translation_edition_id === edition.translation_edition_id && this.sessions.get(segmentId) === session) session?.replace(result.draft);
      },
      reuse: async entry => {
        session = await this.editableSession(segmentId, edition.translation_edition_id);
        await session.flush(); if (session?.conflicted) throw new Error('Resolve the draft conflict first.');
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${segmentId}`);
        const draft = await api<Draft>(`/editions/${edition.translation_edition_id}/segments/${segmentId}/reuse`, 'POST', {operation_id: operation(), record_id: entry.record_id,
          client_id: clientId, expected_sequence: state.draft?.sequence ?? 0, expected_parent_revision: state.head?.revision ?? 0});
        if (this.edition?.translation_edition_id === edition.translation_edition_id && this.sessions.get(segmentId) === session) session?.replace(draft);
        notify('Memory text saved as a draft. Review its alignment before accepting a revision.');
      },
      navigate: entry => this.openOrigin(entry),
    });
  }
  /** Opens the passage a translation-memory or corpus entry came from. */
  private openOrigin(entry: MemoryEntry | CorpusEntry) {return this.jump(() => this.origin(entry));}
  private async origin(entry: MemoryEntry | CorpusEntry) {
    await this.openProject(entry.project_id);
    const target = 'translation_edition_id' in entry ? this.project?.editions.find(e => e.translation_edition_id === entry.translation_edition_id)
      : this.project?.editions.find(e => e.source_edition_id === entry.source_edition_id && e.text_version_id === entry.text_version_id);
    if (!target) throw new Error('This Tibetan text is in the history, but no edition of it can be edited.');
    this.edition = target; this.renderHeader(); await this.loadRows();
    if (entry.segment_id) { await this.viewport?.jump(entry.segment_id); await this.activate(entry.segment_id); }
  }
  private async refreshNoteCounts(force=false){
    const eid=this.edition?.translation_edition_id;if(!eid||this.noteCountBusy||!force&&this.noteCountEdition===eid&&Date.now()-this.noteCountAt<3500)return;
    this.noteCountBusy=true;
    try{const result=await api<{counts:{segment_id:number;total:number;open:number}[]}>(`/editions/${eid}/note-counts`);
      if(this.edition?.translation_edition_id!==eid)return;
      const id=this.active,before=id&&this.noteCountEdition===eid?this.noteCounts.get(id):undefined;
      this.noteCountEdition=eid;this.noteCountAt=Date.now();this.noteCounts=new Map(result.counts.map(r=>[r.segment_id,r]));this.syncPairControls();this.syncInspector();
      // The active passage's notes changed: Words and History count what waits again (#403); Review reads its own.
      const after=id?this.noteCounts.get(id):undefined;
      if(this.counter&&(before?.total??0)+':'+(before?.open??0)!==(after?.total??0)+':'+(after?.open??0))void this.counter.refreshNotes().catch(()=>{});
    }finally{this.noteCountBusy=false;}
  }
  /** The tools every note shares, wherever it shows: its details, history, anchor and variant readings, and the project's references. */
  private noteTools(): NoteTools {
    const project = this.project!, projectId = project.project.project_id, edition = this.edition!;
    const key = `${projectId}:${edition.translation_edition_id}`;
    if (this.noteToolsFor === key && this.notesTools) return this.notesTools;
    const tools = new NoteTools({projectId, sourceId: edition.source_edition_id, libraryId: this.appearance.libraryId,
      anchor: async () => {
        if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== edition.translation_edition_id) throw new Error('Return to the original project and edition before capturing a note.');
        await this.flush();
        const id = this.selectionSegment && this.selectionEdition === edition.translation_edition_id ? this.selectionSegment : this.active;
        if (!id) return {};
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${id}`);
        const selected = this.selected && this.selectionSegment === id && this.selectionEdition === edition.translation_edition_id ? this.selected : null;
        const side = selected ? this.selectedSide : 'source';
        if (selected && this.selectionBase !== (side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '')) throw new Error('The selection changed. Select the note\'s text again.');
        return {anchor_side: side, text_version_id: edition.text_version_id, segment_id: id,
          translation_edition_id: edition.translation_edition_id, revision: state.head?.revision ?? null,
          draft_sequence: side === 'target' ? state.draft?.sequence ?? null : null,
          start: selected?.start ?? null, end: selected?.end ?? null, anchor_text: selected?.text ?? ''} as Partial<NoteInput>;
      },
      openDraft: (draft, passage) => this.startSourceDraft(draft, passage),
      navigate: note => this.navigateNote(note),
      changed: async () => {document.dispatchEvent(new Event('kanava:notes-changed')); await this.threadPane?.refresh(); await this.conversation?.refresh?.();},
    });
    this.notesTools = tools; this.noteToolsFor = key; return tools;
  }
  private navigateProjectMatch(match: ProjectMatch) {return this.jump(() => this.projectMatch(match));}
  private async projectMatch(match: ProjectMatch) {
    if (this.project?.project.project_id !== match.project_id) throw new Error('The project changed. Reopen its search results.');
    const project = this.project;
    await this.flush();
    if (match.kind === 'annotations') {
      // A note found by search opens where it lives: its passage's Review tab, or Notes for a note on the whole project.
      const note = await api<Note>(`/projects/${project.project.project_id}/editorial/notes/${match.annotation_id}`);
      if (note.segment_id && note.text_version_id) {await this.showNote(note); return;}
      // A reply is shown in its conversation, under the note that began it.
      let root = note; for (let depth = 0; root.parent_annotation_id && depth < 8; depth++) root = await api<Note>(`/projects/${project.project.project_id}/editorial/notes/${root.parent_annotation_id}`);
      if (!await this.projectNotes()) return;
      await this.threadPane?.reveal(root.annotation_id, {annotation_id: note.annotation_id, field: match.field!, start: match.start, end: match.end, text_sha256: match.text_sha256});
      return;
    }
    const edition = project.editions.find(e => match.translation_edition_id ? e.translation_edition_id === match.translation_edition_id : e.text_version_id === match.text_version_id);
    if (!edition || !match.segment_id) {
      const retainedText = match.segment_id
        ? (await api<{source_text: string}>(`/sources/${match.text_version_id}/segments/${match.segment_id}`)).source_text
        : (await api<{version: {source_text: string}}>(`/sources/${match.text_version_id}`)).version.source_text;
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(retainedText));
      const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
      if (hash !== match.text_sha256) throw new Error('The Tibetan text changed since this search. Search again.');
      const modal = dialog('Match in an earlier Tibetan text', true); const node = el('div', 'tibetan completion-prose');
      const chars = Array.from(retainedText); node.append(document.createTextNode(chars.slice(Math.max(0, match.start-100), match.start).join('')), el('mark', '', chars.slice(match.start, match.end).join('')), document.createTextNode(chars.slice(match.end, match.end+100).join('')));
      modal.append(el('p', 'muted', 'No editable translation for this source version.'), node); return;
    }
    const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${match.segment_id}`);
    const text = match.kind === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    if (this.fullscreen) await this.closeFullscreen(false);
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
    if (hash !== match.text_sha256 || (match.kind === 'target' && ((state.head?.revision ?? 0) !== match.revision || (state.draft?.sequence ?? null) !== match.draft_sequence))) throw new Error('The text changed since this search. Search again.');
    if (this.project?.project.project_id !== match.project_id) return;
    await this.leavePublish(false); this.publication?.follow(this.project, edition);
    this.edition = edition; this.active = null; this.activeState = null; this.searchQuery = ''; this.searchScope = 'all'; this.passageFilter = 'all'; this.findOpen = false; this.view = 'editor';
    await this.appearance.setContext(match.project_id, 'editor'); this.renderHeader(); await this.loadRows();
    if (this.project?.project.project_id !== match.project_id || this.edition?.translation_edition_id !== edition.translation_edition_id) return;
    await this.viewport?.jump(match.segment_id); await this.activate(match.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${match.segment_id}"] [data-side="${match.kind}"]`);
    if (!node || readText(node) !== text) throw new Error('The passage changed since this search. Search again.');
    restoreSelection(node, {start: match.start, end: match.end, text: match.matched_text}); this.rememberView();
  }
  private navigateNote(note: Note) {return this.jump(() => this.noteTarget(note));}
  private async noteTarget(note: Note) {
    if (!this.project || !note.segment_id || !note.text_version_id) return;
    const projectId = this.project.project.project_id;
    const edition = this.project.editions.find(e => note.translation_edition_id ? e.translation_edition_id === note.translation_edition_id : e.text_version_id === note.text_version_id);
    if (!edition) throw new Error('This earlier Tibetan text has no translation edition.');
    await this.flush();
    const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${note.segment_id}`);
    const content = note.anchor_side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
    if (hash !== note.anchor_text_sha256) throw new Error('Note attached to an earlier text. Select the text again to reattach.');
    if (this.project?.project.project_id !== projectId) return;
    await this.leavePublish(false); this.publication?.follow(this.project, edition);
    this.edition = edition; this.searchQuery = ''; this.passageFilter = 'all'; this.searchScope = 'all'; this.findOpen = false;
    this.active = null; this.activeState = null; this.view = 'editor';
    await this.appearance.setContext(projectId, 'editor'); this.renderHeader(); await this.loadRows();
    if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== edition.translation_edition_id) return;
    await this.viewport?.jump(note.segment_id); await this.activate(note.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${note.segment_id}"] [data-side="${note.anchor_side}"]`);
    if (!node || readText(node) !== content) throw new Error('The text the note points to changed meanwhile. Open the note again.');
    if (note.start !== null && note.end !== null) {
      const text = Array.from(content).slice(note.start, note.end).join('');
      if (text !== note.anchor_text) throw new Error('The note\'s text is no longer in this passage.');
      restoreSelection(node, {start: note.start, end: note.end, text});
    }
    this.rememberView();
  }
  private async pollProcessing() {
    if (this.polling || !this.project) return;
    this.polling = true; const projectId = this.project.project.project_id, eid = this.edition?.translation_edition_id, textVersionId = this.edition?.text_version_id;
    const pipelineWrite = this.pipelineWrite;
    try {
      const query = textVersionId ? `?text_version_id=${encodeURIComponent(textVersionId)}` : '';
      const status = await api<TextStatus>(`/projects/${projectId}/status${query}`);
      if (this.project?.project.project_id !== projectId || this.edition?.text_version_id !== textVersionId) return;
      if (!this.pipelineSaving && pipelineWrite === this.pipelineWrite && JSON.stringify(this.project.pipeline) !== JSON.stringify(status.pipeline)) {
        this.project.pipeline = status.pipeline;
        this.quick.refresh();
      }
      const processing = status.processing, active = processing.active;
      const signature = JSON.stringify([processing.counts, processing.worker_running, active?.job_id, active?.state, active?.stage, active?.completed, status.editions.map(item => [item.accepted, item.ready, item.last_edited_at]), status.text_revision ?? 0]);
      const changed = !!this.statusSignature && signature !== this.statusSignature; this.statusSignature = signature;
      if (this.readyViewComplete && this.readyViewComplete === this.viewport) {
        const previous = this.status?.editions.find(item => item.translation_edition_id === eid);
        const latest = status.editions.find(item => item.translation_edition_id === eid);
        if (previous && latest && (latest.ready < previous.ready || latest.total !== previous.total)) {
          this.readyViewComplete = null; this.syncInspector();
        }
      }
      this.status = status; this.renderStatus();
      void this.refreshNoteCounts().catch(() => {});
      // Processing is a place, not a dialog: an open Processing view reads its changed runs in place.
      if (changed) document.querySelector('.processing-workbench')?.dispatchEvent(new CustomEvent('kanava:processing-updated'));
      // A text still loading is left to finish: reloading it here would drop the passage a link is opening.
      if (this.viewport && this.scroll.dataset.mounted === 'true' && this.edition?.translation_edition_id === eid && eid && textVersionId) {
        const reader = this.viewport;
        if (!reader.total) {
          // A new viewport reports zero until its first index loads.
          if (this.scroll.dataset.mounted === 'true' && status.source_status?.total) { await this.loadRows(); return; }
          reader.setSegmentationStatus(segmentationStatus(status.source_status));
        }
        if (changed || processing.state === 'running' || reader.pendingRefresh) {
          if (this.view === 'reader') reader.preserveLayout();
          await reader.refreshMounted();
        }
        if (changed) {this.scheduleRailRefresh(); this.scheduleFilterRefresh();}
      }
    } finally { this.polling = false; }
  }
  private async processingPanel(container: HTMLElement): Promise<void> {
    if (!this.project || !this.edition) {container.replaceChildren(el('p', 'muted', 'Open a text to see its processing history.')); return;}
    const project = this.project, edition = this.edition, root = el('section', 'processing-workbench'); container.replaceChildren(root);
    // Only the editions of the source's current version: after Finish advances a source, its earlier editions keep their
    // translations as history and are never sent to a run with the current ones.
    const current = project.source_editions.find(s => s.source_edition_id === edition.source_edition_id)?.active_text_version_id ?? edition.text_version_id;
    await processingHistory(root, project.project.project_id, edition.source_edition_id,
      project.editions.filter(e => e.source_edition_id === edition.source_edition_id && e.text_version_id === current && !e.archived).map(e => e.translation_edition_id), () => this.processingPanel(container),
      () => this.status?.processing?.worker_running !== false);
  }

  private glossaryTableKey(){return `kanava-glossary-table:${this.appearance.libraryId}:${clientId}:${this.project?.project.project_id}`;}
  private async openGlossaryTable(policyId:string,entryId?:string) {
    if(!this.edition||this.tableOpening)return;this.tableOpening=true;
    try {
    if(this.glossaryTable){await this.closeGlossaryTable(false);}
    await this.flush();this.tableFocus=document.activeElement as HTMLElement;this.tableInspector=this.inspectorMotion.open;
    const table=new GlossaryTable(policyId,this.appearance.libraryId,this.edition.target_language,()=>this.closeGlossaryTable(),this.project?.shared_by?this.edition.project_id:undefined);
    this.glossaryTable=table;recoveryStorage.setItem(this.glossaryTableKey(),policyId);this.top.inert=true;this.scroll.inert=true;this.top.setAttribute('aria-hidden','true');this.scroll.setAttribute('aria-hidden','true');
    this.main.append(table.root);if(this.fullscreen)this.fullscreen.root.inert=true;void this.inspectorMotion.set(false);void this.syncPublish();this.syncToolbar();
    table.root.animate({opacity:[0,1],transform:['translateY(4px)','translateY(0)']},motion());
    try{await table.mount();if(entryId)table.focusEntry(entryId);}catch(error){await this.closeGlossaryTable(false);throw error;}
    }finally{this.tableOpening=false;}
  }
  private tableClosing=false;
  private async closeGlossaryTable(restore=true) {
    // A second Esc during the fade is not a second close.
    const table=this.glossaryTable;if(!table||this.tableClosing)return;this.tableClosing=true;
    try{
    await table.flush();if(this.glossaryTable!==table)return;
    recoveryStorage.removeItem(this.glossaryTableKey());table.root.inert=true;
    await table.root.animate({opacity:[1,0],transform:['translateY(0)','translateY(3px)']},motion('fast')).finished;
    table.dispose();recoveryStorage.removeItem(this.glossaryTableKey());this.glossaryTable=null;
    // The table may have opened over the Glossary view, which then takes the text area back.
    if(this.fullscreen)this.fullscreen.root.inert=false;else if(this.publishing)await this.syncPublish();else{this.top.inert=false;this.scroll.inert=false;this.top.removeAttribute('aria-hidden');this.scroll.removeAttribute('aria-hidden');}
    if(restore&&this.tableInspector&&!this.fullscreen){await this.inspectorMotion.set(true);await this.renderPanel();}
    if(restore)(this.tableFocus?.isConnected?this.tableFocus:this.main.querySelector<HTMLElement>('.glossary-edit-collection'))?.focus({preventScroll:true});this.syncToolbar();
    }finally{this.tableClosing=false;}
  }

  private async policyPanel(container: HTMLElement, name: 'glossary' | 'guidelines') {
    if (!this.project || !this.edition) return;
    const root = el('div', 'policy-pane'); container.replaceChildren(root);
    if(name==='glossary') {
      this.glossaryPane=new GlossaryPane(root,this.project.project.project_id,this.edition,this.appearance.libraryId,{
        table:(id,entry)=>this.openGlossaryTable(id,entry),
        settings:(node,host)=>this.mountPolicy(node,'glossary',host),
        dictionaries:()=>this.openSettings('dictionaries').then(()=>{}),
        shared:!!this.project.shared_by,
      });
      await this.glossaryPane.mount();return;
    }
    if (this.project.shared_by) {
      const {effective} = await api<{effective: {collections: {policy_id: string; name: string}[]; guidelines: {collection_id: string; sections: Record<string, string>}[]}}>(`/editions/${this.edition.translation_edition_id}/policy-context?summary=true`);
      for (const guide of effective.guidelines) {
        const section = el('section', 'settings-section');
        section.append(el('h3', 'settings-heading', effective.collections.find(item => item.policy_id === guide.collection_id)?.name ?? 'Guidelines'));
        for (const [label, text] of Object.entries(guide.sections)) {
          section.append(el('h4', '', label[0].toUpperCase() + label.slice(1)), el('p', 'thread-prose', text));
        }
        root.append(section);
      }
      if (!effective.guidelines.length) root.append(el('p', 'muted', 'No guidelines apply to this edition.'));
    } else await this.mountPolicy(root,name);
  }
  /** Guidelines' collection editor, or the Glossary's Collection settings when `host` is the Glossary. Undo moves between
   * them with the collection it changes. */
  private async mountPolicy(root:HTMLElement, mode:string, host?:PolicyHost) {
    const pane = new PolicyPane(root, mode, this.project!.project.project_id, this.edition!, this.appearance.libraryId, async (mode, policyId) => {await this.openPanel(mode);if(mode==='glossary')await this.glossaryPane?.showSettings(policyId);}, async impact => {
      await this.flush(); if (this.project?.project.project_id !== impact.project_id) await this.openProject(impact.project_id);
      await this.navigateProjectMatch({project_id: impact.project_id, kind: 'source', side: 'source', doc_key: '', record_id: '', record_ref: '',
        text_sha256: impact.source_sha256, text_version_id: impact.text_version_id, source_edition_id: impact.source_edition_id,
        translation_edition_id: impact.translation_edition_id, segment_id: impact.segment_id, start: impact.occurrences[0]?.start ?? 0,
        end: impact.occurrences[0]?.end ?? Array.from(impact.source_text).length, matched_text: impact.occurrences[0]?.term ?? impact.source_text, preview: '', preview_start: 0});
      // A policy's effect on a passage shows as findings, in Review.
      await this.openInspector('review');
    }, host);
    // Guidelines shows where its draft stands in the place's save line, as Edit source does.
    if (!host && this.fullscreen?.name === 'guidelines' && this.fullscreen.save) {const slot = this.fullscreen.save;pane.placeStatus(slot);this.fullscreen.save = undefined;}
    await pane.mount();return pane;
  }
}
// Library reads can start while recovery restores the journals this window will use.
void identity.then(async () => {
  let link: ProjectLink | null = null;
  try {link = readProjectLink();} catch (error) {report(error);}
  const appearance = Appearance.readInitial();
  void appearance.catch(() => {});
  const opening = link ? Workbench.readProject(link.project, link.view) : undefined;
  await startHosted();
  await new Workbench().start(link, opening, appearance);
}).catch(report);
