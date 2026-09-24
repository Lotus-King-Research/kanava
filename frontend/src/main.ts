import {processingHistory} from './processing_history';
import {EditorialPane, type Note, type NoteInput} from './editorial';
import {ThreadPane} from './note_threads';
import {TranslationVersionsPane} from './translation_versions';
import {flushThreadInput,threadComposing} from './thread_composer';
import {ManagementDialog, compareSource} from './management';
import {projectSearch, type ProjectMatch} from './project_search';
import {phoneticEditor, flushPhonetics, pendingPhonetics, phoneticComposing} from './phonetic_editing';
import {loadWorkspace, updateWorkspace, flushWorkspace, workspacePending, applyWorkspace, workspaceDialog} from './workspace_preferences';
import {flushPolicies, pendingPolicies, policyComposing} from './policy_drafts';
import {clearAlignmentHighlight, highlightAlignment} from './alignment_selection';
import {alignmentProposals} from './alignment_proposals';
import {mappingNavigation} from './mapping_navigation';
import {keyboardHelp, workbenchKey} from './workbench_keys';
import {reviewPane} from './reviews';
import {wordAdoption} from './word_adoption';
import {wordBoundaries} from './token_boundaries';
import './styles/index.css';
import {LibraryBrowser} from './library_browser';
import {FloatingPanel} from './floating_panel';
import {iconButton, type NavigationIcon} from './navigation_icons';
import {pairTool, toolState, readyState, toolbarKey} from './pair_controls';
import {glyph, passageFilters, PassageStatus, passageStyles, stageOf, styleTags} from './passage_state';
import {PairDisclosure, InspectorMotion} from './surface_motion';
import {Appearance} from './appearance';
import {ResearchPane} from './research';
import {PolicyPane} from './policies';
import {GlossaryPane} from './glossary_pane';
import {installTooltips} from './tooltips';
import {GlossaryTable} from './glossary_table';
import {DictionaryPane} from './dictionaries';
import {BackupPane} from './backups';
import {Publications} from './publications';
import {TextViewport, type ReadingPosition, type ViewUnit} from './viewport';
import {SourceEditor, type SourceDraftState} from './source_editor';
import {api, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {motion} from './motion';
import {compact} from './breakpoints';
import {stamped} from './dates';
import {DraftSession, pendingDrafts, forgetPending, undoPassage} from './drafts';
import {capture, extractMarks, insertPlainText, readText, renderText, restoreSelection, type TextSelection} from './text';
import type {Alignment, Draft, Edition, Job, Pair, Phonetic, Project, ProjectDetail, Row, RunDetail, SegmentState, SourceVersion, Token} from './types';

const searchScopes=[['all','Text & annotations'],['source','Tibetan source'],['target','This translation'],['annotations','Annotations']] as const;

class Workbench {
  private editorialPane: EditorialPane | null = null;
  private threadPane: ThreadPane | null = null;
  private annotationTarget: {id:number;eid:string}|null=null;
  private annotationIntent: {id:number;eid:string}|null=null;
  private noteCounts=new Map<number,{total:number;open:number}>();
  private noteCountEdition='';private noteCountAt=0;private noteCountBusy=false;
  private glossaryTable: GlossaryTable | null = null;
  private glossaryPane: GlossaryPane | null = null;
  private tableFocus: HTMLElement | null = null;
  private tableInspector = false;
  private tableOpening = false;
  private searchQuery=''; private searchScope='all'; private passageFilter='all';
  private unresolvedFlight=false;
  private viewport: TextViewport | null = null;
  private sourceEditor: SourceEditor | null = null;
  private recoveries: Awaited<ReturnType<typeof pendingDrafts>> = [];
  private projects: Project[] = []; private project: ProjectDetail | null = null; private edition: Edition | null = null;
  private readonly root = document.querySelector<HTMLElement>('#app')!;
  private readonly appbar=el('header','app-bar'); private readonly body=el('div','workbench-body');
  private menu:FloatingPanel|null=null; private navigation:FloatingPanel|null=null; private styles:FloatingPanel|null=null;private toolbarObserver:ResizeObserver|null=null;
  private libraryBrowser:LibraryBrowser|null=null; private libraryModal:HTMLDialogElement|null=null;
  private editingSelection:{eid:string;id:number;range:TextSelection;text:string}|null=null;
  private readonly main = el('main', 'workspace'); private readonly top = el('header', 'workspace-header');
  private readonly scroll = el('section', 'text-scroll'); private readonly inspector = el('aside', 'inspector');
  private readonly inspectorMotion = new InspectorMotion(this.inspector, () => this.viewport?.preserveLayout());
  private readonly versionsArea=el('div','versions-panel');
  private readonly versionsMotion=new InspectorMotion(this.versionsArea,()=>this.viewport?.preserveLayout(),'left');
  private versionsPane:TranslationVersionsPane|null=null;
  private versionTarget:{id:number;eid:string}|null=null;
  private versionWanted=false;private versionIntent=0;private versionFocus:HTMLElement|null=null;
  private boundary: {id: number; eid: string; disclosure: PairDisclosure; editor?: ReturnType<typeof wordBoundaries>; wanted: boolean} | null = null;
  private alignmentIntent: {id: number; eid: string} | null = null;
  private panelIntent = 0;
  private renderedPanel = '';
  private readyFlights = new Set<string>();
  private inspectorBody = el('div', 'inspector-body pane-body'); private readonly inspectorTitle = el('h2', 'pane-title');
  private readonly research = new ResearchPane();
  private readonly appearance = new Appearance(); private sessions = new Map<number, DraftSession>();
  private activationIntent=0; private active: number | null = null; private activeState: SegmentState | null = null; private selected: TextSelection | null = null;
  private selectedSide: 'source' | 'target' = 'source'; private selectionSegment: number | null = null; private selectionEdition: string | null = null; private selectionBase = ''; private view: 'editor' | 'reader' = 'editor'; private panel = 'alignment';
  private jobs: Job[] = []; private runDetails = new Map<string, RunDetail>(); private polling = false; private processingLabel = el('span', 'processing-label'); private phonetics = new Map<number, Phonetic>();
  private viewFlight: Promise<void> = Promise.resolve();
  private loadSequence = 0; private returnFocus: HTMLElement | null = null;

  async start() {
    installTooltips();
    matchMedia(compact).addEventListener('change',event=>{if(event.matches&&this.versionWanted&&this.inspectorMotion.open){if(this.versionsArea.contains(document.activeElement))void this.closePanel(false).catch(report);else void this.closeVersions(false).catch(report);}});
    document.addEventListener('kanava:notes-changed',()=>void this.refreshNoteCounts(true).catch(report));
    document.addEventListener('kanava:note-counts-refresh',()=>void this.refreshNoteCounts().catch(report));
    this.inspector.id = 'passage-inspector'; this.root.append(this.appbar,this.body);this.versionsArea.hidden=true;this.versionsMotion.shell.classList.add('versions-shell');this.body.append(this.versionsMotion.shell,this.main,this.inspectorMotion.shell); this.main.append(this.top, this.scroll); this.inspector.hidden = true;
    new ResizeObserver(()=>this.root.style.setProperty('--app-bar-offset',this.appbar.getBoundingClientRect().height+'px')).observe(this.appbar);
    const heading = el('header', 'pane-header inspector-header'), titles = el('div', 'pane-heading'), actions = el('div', 'pane-actions'); const info=iconButton('info','About Glossary',()=>{this.inspectorBody.querySelector('.glossary-pane')?.dispatchEvent(new Event('glossary:help'));});info.classList.add('glossary-info');info.hidden=true;info.setAttribute('aria-pressed','false');info.setAttribute('aria-expanded','false');titles.append(this.inspectorTitle); actions.append(info, iconButton('close', 'Close', () => this.closePanel())); heading.append(titles, actions); this.inspector.append(heading, this.inspectorBody);
    document.addEventListener('keydown', event => {
      if (this.glossaryTable) return;
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || (policyComposing() || phoneticComposing() || threadComposing()) || [...this.sessions.values()].some(s => s.composing)) return;
      if (document.querySelector('dialog[open], .floating-panel:popover-open')) return;
      if (!this.sourceEditor && workbenchKey(event, {research: () => this.keyboardPanel('research'), alignment: async () => {if (this.active && this.edition) await this.toggleAlignment(this.active, this.edition.translation_edition_id);}, appearance: () => this.openPanel('appearance'), tools: async () => this.focusTools(), ready: async () => {if (this.active) await this.markReady(this.active);}, unresolved: direction => this.moveUnresolved(direction), mapping: direction => {if (this.panel === 'alignment' && this.inspectorMotion.open) this.inspectorBody.querySelector('.mapping-navigation')?.dispatchEvent(new CustomEvent('kanava-mapping-step', {detail: direction}));}})) return;
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) {if(this.versionWanted&&(this.versionsArea.contains(document.activeElement)||!this.inspectorMotion.open)){void this.closeVersions();return;}if (this.boundary?.wanted && (!this.inspectorMotion.open || this.boundary.disclosure.node.contains(document.activeElement))) void this.closeWordBoundaries(); else void this.closePanel();}
      if ((event.metaKey || event.ctrlKey) && event.key === 's') { event.preventDefault(); void this.flush(true).then(() => notify('Drafts and appearance saved.')).catch(report); }
    });
    window.addEventListener('beforeunload', event => { if (threadComposing() || this.glossaryTable?.pending || [...this.sessions.values()].some(s => s.dirty) || this.appearance.pending || this.sourceEditor?.pending || pendingPolicies() || workspacePending() || pendingPhonetics()) { event.preventDefault(); void this.flush().catch(report); } });
    document.addEventListener('paste', event => { const target = event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[contenteditable]') : null; if (target && !event.defaultPrevented) { event.preventDefault(); insertPlainText(target, event.clipboardData?.getData('text/plain') ?? ''); } });
    document.addEventListener('selectionchange', () => {
      this.showAlignedSelection();
      const selection = window.getSelection(); const parent = selection?.anchorNode instanceof HTMLElement ? selection.anchorNode : selection?.anchorNode?.parentElement;
      const node = parent?.closest<HTMLElement>('[data-side]');
      if(node?.dataset.side==='target'&&this.view==='editor'&&this.scroll.contains(node)&&!this.sourceEditor){const range=capture(node),id=Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment),eid=this.edition?.translation_edition_id;if(range&&eid)this.editingSelection={eid,id,range,text:readText(node)};}
      if(node?.dataset.side==='source'&&this.scroll.contains(node)||selection&&!selection.isCollapsed&&parent&&!this.scroll.contains(parent))this.editingSelection=null;
      this.syncToolbar();if (!node || selection?.isCollapsed) return;
      const captured = capture(node); if (captured && captured.text) { this.selected = captured; this.selectedSide = node.dataset.side as 'source' | 'target'; this.selectionSegment = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment); this.selectionEdition = this.edition?.translation_edition_id ?? null; this.selectionBase = readText(node); }
    });
    document.addEventListener('input',()=>requestAnimationFrame(()=>this.syncToolbar()));
    document.addEventListener('focusin',event=>{if(event.target instanceof HTMLElement&&event.target.closest('.thread-pane textarea,.version-inspector')){this.editingSelection=null;this.syncToolbar();}});
    await this.appearance.load(); await this.reloadLibrary();
    void Promise.all([document.fonts.load('24px \"Noto Serif Tibetan\"', 'བོད་'), document.fonts.load('19px Lora', 'Translation')]).then(fonts => { if (fonts.some(f => f.length === 0)) notify('A bundled font could not load. The current display is using a fallback.', true); }).catch(report);
    const previous = localStorage.getItem('kanava-project'); if (previous && this.projects.some(p => !p.archived && p.project_id === previous)) await this.openProject(previous); else this.empty();
    window.setInterval(() => void this.pollProcessing().catch(() => {}), 1500);
    const pending = await pendingDrafts(); if (pending.length) notify(`${pending.length} local draft${pending.length === 1 ? '' : 's'} available for recovery. Open the corresponding passage to review.`);
  }
  private async flush(includeAppearance = false) { await flushThreadInput(); await this.glossaryTable?.flush(); await flushPhonetics(); await flushWorkspace(); await flushPolicies(); await this.sourceEditor?.flush(); await this.viewport?.flush(); await Promise.all([...this.sessions.values()].map(s => s.flush()).concat(includeAppearance ? [this.appearance.save()] : [])); if ([...this.sessions.values()].some(s => s.conflicted)) throw new Error('A draft has a save conflict. Its local recovery copy is retained.'); }
  private async reloadLibrary() {this.projects=await api<Project[]>('/projects');}
  private async openLibrary() {
    if(this.libraryModal?.open){this.libraryBrowser?.focus();return;}
    if(!this.project&&this.libraryBrowser){this.libraryBrowser.focus();return;}
    const modal=dialog('Library',true),content=el('div');this.libraryModal=modal;modal.classList.add('library-dialog');modal.append(content);
    const browser=new LibraryBrowser(content,this.project?.project.project_id??null,async id=>{await this.openProject(id);modal.close();});this.libraryBrowser=browser;
    modal.addEventListener('close',()=>{browser.dispose();if(this.libraryModal===modal)this.libraryModal=null;});
    let fade=modal.animate({opacity:[0,1],transform:['translateY(-6px)','translateY(0)']},motion()),closing=false;
    const close=modal.close.bind(modal);modal.close=(value?:string)=>{if(closing||!modal.open)return;closing=true;modal.inert=true;const opacity=Number(getComputedStyle(modal).opacity);fade.cancel();fade=modal.animate({opacity:[opacity,0],transform:['translateY(0)','translateY(-4px)']},{...motion(),fill:'forwards'});void fade.finished.catch(()=>{}).then(()=>close(value));};
    modal.addEventListener('cancel',event=>{event.preventDefault();modal.close();});
    await browser.mount();browser.focus();
  }
  private syncToolbar() {
    const eid=this.edition?.translation_edition_id,editing=this.view==='editor'&&!this.sourceEditor;
    const selection=this.editingSelection,session=selection?this.sessions.get(selection.id):null;
    const composing=[...this.sessions.values()].some(value=>value.composing);
    const exact=!!selection&&selection.eid===eid&&!!session&&session.node.isConnected&&!session.conflicted&&readText(session.node)===selection.text;
    for(const control of this.top.querySelectorAll<HTMLButtonElement>('.icon-control[data-editing]')) {
      const action=control.dataset.action!;
      control.disabled=!editing||composing||(action==='undo'||action==='redo'? !eid||undoPassage(eid,action==='redo')===null:!exact);
      if(action==='bold'||action==='italic')control.setAttribute('aria-pressed',String(editing&&exact&&document.queryCommandState(action)));
    }
    for(const name of ['research','notes'])this.top.querySelector(`[data-action="${name}"]`)?.setAttribute('aria-pressed',String(this.inspectorMotion.open&&this.panel===name));
    for(const control of this.appbar.querySelectorAll<HTMLElement>('[data-panel]'))control.setAttribute('aria-current',this.inspectorMotion.open&&this.panel===control.dataset.panel?'true':'false');
  }
  private formatSelection(command:'bold'|'italic'|'link') {
    const selection=this.editingSelection;if(!selection||selection.eid!==this.edition?.translation_edition_id||this.view!=='editor')return;
    const session=this.sessions.get(selection.id);if(!session||session.composing||session.conflicted||readText(session.node)!==selection.text)return;
    this.active=selection.id;session.node.focus({preventScroll:true});restoreSelection(session.node,selection.range);
    if(command==='link')this.linkDialog();else session.format(command);this.syncToolbar();
  }
  private async toggleContext(name:'research'|'notes') {if(this.inspectorMotion.open&&this.panel===name){await this.closePanel();return;}if(this.selectionSegment&&this.selectionEdition===this.edition?.translation_edition_id)await this.activate(this.selectionSegment);await this.openPanel(name);}
  private async keyboardPanel(panel: 'research' | 'alignment') {
    const eid = this.edition?.translation_edition_id; if (!eid) return;
    const id = panel === 'research' && this.selectionEdition === eid ? this.selectionSegment ?? this.active : this.active;
    if (id) await this.activate(id);
    if (this.edition?.translation_edition_id === eid) await this.openPanel(panel);
  }
  private empty() {this.renderHeader();this.scroll.replaceChildren();const section=el('section','library-home'),content=el('div');section.append(el('h1','','Library'),content);this.scroll.append(section);this.libraryBrowser?.dispose();this.libraryBrowser=new LibraryBrowser(content,null,id=>this.openProject(id));void this.libraryBrowser.mount().catch(report);}
  private importDialog() {
    const modal = dialog('New translation', true); const title = input('', 'Text title'); const author = input('', 'Author'); const mode = select([{label: 'Paste Tibetan text', value: 'paste'}, {label: 'Lotsawa House URL', value: 'url'}], 'paste');
    const text = el('div', 'source-import tibetan editable'); text.contentEditable = 'true'; text.role = 'textbox'; text.ariaMultiLine = 'true'; text.dataset.placeholder = 'Paste the Tibetan source here…'; text.setAttribute('aria-label', 'Tibetan source');
    text.addEventListener('paste', e => { e.preventDefault(); insertPlainText(text, e.clipboardData?.getData('text/plain') ?? ''); });
    const url = input('', 'https://www.lotsawahouse.org/bo/…'); url.type = 'url'; url.hidden = true; mode.onchange = () => { text.hidden = mode.value !== 'paste'; url.hidden = mode.value !== 'url'; };
    const metadata = el('div', 'form-columns'); metadata.append(field('Title', title), field('Author', author));
    const submit = button('Create project', async () => { submit.disabled = true; try { const result = await api<{project: Project}>('/projects', 'POST', {title: title.value, author: author.value, text: mode.value === 'paste' ? readText(text) : null, url: mode.value === 'url' ? url.value : null, target_language: 'en'}); modal.close(); await this.reloadLibrary(); await this.openProject(result.project.project_id); } finally { submit.disabled = false; } }, 'primary');
    modal.append(metadata, field('Source', mode), text, url, el('p', 'muted', 'The imported source is retained unchanged. Corrections create a source edition.'), submit); text.focus();
  }
  private async openProject(id: string) {
    await this.closeGlossaryTable(false);
    clearAlignmentHighlight();
    await this.flush(); if(this.project?.project.project_id!==id){await this.closeVersions(false);await this.closePanel(false);this.threadPane?.dispose();this.threadPane=null;} this.sourceEditor?.dispose(); this.sourceEditor = null; const sequence = ++this.loadSequence; const project = await api<ProjectDetail>(`/projects/${id}`); if (sequence !== this.loadSequence) return;
    let saved: {view?: 'editor' | 'reader'; editionId?: string; projectSourceId?: string; projectSourceVersion?: string; sourceDraftId?: string | null; searchQuery?:string; searchScope?:string; passageFilter?:string} = {};
    try { const parsed = JSON.parse(localStorage.getItem(`kanava-workspace:${this.appearance.libraryId}:${id}`) ?? '{}'); if (parsed && typeof parsed === 'object') saved = parsed; } catch { /* Invalid navigation preferences do not block a project. */ }
    const portable = await loadWorkspace(id, this.appearance.libraryId); if (sequence !== this.loadSequence) return;
    if (portable.version > 0 || portable.preferences.editionId) saved = {...portable.preferences, editionId: portable.preferences.editionId ?? undefined, projectSourceId: portable.preferences.projectSourceId ?? undefined, projectSourceVersion: portable.preferences.projectSourceVersion ?? undefined};
    applyWorkspace(id, this.inspector);
    this.searchQuery=typeof saved.searchQuery==='string'?saved.searchQuery:'';this.searchScope=searchScopes.some(([value])=>value===saved.searchScope)?saved.searchScope!:'all';this.passageFilter=passageFilters.some(([value])=>value===saved.passageFilter)?saved.passageFilter!:'all';
    this.view = saved.view === 'reader' ? 'reader' : 'editor';
    await this.appearance.setContext(id, this.view); if (sequence !== this.loadSequence) return;
    this.project = project; this.edition = (saved.projectSourceId === project.project.selected_source_edition_id && saved.projectSourceVersion === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id ? project.editions.find(e => !e.archived && e.translation_edition_id === saved.editionId) : null) ?? project.editions.find(e => !e.archived && e.source_edition_id === project.project.selected_source_edition_id && e.text_version_id === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id && e.purpose === 'readable') ?? project.editions.find(e => !e.archived) ?? null;
    this.active = null; this.activeState = null; this.editingSelection=null; this.selected = null; this.jobs = []; this.runDetails.clear(); localStorage.setItem('kanava-project', id); this.renderHeader();
    if (!this.edition) { this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.top.replaceChildren(button('Manage editions', () => this.manage(), 'primary')); this.scroll.replaceChildren(el('p', 'muted', 'All translation editions are archived. Restore an edition from Manage editions.')); return; }
    if (saved.sourceDraftId) { const draft = await api<SourceDraftState>(`/source-drafts/${saved.sourceDraftId}`); if (draft.project_id === id && draft.state === 'editing') { await this.startSourceDraft(draft); return; } }
    await this.loadRows();
    const tableId=localStorage.getItem(this.glossaryTableKey());if(tableId&&this.project?.project.project_id===id)await this.openGlossaryTable(tableId);
  }
  private renderHeader() {
    this.toolbarObserver?.disconnect();this.top.removeAttribute('data-overflow-left');this.top.removeAttribute('data-overflow-right');this.menu?.dispose();this.navigation?.dispose();this.navigation=null;this.top.replaceChildren();this.appbar.replaceChildren();
    const project=this.project,edition=this.edition;
    this.root.setAttribute('data-project',project?.project.project_id??'');this.root.setAttribute('data-view',this.view);
    document.title=project?`${project.project.title} — Kanava`:'Library — Kanava';this.main.setAttribute('aria-label',project?.project.title??'Library');
    this.appbar.setAttribute('aria-label','Application navigation');
    const links=el('nav','app-links');links.setAttribute('aria-label','Application');
    links.append(button('Library',()=>this.openLibrary(),'quiet app-link'));
    if(project) {
      links.append(button('Workspace',()=>{this.appearance.retainCaret();workspaceDialog(project.project.project_id,this.inspector,()=>{this.appearance.restoreCaret();});},'quiet app-link'),button('Manage',()=>this.manage(),'quiet app-link'));
      for(const [label,name] of [['Glossary','glossary'],['Guidelines','guidelines'],['Appearance','appearance'],['Processing','processing']]) {
        const control=button(label,()=>this.openPanel(name),'quiet app-link');control.dataset.panel=name;control.setAttribute('aria-label',label);
        if(name==='processing'){this.processingLabel=el('span','visually-hidden processing-label');this.processingLabel.id='processing-state';control.setAttribute('aria-describedby',this.processingLabel.id);control.append(this.processingLabel);}
        links.append(control);
      }
    }
    const create=iconButton('plus','New translation',()=>this.importDialog());
    const publish=button('Publish',async()=>{if(this.project&&this.edition)await new Publications(this.project,this.edition,()=>this.flush(true),this.appearance).open();},'primary publish-button');publish.disabled=!edition||!!this.sourceEditor;
    const menu=iconButton('menu','Application menu',()=>this.menu?.toggle());this.menu=new FloatingPanel(menu,'Application menu',true);this.menu.body.classList.add('app-menu');
    for(const [label,action] of [['Manage library',()=>this.manage(true)],['Backups',()=>this.openPanel('backups')],['Dictionaries',()=>this.openPanel('dictionaries')],['Appearance',()=>this.openPanel('appearance')],['Keyboard shortcuts',()=>keyboardHelp()]] as const) {
      const item=button(label,async()=>{await this.menu?.set(false,true);await action();},'quiet');item.setAttribute('role','menuitem');this.menu.body.append(item);
    }
    this.menu.body.append(el('small','muted menu-caption','Local library · single user'));this.appbar.append(links,create,publish,menu);
    if(!project||!edition)return;
    if(this.sourceEditor){this.top.append(button('Return to translations',()=>this.endSourceEdit(),'quiet'));return;}
    const toolbar=el('div','editor-toolbar');toolbar.setAttribute('aria-label',this.view==='editor'?'Editor controls':'Reader controls');
    const filters=el('div','editor-filters'),actions=el('div','editor-actions');actions.setAttribute('role','group');actions.setAttribute('aria-label','Text actions');
    const search=input(this.searchQuery,'Search passages…');search.type='search';search.autocomplete='off';search.setAttribute('aria-label','Search text');search.className='text-search';
    const scope=select(searchScopes.map(([value,label])=>({value,label})),this.searchScope);scope.setAttribute('aria-label','Search scope');scope.className='search-scope';
    const status=select(passageFilters.map(([value,label])=>({value,label})),this.passageFilter);status.setAttribute('aria-label','Passage filter');status.className='passage-filter';
    const applySearch=async()=>{this.searchQuery=search.value;this.searchScope=scope.value;this.passageFilter=status.value;this.rememberView();this.active=null;this.activeState=null;if(this.inspectorMotion.open)await this.renderPanel();await this.loadRows();};
    search.onchange=scope.onchange=status.onchange=()=>void applySearch().catch(report);
    const editionMenu=select(project.editions.filter(e=>!e.archived).map(e=>({label:`${e.name} · ${e.target_language}`,value:e.translation_edition_id})),edition.translation_edition_id);
    editionMenu.className='edition-menu';editionMenu.setAttribute('aria-label','Translation edition');editionMenu.title=edition.name;
    editionMenu.onchange=()=>{
      const selected=editionMenu.value,outgoing=[...this.scroll.querySelectorAll<HTMLElement>('[contenteditable="true"]')];
      editionMenu.disabled=true;this.scroll.inert=true;outgoing.forEach(node=>{node.contentEditable='false';node.removeAttribute('role');});
      void(async()=>{try{await this.flush();this.edition=project.editions.find(e=>e.translation_edition_id===selected)!;this.active=null;this.activeState=null;this.editingSelection=null;this.rememberView();this.renderHeader();if(this.inspectorMotion.open)await this.renderPanel();await this.loadRows();}
      finally{this.scroll.inert=false;editionMenu.disabled=false;outgoing.filter(node=>node.isConnected).forEach(node=>{node.contentEditable='true';node.role='textbox';});}})().catch(report);
    };
    filters.append(search,scope,status,editionMenu);
    const add=(icon:NavigationIcon,label:string,action:()=>void|Promise<void>)=>{const control=iconButton(icon,label,action);actions.append(control);return control;};
    add('edition','Add edition',()=>this.editionDialog());
    const source=project.source_editions.find(s=>s.source_edition_id===edition.source_edition_id)!;add('source',source.name,()=>this.sourceDialog()).title='Source editions · '+source.name;
    actions.append(el('span','action-divider'));
    for(const [icon,label,action] of [['undo','Undo',()=>this.undoEdition()],['redo','Redo',()=>this.undoEdition(true)],['bold','Bold',()=>this.formatSelection('bold')],['italic','Italic',()=>this.formatSelection('italic')],['link','Link',()=>this.formatSelection('link')]] as const){const control=add(icon,label,action);control.dataset.editing='true';if(icon==='bold'||icon==='italic')control.setAttribute('aria-pressed','false');}
    actions.append(el('span','action-divider'));
    const view=add(this.view==='reader'?'editor':'reader',this.view==='reader'?'Editor':'Reader',async()=>{const keyboard=document.activeElement===view;await this.switchView(this.view==='editor'?'reader':'editor');if(keyboard)this.top.querySelector<HTMLElement>('[data-action="view"]')?.focus({preventScroll:true});});view.dataset.action='view';view.setAttribute('aria-pressed',String(this.view==='reader'));
    const research=add('research','Research',()=>this.toggleContext('research'));research.setAttribute('aria-pressed','false');
    const notes=add('notes','Notes',()=>this.toggleContext('notes'));notes.setAttribute('aria-pressed','false');
    actions.append(el('span','action-divider'));
    add('previous','Previous unresolved',()=>this.moveUnresolved(-1));add('next','Next unresolved',()=>this.moveUnresolved(1));
    add('search','Search entire project',async()=>{await this.flush();await projectSearch(project.project.project_id,match=>this.navigateProjectMatch(match));});
    const navigate=add('navigate','Navigate passages',()=>this.navigation?.toggle());navigate.disabled=true;this.navigation=new FloatingPanel(navigate,'Passage navigation');this.navigation.body.classList.add('navigation-popover');
    toolbar.append(filters,actions);this.top.append(toolbar);toolbar.setAttribute('role','group');
    const overflow=()=>{this.top.dataset.overflowLeft=String(toolbar.scrollLeft>1);this.top.dataset.overflowRight=String(toolbar.scrollLeft+toolbar.clientWidth<toolbar.scrollWidth-1);};toolbar.addEventListener('scroll',overflow,{passive:true});this.toolbarObserver=new ResizeObserver(overflow);this.toolbarObserver.observe(toolbar);overflow();this.syncToolbar();
  }
  private rememberView(view = this.view) {
    if (!this.project || !this.edition) return;
    const value = {view, searchQuery: this.searchQuery, searchScope: this.searchScope, passageFilter: this.passageFilter,
      editionId: this.edition.translation_edition_id, projectSourceId: this.project.project.selected_source_edition_id,
      projectSourceVersion: this.project.source_editions.find(s => s.source_edition_id === this.project!.project.selected_source_edition_id)?.active_text_version_id ?? null,
      sourceDraftId: this.sourceEditor?.id ?? null};
    updateWorkspace(this.project.project.project_id, value);
    try { localStorage.setItem(`kanava-workspace:${this.appearance.libraryId}:${this.project.project.project_id}`, JSON.stringify(value)); }
    catch { notify('The local view recovery copy could not be saved. Library persistence will still be attempted.', true); }
  }
  private switchView(view: 'editor' | 'reader', position?: ReadingPosition) {
    const project = this.project?.project.project_id, edition = this.edition?.translation_edition_id;
    const controls=[...this.top.querySelectorAll<HTMLButtonElement>('[data-action=view],[data-action=navigate]')];controls.forEach(control=>control.disabled=true);
    const change = this.viewFlight.catch(() => {}).then(async () => {
      if (this.sourceEditor || this.project?.project.project_id !== project || this.edition?.translation_edition_id !== edition) return;
      await this.changeView(view, position);
    });
    this.viewFlight = change;return change.finally(()=>{for(const control of controls)if(control.isConnected)control.disabled=false;});
  }
  private async changeView(view: 'editor' | 'reader', position?: ReadingPosition) {
    if (!this.project || !this.edition) return; this.rememberView(view);
    const project = this.project.project.project_id, edition = this.edition.translation_edition_id;const current = () => !this.sourceEditor && this.project?.project.project_id === project && this.edition?.translation_edition_id === edition;
    const anchor = position ?? (this.view === 'reader' ? this.viewport?.location() : null); const selected = this.selected && this.selectionSegment === anchor?.segment_id && this.selectedSide === 'target' ? this.selected : null;
    const first = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(node => node.getBoundingClientRect().bottom > this.scroll.getBoundingClientRect().top);
    const activeRow = this.active ? this.scroll.querySelector<HTMLElement>(`[data-segment="${this.active}"]`) : null;
    const bounds = this.scroll.getBoundingClientRect(); const activeVisible = activeRow && activeRow.getBoundingClientRect().bottom > bounds.top && activeRow.getBoundingClientRect().top < bounds.bottom;
    const id = anchor?.segment_id ?? (activeVisible ? this.active! : Number(first?.dataset.segment ?? 1));
    const controls = this.scroll.querySelector<HTMLElement>('.reading-toolbar'); if (controls) controls.hidden = true;
    try {
    await this.flush();if (!current()) return;this.view = view;
    await this.appearance.setContext(project, view);if (!current()) return;this.rememberView();this.renderHeader();await this.loadRows();if (!current()) return;
    const viewport = this.viewport;
    if (view === 'reader') { if (!viewport?.location() || id > 1) await viewport?.jump(id); }
    else { await viewport?.jump(id, anchor ?? undefined);if (!current() || this.viewport !== viewport) return;await this.activate(id);if (!current() || this.viewport !== viewport) return;
      // Native centering loses large virtual-document offsets. Place the
      // target's logical text point through the measured viewport instead.
      const location = viewport?.location();if (location) await viewport!.jump(id, {...location, side: 'target', offset: anchor?.side === 'target' ? anchor.offset : 0, inset: this.scroll.clientHeight / 2});
      if (!current() || this.viewport !== viewport) return;const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .target-text`); if (position && node) { node.focus({preventScroll: true}); if (selected) restoreSelection(node, selected); } }
    } finally { if (controls) controls.hidden = false; }
  }
  private async manage(library = false) {
    await this.flush();
    await new ManagementDialog(library ? null : this.project, {refresh: async id => {
      await this.flush(); await this.reloadLibrary();
      const next = id ?? this.projects.find(p => !p.archived && p.project_id === this.project?.project.project_id)?.project_id ?? this.projects.find(p => !p.archived)?.project_id;
      if (next) await this.openProject(next);
      else { this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.project = null; this.edition = null; this.top.replaceChildren(); void this.closePanel(false); this.empty(); }
    }}).open();
  }
  private async editionDialog() {
    if (!this.project || !this.edition) return; const project = this.project, parent = this.edition; const modal = dialog('Add translation edition'); const name = input('', 'Edition name'); const lang = input(parent.target_language); const purpose = select(['close', 'readable', 'custom'].map(x => ({label: x, value: x})), 'custom');
    modal.append(field('Name', name), field('Language tag', lang, 'For example en, fr, de or zh.'), field('Editorial purpose', purpose), button('Create edition', async () => { await api(`/projects/${project.project.project_id}/editions`, 'POST', {name: name.value, language: lang.value, purpose: purpose.value, source_edition_id: parent.source_edition_id, text_version_id: parent.text_version_id, parent_edition_id: null}); modal.close(); await this.openProject(project.project.project_id); }, 'primary'));
  }
  private async sourceDialog() {
    if (!this.edition || !this.project) return; await this.flush(); const project = await api<ProjectDetail>(`/projects/${this.project.project.project_id}`); this.project=project;
    const visible=this.scroll.getBoundingClientRect(),activeRow=this.active?this.scroll.querySelector<HTMLElement>(`[data-segment="${this.active}"]`):null;
    const activeBounds=activeRow?.getBoundingClientRect();const passageHere=activeBounds&&activeBounds.bottom>visible.top&&activeBounds.top<visible.bottom?this.active!:this.viewport?.segmentId;
    const drafts=await api<SourceDraftState[]>(`/projects/${project.project.project_id}/source-drafts`); const modal=dialog('Source editions',true);
    modal.append(el('p','muted','The original source is retained. Edits are saved as a source-edition draft before a new immutable version is checkpointed.'));
    for (const source of project.source_editions.filter(s=>!s.archived)) {
      const section=el('section','source-edition-entry');const name=input(source.name);const commands=el('div','panel-actions');section.append(field(source.is_original?'Original source':'Source edition',name));
      const pending=drafts.find(d=>d.state==='editing'&&[d.parent_source_edition_id,d.working_source_edition_id].includes(source.source_edition_id));
      commands.append(button(pending?'Resume source draft':'Edit source',async()=>{const draft=pending??await api<SourceDraftState>(`/source-editions/${source.source_edition_id}/drafts/open`,'POST',{operation_id:operation(),base_text_version_id:source.active_text_version_id});const passage=!pending&&draft.base_text_version_id===this.edition?.text_version_id?passageHere:undefined;modal.close();await this.startSourceDraft(draft,passage);},'primary'),button('Rename source edition',async()=>{await api(`/source-editions/${source.source_edition_id}`,'PATCH',{expected_revision:source.entity_version,name:name.value});modal.close();await this.openProject(project.project.project_id);},'quiet'));
      const editions=project.editions.filter(e=>e.source_edition_id===source.source_edition_id);const versions=[...new Set(editions.map(e=>e.text_version_id))];
      for(const [index,version]of versions.entries())commands.append(button(version===source.active_text_version_id?'Use this source edition':`Open earlier source · ${index+1}`,async()=>{await api(`/projects/${project.project.project_id}`,'PATCH',{expected_version:project.project.entity_version,title:project.project.title,author:project.project.author,description:project.project.description,archived:project.project.archived,selected_source_edition_id:source.source_edition_id});modal.close();await this.openProject(project.project.project_id);const chosen=editions.find(e=>e.text_version_id===version&&e.purpose==='readable')??editions.find(e=>e.text_version_id===version);if(chosen&&this.edition?.translation_edition_id!==chosen.translation_edition_id){await this.flush();this.edition=chosen;this.rememberView();this.renderHeader();await this.loadRows();}},'quiet'));
      commands.append(button('Compare with ancestor', () => compareSource(project.project.project_id, source.active_text_version_id), 'quiet'));
      section.append(commands);modal.append(section);
    }
    if(this.edition){const path=`/sources/${this.edition.text_version_id}/lineage`;type LineagePage={entries:{parent_segment_ids:number[];child_segment_ids:number[];relation:string}[];total:number;next_after:number|null};const first=await api<LineagePage|null>(path+'?after=0');if(first){const details=el('details'),body=el('div'),nav=el('div','panel-actions');details.append(el('summary','','Source correspondence'),body,nav);const render=(page:LineagePage)=>{body.replaceChildren();for(const entry of page.entries)body.append(el('p','muted',`${entry.parent_segment_ids.join(', ')} → ${entry.child_segment_ids.join(', ')||'removed'} · ${entry.relation.replaceAll('_',' ')}`));nav.replaceChildren();nav.append(button('First correspondences',()=>{render(first);},'quiet'));if(page.next_after!==null)nav.append(button('More correspondences',async()=>{render((await api<LineagePage>(path+'?after='+page.next_after)));},'quiet'));};render(first);modal.append(details);}}
  }
  private async startSourceDraft(draft:SourceDraftState,passage?:number) {
    await this.closeVersions(false);
    if(!this.project||!this.edition||draft.project_id!==this.project.project.project_id)return;
    await this.flush();this.viewport?.dispose();this.viewport=null;this.sessions.clear();this.sourceEditor?.dispose();this.disposeBoundaries();void this.closePanel(false);
    this.edition=this.project.editions.find(e=>e.source_edition_id===draft.parent_source_edition_id&&e.text_version_id===draft.base_text_version_id&&e.purpose==='readable')??this.edition;
    this.sourceEditor=new SourceEditor(this.scroll,draft,this.edition,this.appearance.libraryId,()=>this.endSourceEdit(),()=>this.rememberView());this.view='editor';await this.appearance.setContext(this.project.project.project_id,'editor');this.renderHeader();this.rememberView();await this.sourceEditor.mount(passage);
  }
  private async endSourceEdit(){if(!this.project)return;const id=this.project.project.project_id;await this.sourceEditor?.flush();this.sourceEditor?.dispose();this.sourceEditor=null;this.rememberView();await this.openProject(id);}
  private async loadRows(query = this.searchQuery) {
    await this.closeVersions(false);
    clearAlignmentHighlight();
    if (!this.edition) return; await this.flush(); const sequence = ++this.loadSequence;
    this.disposeBoundaries(); this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.phonetics.clear();
    this.scroll.replaceChildren(el('p', 'muted', 'Loading text…'));
    this.recoveries = await pendingDrafts(); if (sequence !== this.loadSequence) return;
    const viewport = new TextViewport(this.scroll, this.edition, this.appearance.libraryId,
      async (id, pane) => { await this.activate(id); if (pane) await this.openPanel(pane); },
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
        release: id => { this.sessions.get(id)?.dispose(); this.sessions.delete(id); },
      } : undefined, async()=>{
        if(this.viewport!==viewport)return;const position=viewport.location();await this.flush();if(this.viewport!==viewport)return;
        await this.loadRows();if(position&&this.viewport?.contains(position.segment_id))await this.viewport.jump(position.segment_id,position);
      },this.navigation?.body);
    if(this.annotationTarget&&this.annotationTarget.eid!==this.edition?.translation_edition_id&&this.panel==='annotations'){this.annotationTarget=null;void this.closePanel(false);}
    void this.refreshNoteCounts(true).catch(report);
    this.viewport = viewport; const navigation=this.navigation; if(navigation)navigation.trigger.disabled=true; await viewport.mount(query,this.searchScope,this.passageFilter); if (sequence !== this.loadSequence) viewport.dispose(); else {if(navigation===this.navigation&&navigation)navigation.trigger.disabled=false;this.syncToolbar();}
  }
  private renderRow(row: Row, unit: ViewUnit) {
    const eid = this.edition!.translation_edition_id;
      const article = el('article', 'segment-row pair-row'); article.classList.toggle('active', this.active === row.segment.segment_id); article.dataset.segment = String(row.segment.segment_id); article.dataset.edition = eid; article.dataset.kind = row.segment.type; article.dataset.ready = String(unit.ready); article.dataset.findings = String(row.findings ?? 0);
      // The gutter carries the passage's number and state. Its controls serve the pointer; the translation is the passage's one tab stop.
      const rail = el('div', 'segment-rail'), heading = el('div', 'rail-line'), marks = el('div', 'passage-marks'); const number = button(String(row.segment.segment_id).padStart(2, '0'), () => this.activate(row.segment.segment_id), 'segment-number'); number.setAttribute('aria-label', `Inspect passage ${row.segment.segment_id}`); number.tabIndex = -1;
      const state = glyph('translated'); state.classList.add('passage-state'); state.setAttribute('role', 'img'); heading.append(number, state); marks.append(el('span', 'style-tag')); rail.append(heading, marks);
      const source = el('div', 'source-text tibetan'); source.lang = 'bo'; source.dataset.side = 'source'; source.textContent = row.segment.source_text; source.addEventListener('mouseup', () => void this.activate(row.segment.segment_id).catch(report));
      const targetWrap = el('div', 'target-wrap'); const target = el('div', 'target-text editable'); target.lang = this.edition!.target_language; target.dataset.side = 'target'; target.dataset.placeholder = 'Translation will appear here. You can also begin writing.'; target.setAttribute('aria-label', `Translation passage ${row.segment.segment_id}`);
      const status = el('span', 'save-status'); const passage = new PassageStatus(state, status, stageOf(unit.ready, !!row.draft, !!row.head), row.draft?.alignment_valid ?? true);
      {
        target.contentEditable = 'true'; target.role = 'textbox'; target.ariaMultiLine = 'true';
        const session = new DraftSession(eid, row, target, passage, () => { if (this.active === row.segment.segment_id) this.activeState = null; article.dataset.ready = 'false'; readyState(article.querySelector('.ready-action'), false); },this.appearance.libraryId); this.sessions.set(row.segment.segment_id, session);
        target.addEventListener('input',()=>{article.dataset.ready = 'false'; readyState(article.querySelector('.ready-action'), false); clearAlignmentHighlight();if(this.active===row.segment.segment_id&&this.panel==='alignment'&&this.inspectorMotion.open&&readText(target)!==(this.activeState?.draft?.text??this.activeState?.head?.target_text??'')){this.inspectorBody.replaceChildren(el('p','finding','Translation edited. The previous mapping is stale.'),button('Refresh mapping',async()=>{await session.flush();await this.activate(row.segment.segment_id);},'primary'));}});
        target.addEventListener('kanava:undo', event => void this.undoEdition((event as CustomEvent<boolean>).detail).catch(report));
        target.addEventListener('kanava:next-passage', () => void this.moveEditor(row.segment.segment_id, 1).catch(report));
        target.addEventListener('keydown', event => this.editorKey(event, row.segment.segment_id));
        target.addEventListener('focus', () => { if(this.active!==row.segment.segment_id||!this.activeState)void this.activate(row.segment.segment_id).catch(report); });
        const actions = el('div', 'row-actions'), tools = el('div', 'pair-tools');
        tools.setAttribute('role', 'toolbar'); tools.setAttribute('aria-label', `Passage ${row.segment.segment_id} tools`); tools.setAttribute('aria-keyshortcuts', 'Control+Alt+P Meta+Alt+P');
        const ready = pairTool('ready', 'Mark Ready', () => this.markReady(row.segment.segment_id)); readyState(ready, unit.ready);
        const map = pairTool('alignment', 'Alignment', () => this.toggleAlignment(row.segment.segment_id, eid));
        map.setAttribute('aria-expanded', 'false'); map.setAttribute('aria-controls', 'passage-inspector');
        const boundaries = pairTool('boundaries', 'Word boundaries', () => this.editWordBoundaries(row.segment.segment_id, eid));
        boundaries.setAttribute('aria-expanded', 'false'); boundaries.setAttribute('aria-controls', `word-boundaries-${eid}-${row.segment.segment_id}`);
        const style=pairTool('style','Passage style',()=>this.styleMenu(style,session.row,eid));style.removeAttribute('aria-pressed');style.setAttribute('aria-haspopup','menu');style.setAttribute('aria-expanded','false');
        const annotations=pairTool('annotations','Annotations',()=>this.toggleAnnotations(row.segment.segment_id,eid));
        annotations.setAttribute('aria-expanded','false');annotations.setAttribute('aria-controls','passage-inspector');
        const versions=pairTool('versions','Versions',()=>this.toggleVersions(row.segment.segment_id,eid));versions.setAttribute('aria-expanded','false');versions.setAttribute('aria-controls','translation-versions');
        tools.append(boundaries, map, annotations, versions, ready, style); tools.addEventListener('keydown', event => toolbarKey(event, tools, target)); actions.append(status, tools);
        const conflict = button('Resolve save conflict', async () => {
          if (session.failed) { await session.flush(); conflict.hidden = !session.failed && !session.conflicted; return; }
          const modal = dialog('Resolve saved and local text', true);
          const local = el('div', 'translation-preview editable'); local.contentEditable = 'true'; local.role = 'textbox'; local.ariaMultiLine = 'true'; local.setAttribute('aria-label', 'Text to keep'); renderText(local, readText(target), extractMarks(target));
          const state = await api<SegmentState>(`/editions/${eid}/segments/${row.segment.segment_id}`);
          modal.append(el('h3', '', 'Saved text'), el('div', 'translation-preview', state.draft?.text ?? state.head?.target_text ?? ''), el('h3', '', 'Your text · edit to merge'), local,
            button('Save this text as a new draft', async () => { session.rebase(state); renderText(target, readText(local), extractMarks(local)); session.changed(); await session.flush(); conflict.hidden = !session.conflicted; if (!session.conflicted) modal.close(); }, 'primary'));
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
      const sourceWrap = el('div', 'source-wrap'); sourceWrap.append(source); article.append(rail, sourceWrap, targetWrap); this.syncPairControls(article); if (row.segment.boundary_uncertain) article.title = row.segment.boundary_reason ?? 'Uncertain source boundary'; this.formatRow(article, row.formatting ?? row.segment.initial_formatting); return article;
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
  private async moveUnresolved(direction:number) {
    if(!this.edition||!this.viewport||this.unresolvedFlight||[...this.sessions.values()].some(s=>s.composing))return;
    const eid=this.edition.translation_edition_id,query=this.searchQuery,scope=this.searchScope,status=this.passageFilter;
    const focused=document.activeElement?.closest<HTMLElement>('[data-segment]');
    const from=focused&&this.scroll.contains(focused)?Number(focused.dataset.segment):this.viewport.segmentId;
    this.unresolvedFlight=true;
    try {
      await this.flush();
      const result=await api<{segment_id:number|null;remaining:number}>(`/editions/${eid}/unresolved?after=${from}&direction=${direction}&query=${encodeURIComponent(query)}&scope=${scope}&status=${status}`);
      if(this.edition?.translation_edition_id!==eid||this.searchQuery!==query||this.searchScope!==scope||this.passageFilter!==status)return;
      if(result.segment_id===null){notify(result.remaining?`No ${direction>0?'later':'earlier'} unresolved passage in these results.`:'No unresolved passages in these results.');return;}
      if(!this.viewport?.contains(result.segment_id))await this.loadRows();
      if(this.edition?.translation_edition_id!==eid)return;
      await this.viewport?.jump(result.segment_id);await this.activate(result.segment_id);
      if(this.view==='editor'){const target=this.sessions.get(result.segment_id)?.node;if(target){target.focus({preventScroll:true});restoreSelection(target,{start:0,end:0,text:''});}}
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
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); this.linkDialog(); return; }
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
  private async activate(id: number, render = true):Promise<void> {
    const ticket=++this.activationIntent;
    if (!this.edition) return; if (this.selectionSegment !== id || this.selectionEdition !== this.edition.translation_edition_id) this.selected = null; this.active = id; this.scroll.querySelectorAll('.segment-row').forEach(row => row.classList.toggle('active', (row as HTMLElement).dataset.segment === String(id)));
    const eid = this.edition.translation_edition_id; const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`); if (ticket!==this.activationIntent||this.active !== id || this.edition?.translation_edition_id !== eid) return;
    const local=this.sessions.get(id);if(local&&((state.draft?.sequence??0)<local.sequence||(state.head?.revision??0)<local.revision))return this.activate(id,render);
    this.activeState = state; this.syncToolbar();
    this.showAlignedSelection();
    this.syncPairControls();this.syncToolbar();
    if (render && this.inspectorMotion.open && ['alignment', 'history', 'research'].includes(this.panel)) await this.renderPanel();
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
    if(findings)mark('finding',findings,`${findings} AI ${findings===1?'finding':'findings'} to review`,()=>this.showFindings(id,eid));
    if(notes?.total)mark('note',notes.total,`${notes.total} note ${notes.total===1?'thread':'threads'}, ${notes.open} open`,()=>this.showNotes(id,eid)).dataset.open=String(!!notes.open);
  }
  private async showFindings(id:number,eid:string){
    if(!(this.inspectorMotion.open&&this.panel==='alignment'&&this.active===id))await this.toggleAlignment(id,eid);
    this.inspectorBody.querySelector('.review-findings')?.scrollIntoView({block:'start'});
  }
  private async showNotes(id:number,eid:string){if(!(this.inspectorMotion.open&&this.panel==='annotations'&&this.annotationTarget?.id===id&&this.annotationTarget.eid===eid))await this.toggleAnnotations(id,eid);}
  private focusTools(){
    const tools=this.active?this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${this.active}"] .pair-tools`):null;
    if(!tools){notify('Select a passage to reach its tools.');return;}tools.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({preventScroll:true});
  }
  private syncPairControls(only?: HTMLElement) {
    const rows = only ? [only] : [...this.scroll.querySelectorAll<HTMLElement>('.pair-row')];
    for (const row of rows) {
      const id = Number(row.dataset.segment), eid = this.edition?.translation_edition_id;
      const boundaries = this.boundary?.wanted && this.boundary.id === id && this.boundary.eid === eid;
      const alignment = this.alignmentIntent?.id === id && this.alignmentIntent.eid === eid || this.inspectorMotion.open && this.panel === 'alignment' && this.active === id;
      toolState(row.querySelector('.source-word-action'), !!boundaries, boundaries ? 'Close word boundaries' : 'Word boundaries');
      toolState(row.querySelector('.alignment-action'), !!alignment, alignment ? 'Close alignment' : 'Alignment');
      toolState(row.querySelector('.version-action'),this.versionWanted&&this.versionTarget?.id===id&&this.versionTarget.eid===eid,this.versionWanted&&this.versionTarget?.id===id&&this.versionTarget.eid===eid?'Close versions':'Translation versions');
      const notes=this.annotationIntent?.id===id&&this.annotationIntent.eid===eid||this.inspectorMotion.open&&this.panel==='annotations'&&this.annotationTarget?.id===id&&this.annotationTarget.eid===eid;
      const control=row.querySelector<HTMLElement>('.annotation-action'),count=this.noteCountEdition===eid?this.noteCounts.get(id):undefined;
      toolState(control,!!notes,(notes?'Close annotations':'Annotations')+(count?` · ${count.total} ${count.total===1?'thread':'threads'}, ${count.open} open`:''));
      if(control){control.dataset.hasNotes=String(!!count?.total);control.dataset.open=String(!!count?.open);}
      this.syncMarks(row);

    }
  }
  private async toggleAlignment(id: number, eid: string) {
    if (this.edition?.translation_edition_id !== eid) return;
    if (this.alignmentIntent?.id === id && this.alignmentIntent.eid === eid || this.inspectorMotion.open && this.panel === 'alignment' && this.active === id) {await this.closePanel(); return;}
    const intent = {id, eid}; this.alignmentIntent = intent; this.syncPairControls();
    try {
      await this.sessions.get(id)?.flush();
      if (this.alignmentIntent !== intent) return;
      await this.activate(id, false);
      if (this.alignmentIntent !== intent || this.edition?.translation_edition_id !== eid) return;
      await this.openPanel('alignment');
    } finally {if (this.alignmentIntent === intent) this.alignmentIntent = null; this.syncPairControls();}
  }
  private async openPanel(name: string) {
    if(matchMedia(compact).matches)await this.closeVersions(false);
    await this.closeGlossaryTable(false);
    const ticket = ++this.panelIntent;
    await flushPolicies(); if (ticket !== this.panelIntent) return;
    this.returnFocus = document.activeElement as HTMLElement; this.panel = name;
    if (name === 'appearance') this.appearance.retainCaret();
    this.inspector.dataset.panel = name;
    const moving = this.inspectorMotion.set(true); this.syncPairControls();this.syncToolbar();
    await this.renderPanel(); await moving;
  }
  private async closePanel(restoreFocus = true) {
    await flushThreadInput();
    this.panelIntent++; this.alignmentIntent = null; this.annotationIntent = null;
    const moving = this.inspectorMotion.set(false); this.syncPairControls();this.syncToolbar(); clearAlignmentHighlight();
    if (restoreFocus && (this.panel !== 'appearance' || !this.appearance.restoreCaret())) this.returnFocus?.focus({preventScroll: true});
    return moving;
  }
  private async renderPanel() {
    if (!this.inspectorMotion.open) return;
    this.threadPane?.dispose();this.threadPane=null;
    const replacement = el('div', 'inspector-body pane-body'); this.inspectorBody.replaceWith(replacement); this.inspectorBody = replacement;
    const binding = `${this.panel}:${this.edition?.translation_edition_id}:${this.active}`;
    if (binding !== this.renderedPanel) {
      this.renderedPanel = binding;
      requestAnimationFrame(() => {if (replacement.isConnected && replacement.childElementCount && this.inspectorMotion.open) replacement.animate({opacity: [.45, 1]}, motion('fast'));});
    }
    this.inspector.inert = false; this.inspector.dataset.panel = this.panel; this.inspectorTitle.textContent = ({backups: 'Library backups', dictionaries: 'Padma dictionaries', processing: 'Processing', phonetics: 'Transliteration · KVP', appearance: 'Appearance', alignment: 'Alignment', history: 'Revision history', research: 'Research', notes: 'Notes', annotations: 'Notes', glossary: 'Glossary', guidelines: 'Translation guidelines'} as Record<string, string>)[this.panel]; this.inspectorBody.replaceChildren();
    const glossaryInfo=this.inspector.querySelector<HTMLElement>('.glossary-info');if(glossaryInfo){glossaryInfo.hidden=this.panel!=='glossary';glossaryInfo.setAttribute('aria-pressed','false');glossaryInfo.setAttribute('aria-expanded','false');}
    if (this.panel === 'processing') { await this.processingPanel(); return; }
    if (this.panel === 'phonetics') { await this.phoneticsPanel(); return; }
    if (this.panel === 'backups') { await this.flush(); if (replacement.isConnected) await new BackupPane().mount(replacement, () => this.flush(true)); return; }
    if (this.panel === 'dictionaries') { await new DictionaryPane().mount(this.inspectorBody, this.selected?.text ?? ''); return; }
    if (this.panel === 'appearance') { this.appearance.panel(this.inspectorBody); return; }
    if (this.panel === 'glossary' || this.panel === 'guidelines') { await this.policyPanel(); return; }
    if (this.panel === 'notes' || this.panel === 'annotations') { await this.notesPanel(); return; }
    if (!this.active || !this.edition) { this.inspectorBody.append(el('p', 'muted', 'Select a passage to begin.')); return; }
    if (this.panel === 'history') { await this.historyPanel(); return; }
    if (this.panel === 'research') { this.researchPanel(); return; }
    this.alignmentPanel();
  }
  private disposeBoundaries() {
    this.styles?.dispose(); this.styles = null;
    const slot = this.boundary; if (!slot) return;
    if (slot.wanted) slot.editor?.persist(); slot.editor?.restore(); slot.disclosure.dispose(); this.boundary = null; this.syncPairControls();
  }
  private async closeWordBoundaries(slot = this.boundary, persist = true) {
    if (!slot) return;
    if (persist) slot.editor?.persist(); slot.wanted = false;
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
      const state=await api<SegmentState>(`/editions/${eid}/segments/${id}`);
      if (this.boundary !== slot || !slot.wanted || this.edition?.translation_edition_id !== eid) return;
      const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`), source = row?.querySelector<HTMLElement>('[data-side="source"]');
      if (!row || !source) return;
      slot.editor = wordBoundaries(source, state, `kanava-word-boundaries:${this.appearance.libraryId}:${eid}:${id}`, async (boundaries, reason) => {
        await session.flush(); if (session.conflicted) throw new Error('Resolve the translation draft before saving word boundaries.');
        const result = await api<{draft: Draft}>(`/editions/${eid}/segments/${id}/source-tokens`, 'POST', {
          operation_id: operation(), client_id: clientId, expected_sequence: state.draft?.sequence ?? 0,
          expected_parent_revision: state.head?.revision ?? 0, expected_source_snapshot_id: state.source_tokens?.token_snapshot_id ?? null,
          expected_preference_version: state.source_token_preference_version, boundaries, reason});
        session.replace(result.draft);
        if (this.edition?.translation_edition_id === eid && this.active === id) {await this.activate(id); await this.openPanel('alignment');}
        notify('Word grouping saved. Review the translation mapping before accepting a revision.');
      }, () => {void this.closeWordBoundaries(slot, false);});
      slot.disclosure.content.append(slot.editor.node); row.append(slot.disclosure.node);
      this.viewport?.preserveLayout(); slot.editor.focus(); await slot.disclosure.set(true);
    } catch (error) {if (this.boundary === slot) await this.closeWordBoundaries(slot); throw error;}
    finally {control?.removeAttribute('aria-busy'); this.syncPairControls();}
  }
  private alignmentPanel() {
    const state = this.activeState; if (!state || !this.edition || !this.active) return; const eid = this.edition.translation_edition_id, id = this.active;
    const live=this.sessions.get(id);if(live&&(live.dirty||live.composing||live.conflicted||readText(live.node)!==(state.draft?.text??state.head?.target_text??''))){this.inspectorBody.append(el('p','finding','Local edits need a refreshed mapping.'),button('Refresh mapping',async()=>{await live.flush();await this.activate(id);},'primary'));return;}
    const sourceIds = new Set<number>(), targetIds = new Set<number>(); let groups: Alignment[] = structuredClone(state.draft ? state.draft.alignment ?? [] : state.head?.alignment ?? []);
    const saveDraft=async()=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict before changing its mapping.');if(readText(session.node)!==(state.draft?.text??state.head?.target_text??'')||session.sourceSnapshot!==(state.source_tokens?.token_snapshot_id??null)&&session.sourceSnapshot!==null)throw new Error('The text or word grouping changed. Reopen Alignment before saving.');if(!state.source_tokens)throw new Error('Define the source word grouping before linking tokens.');session.setAlignment(groups,state.source_tokens.token_snapshot_id);await session.flush();clearAlignmentHighlight();};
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
      notify('Word grouping adopted. Review the proposed mapping before saving a revision.');
    });if(adoption)this.inspectorBody.append(adoption);
    this.inspectorBody.append(button('Edit KVP phonetics', () => this.openPanel('phonetics'), 'quiet'), el('p', 'muted', 'Select Tibetan and translation tokens, then link them. Every occurrence needs one relationship.'), button('Revision history', () => this.openPanel('history'), 'quiet'));
    const banks = el('div', 'token-banks'); const relationships = el('div', 'relationships');
    const renderTokens = (tokens: Token[], chosen: Set<number>, label: string, tibetan: boolean) => { const section = el('section'); section.append(el('h3', 'eyebrow', label)); const bank = el('div', 'token-bank' + (tibetan ? ' tibetan' : ''));
      for (const token of tokens.filter(t => t.kind !== 'whitespace')) { const b = button(token.text, () => { if (chosen.has(token.token_id)) chosen.delete(token.token_id); else chosen.add(token.token_id); b.classList.toggle('selected', chosen.has(token.token_id)); b.setAttribute('aria-pressed', String(chosen.has(token.token_id))); }, 'token'); b.title = `Token ${token.token_id} · ${token.start}–${token.end}`;b.dataset.tokenId=String(token.token_id);b.classList.toggle('selected',chosen.has(token.token_id));b.setAttribute('aria-pressed',String(chosen.has(token.token_id)));bank.append(b); } section.append(bank); return section; };
    banks.append(renderTokens(state.source_tokens?.tokens ?? [], sourceIds, 'Source', true), renderTokens(state.target_tokens, targetIds, 'Translation', false));
    const kind = select(['lexical', 'punctuation', 'target_grammar', 'source_implicit','transliteration'].map(x => ({label: x.replaceAll('_', ' '), value: x})), 'lexical'); const reason = input('', 'Reason for grammar or implicit meaning');const tag=select(['name','mantra','unknown','untranslatable'].map(value=>({label:value,value})),'name');const tagField=field('Transliteration use',tag);tagField.hidden=true;kind.onchange=()=>tagField.hidden=kind.value!=='transliteration';const selectGroup=(group:Alignment)=>{sourceIds.clear();targetIds.clear();group.source_token_ids.forEach(id=>sourceIds.add(id));group.target_token_ids.forEach(id=>targetIds.add(id));kind.value=group.kind;reason.value=group.reason??'';tag.value=group.transliteration_tag??'name';tagField.hidden=group.kind!=='transliteration';banks.replaceChildren(renderTokens(state.source_tokens?.tokens??[],sourceIds,'Source',true),renderTokens(state.target_tokens,targetIds,'Translation',false));};
    const renderGroups = () => { relationships.replaceChildren(); groups.forEach((group, index) => { const left = (state.source_tokens?.tokens ?? []).filter(t => group.source_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const right = state.target_tokens.filter(t => group.target_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const item = el('div', 'relationship'); item.append(el('span', 'tibetan', left || '∅'), el('span', 'mapping-arrow', '↔'), el('span', '', right || '∅'), button('Edit relationship',()=>navigation.show(index),'quiet'),button('Remove', async () => { groups.splice(index, 1);await saveDraft();renderGroups(); }, 'quiet')); if (group.reason) item.title = group.reason; relationships.append(item); }); navigation.refresh(); };
    const navigation = mappingNavigation(state, () => groups, () => {
      const row = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`);
      const source = row?.querySelector<HTMLElement>('.source-text'), target = row?.querySelector<HTMLElement>('.target-text');
      return source && target ? {source, target} : null;
    }, () => this.edition?.translation_edition_id === eid && this.active === id && !this.sessions.get(id)?.composing && !this.sessions.get(id)?.dirty, selectGroup);
    const link = button('Link selected tokens', async () => { if (!sourceIds.size && !targetIds.size) return; groups = groups.filter(g => !g.source_token_ids.some(t => sourceIds.has(t)) && !g.target_token_ids.some(t => targetIds.has(t))); groups.push({source_token_ids: [...sourceIds].sort((a,b) => a-b), target_token_ids: [...targetIds].sort((a,b) => a-b), kind: kind.value as Alignment['kind'], reason: reason.value || null, transliteration_tag:kind.value==='transliteration'?tag.value:null,transliteration_profile_ref:kind.value==='transliteration'?state.transliteration_profile_ref:null});await saveDraft();sourceIds.clear(); targetIds.clear(); banks.querySelectorAll('.selected').forEach(x => { x.classList.remove('selected'); x.setAttribute('aria-pressed', 'false'); }); renderGroups(); }, 'primary');
    const save = button('Save mapping', async () => { const session = await this.editableSession(id, eid); await session.flush(); if (session.conflicted) return; if (readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '')||session.sourceSnapshot!==(state.source_tokens?.token_snapshot_id??null)&&session.sourceSnapshot!==null) { await this.activate(id); throw new Error('The text changed. Review its refreshed token mapping before saving.'); } const draft = await api<Draft>(`/editions/${eid}/segments/${id}/draft`, 'PUT', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: readText(session.node), source_token_snapshot_id: state.source_tokens?.token_snapshot_id, alignment: groups, marks: session.draft?.marks ?? [], origin: 'human', provenance_ref: null}); session.replace(draft);
      if (draft.alignment_valid) { const result = await api<{revision: Pair; draft: Draft}>(`/editions/${eid}/segments/${id}/commit`, 'POST', {operation_id: operation(), expected_sequence: draft.sequence, expected_parent_revision: session.revision, reason: 'Manual alignment review'}); session.replace(result.draft, result.revision); notify('Revision accepted. Ready remains a separate review decision.'); } else notify(draft.diagnostics.map(d => d.message).join(' '), true); await this.activate(id); }, 'primary');
    const proposals=alignmentProposals(eid,id,{
      prepare:async()=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict before requesting a mapping.');const fresh=await api<SegmentState>(`/editions/${eid}/segments/${id}`);if(!fresh.source_tokens)throw new Error('Define the source word grouping first.');await api(`/editions/${eid}/segments/${id}/alignment-proposals`,'POST',{operation_id:operation(),expected_sequence:fresh.draft?.sequence??0,expected_parent_revision:fresh.head?.revision??0,expected_source_snapshot_id:fresh.source_tokens.token_snapshot_id});},
      decide:async(requestId,decision)=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict first.');const result=await api<{draft:Draft|null}>(`/alignment-proposals/${requestId}/decide`,'POST',{operation_id:operation(),client_id:clientId,decision});if(result.draft&&this.edition?.translation_edition_id===eid&&this.sessions.get(id)===session){session.replace(result.draft);if(this.active===id)await this.activate(id);}notify(decision==='accept'?'Mapping accepted into the draft. Save mapping to checkpoint the revision.':'Mapping declined.');}
    });
    this.inspectorBody.append(proposals);
    this.inspectorBody.append(navigation.root, banks, field('Relationship', kind), field('Explanation', reason),tagField,link,relationships,save); renderGroups();
    this.inspectorBody.append(reviewPane(eid,id,state,async(proposalId,decision)=>{
      let session:DraftSession|undefined;
      if(decision==='accept'){
        session=await this.editableSession(id,eid);await session.flush();
        if(session.conflicted)throw new Error('Resolve the draft conflict before accepting a suggestion.');
        if(this.edition?.translation_edition_id!==eid||this.sessions.get(id)!==session)throw new Error('The edition changed. Reopen this suggestion in its original edition.');
      }
      const result=await api<{draft:Draft|null}>('/proposals/decide','POST',{operation_id:operation(),client_id:clientId,proposal_ids:[proposalId],decision});
      if(result.draft&&session&&this.edition?.translation_edition_id===eid&&this.sessions.get(id)===session){session.replace(result.draft);if(this.active===id)await this.activate(id);}
    }));
  }
  private async markReady(id: number) {
    const eid = this.edition?.translation_edition_id, key = `${eid}:${id}`;
    if (!eid || this.readyFlights.has(key)) return;
    this.readyFlights.add(key);
    const control = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .ready-action`);
    control?.setAttribute('aria-busy', 'true');
    try {await this.markReadyOnce(id);} finally {this.readyFlights.delete(key); control?.removeAttribute('aria-busy');}
  }
  private async markReadyOnce(id: number) {
    const eid = this.edition?.translation_edition_id; if (!eid) return;
    await this.flush(); if (this.edition?.translation_edition_id !== eid) return;
    await this.activate(id); if (this.edition?.translation_edition_id !== eid || this.active !== id) return;
    const state = this.activeState!; if (!state.head) throw new Error('Accept an aligned translation revision before marking Ready.');
    const mark = async (acknowledge: boolean) => { if (this.edition?.translation_edition_id !== eid || this.active !== id) throw new Error('Return to the captured edition and passage before acknowledging Ready.'); await api(`/editions/${eid}/segments/${id}/ready`, 'POST', {revision: state.head!.revision, acknowledge_findings: acknowledge, ready: !state.ready}); if (this.edition?.translation_edition_id !== eid) return; notify(state.ready ? 'Ready marking removed.' : 'Passage marked Ready.'); await this.activate(id); if (this.edition?.translation_edition_id !== eid) return; const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`); if (article) article.dataset.ready = String(!state.ready); const ready = article?.querySelector('.ready-action'); readyState(ready ?? null, !state.ready); this.sessions.get(id)?.status.set({stage: state.ready ? stageOf(false, !!state.draft, !!state.head) : 'ready'}); };
    try { await mark(false); } catch (error) { if ((error as {code?: string}).code !== 'REVIEW_ACKNOWLEDGEMENT_REQUIRED') throw error; const modal = dialog('Review remaining findings'); modal.append(el('p', '', 'Marking Ready records that you have reviewed this exact revision and acknowledge its remaining findings.'), ...(state.head?.translation_issues??[]).map(f=>el('p','finding',f.note)),...(state.validation_findings??[]).map(f=>el('p','finding',f.message)),...state.terminology_findings.map(f => el('p', 'finding', f.message)), ...state.reviews.flatMap(r => r.findings.map(f => el('p', 'finding', f.note))), button('Mark Ready with acknowledgement', async () => { await mark(true); modal.close(); }, 'primary')); }
  }
  private async editableSession(id: number, editionId: string) {
    if (this.edition?.translation_edition_id !== editionId) throw new Error('The translation edition changed. Reopen this action in its original edition.');
    if (this.view !== 'editor') await this.switchView('editor', {text_version_id: this.edition.text_version_id, segment_id: id, side: 'target', offset: 0, inset: 0, layout: 'target_source'});
    if (!this.sessions.has(id)) await this.viewport?.jump(id);
    const session = this.sessions.get(id); if (!session) throw new Error('This passage could not be opened for editing.'); return session;
  }
  private async toggleVersions(id:number,eid:string){
    if(this.edition?.translation_edition_id!==eid)return;
    if(this.versionWanted&&this.versionTarget?.id===id&&this.versionTarget.eid===eid){await this.closeVersions();return;}
    const ticket=++this.versionIntent;this.versionTarget={id,eid};this.versionWanted=true;this.syncPairControls();
    const trigger=this.scroll.querySelector<HTMLElement>(`.pair-row[data-segment="${id}"] .version-action`);
    const keyboard=document.activeElement===trigger;this.versionFocus=trigger;
    try{
      await this.sessions.get(id)?.flush();if(ticket!==this.versionIntent||this.edition?.translation_edition_id!==eid)return;
      await this.activate(id,false);if(ticket!==this.versionIntent||this.edition?.translation_edition_id!==eid)return;
      if(matchMedia(compact).matches)await this.closePanel(false);
      if(ticket!==this.versionIntent||this.edition?.translation_edition_id!==eid)return;
      this.versionsPane?.dispose();const pane=new TranslationVersionsPane(eid,id,()=>this.closeVersions());this.versionsPane=pane;this.versionsArea.replaceChildren(pane.root);
      if(this.versionsMotion.open)pane.root.animate({opacity:[.35,1]},motion('fast'));
      const moving=this.versionsMotion.set(true);this.syncPairControls();await pane.mount();await moving;
      if(keyboard&&ticket===this.versionIntent)pane.root.querySelector<HTMLElement>('[aria-label="Close versions"]')?.focus({preventScroll:true});
    }catch(error){if(ticket===this.versionIntent){const shown=this.versionsPane;this.versionWanted=!!shown&&this.versionsMotion.open;this.versionTarget=this.versionWanted&&shown?{id:shown.segmentId,eid:shown.editionId}:null;this.syncPairControls();}throw error;}
  }
  private async closeVersions(restore=true){
    if(!this.versionWanted&&!this.versionsMotion.open&&!this.versionsPane)return;
    const ticket=++this.versionIntent;this.versionWanted=false;this.syncPairControls();
    const moving=this.versionsMotion.set(false);
    if(restore&&this.versionsArea.contains(document.activeElement))this.versionFocus?.focus({preventScroll:true});
    await moving;if(ticket!==this.versionIntent||this.versionWanted)return;
    this.versionsPane?.dispose();this.versionsPane=null;this.versionsArea.replaceChildren();this.versionTarget=null;
  }

  private async historyPanel(container = this.inspectorBody) {
    if (!this.edition || !this.active) return;
    const eid = this.edition.translation_edition_id, id = this.active, root = el('section', 'translation-history'); container.append(root);
    let before = 0, loading = false;
    const more = button('Older translation revisions', () => load(), 'quiet');
    const load = async () => {
      if (loading) return; loading = true; more.disabled = true;
      try {
        const page = await api<{items: Pair[]; next_before: number | null}>(`/editions/${eid}/segments/${id}/history-page?before=${before}&limit=30`);
        if (!root.isConnected || this.edition?.translation_edition_id !== eid || this.active !== id) return;
        more.remove();
        for (const pair of page.items) {
          const item = el('article', 'history-entry');
          item.append(el('h3', '', `Revision ${pair.revision}`), stamped(el('small', 'muted', `${pair.origin} · `), pair.created_at), el('div', 'translation-preview', pair.target_text), button('Restore as a new draft', async () => {
            const session = await this.editableSession(id, eid); await session.flush();
            const draft = await api<Draft>(`/editions/${eid}/segments/${id}/restore/${pair.revision}`, 'POST', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: '', alignment: null, marks: [], origin: 'human', provenance_ref: null});
            session.replace(draft); notify('Historical text restored as a draft; accepted history is retained.');
          }, 'quiet')); root.append(item);
        }
        before = page.next_before ?? 0; if (page.next_before !== null) root.append(more);
      } finally {loading = false; more.disabled = false;}
    };
    await load();
  }
  private researchPanel(container = this.inspectorBody) {
    if (!this.project || !this.edition || !this.active) return;
    const projectId = this.project.project.project_id, edition = this.edition, segmentId = this.active;
    const selected = this.selected ? {...this.selected} : null, side = this.selectedSide, selectionBase = this.selectionBase;
    const bound = this.selectionSegment === segmentId && this.selectionEdition === edition.translation_edition_id;
    let session = this.sessions.get(segmentId);
    this.research.mount(container, {projectId, editionId: edition.translation_edition_id, segmentId, language: edition.target_language,
      selectedText: bound && selected ? selected.text : '', side,
      prepare: async action => {
        if (!bound || !selected) throw new Error('Select a passage to research.');
        await session?.flush(); if (session?.conflicted) throw new Error('Resolve the draft conflict before researching this passage.');
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${segmentId}`);
        const text = side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
        if (text !== selectionBase) throw new Error('The selected text changed. Select the passage again.');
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
      navigate: async entry => {
        await this.openProject(entry.project_id);
        const target = 'translation_edition_id' in entry ? this.project?.editions.find(e => e.translation_edition_id === entry.translation_edition_id)
          : this.project?.editions.find(e => e.source_edition_id === entry.source_edition_id && e.text_version_id === entry.text_version_id);
        if (!target) throw new Error('The source is retained in history but has no active editing edition.');
        this.edition = target; this.renderHeader(); await this.loadRows();
        if (entry.segment_id) { await this.viewport?.jump(entry.segment_id); await this.activate(entry.segment_id); }
      },
    });
  }
  private async refreshNoteCounts(force=false){
    const eid=this.edition?.translation_edition_id;if(!eid||this.noteCountBusy||!force&&this.noteCountEdition===eid&&Date.now()-this.noteCountAt<3500)return;
    this.noteCountBusy=true;
    try{const result=await api<{counts:{segment_id:number;total:number;open:number}[]}>(`/editions/${eid}/note-counts`);
      if(this.edition?.translation_edition_id!==eid)return;this.noteCountEdition=eid;this.noteCountAt=Date.now();this.noteCounts=new Map(result.counts.map(r=>[r.segment_id,r]));this.syncPairControls();
    }finally{this.noteCountBusy=false;}
  }
  private async toggleAnnotations(id:number,eid:string){
    if(this.edition?.translation_edition_id!==eid)return;
    if(this.annotationIntent?.id===id&&this.annotationIntent.eid===eid||this.panel==='annotations'&&this.inspectorMotion.open&&this.annotationTarget?.id===id&&this.annotationTarget.eid===eid){await this.closePanel();return;}
    const intent={id,eid};this.annotationIntent=intent;this.syncPairControls();
    try{await this.sessions.get(id)?.flush();if(this.annotationIntent!==intent)return;await this.activate(id,false);
      if(this.annotationIntent!==intent||this.edition?.translation_edition_id!==eid)return;this.annotationTarget=intent;await this.openPanel('annotations');
    }finally{if(this.annotationIntent===intent)this.annotationIntent=null;this.syncPairControls();}
  }
  private async notesPanel(container=this.inspectorBody){
    if(!this.project||!this.edition)return;const project=this.project.project.project_id,edition=this.edition;
    const id=this.panel==='annotations'&&this.annotationTarget?.eid===edition.translation_edition_id?this.annotationTarget.id:null;
    const root=el('section','notes-workbench');container.replaceChildren(root);
    const pane=new ThreadPane(root,{projectId:project,editionId:edition.translation_edition_id,libraryId:this.appearance.libraryId,segmentId:id,
      prepare:async()=>{await this.flush();if(this.project?.project.project_id!==project||this.edition?.translation_edition_id!==edition.translation_edition_id)throw new Error('Return to this project and edition before posting. Your note draft is kept.');},
      allNotes:()=>this.openPanel('notes'),navigate:async note=>{await this.navigateNote(note);if(note.segment_id&&this.edition?.text_version_id===note.text_version_id){this.annotationTarget={id:note.segment_id,eid:this.edition.translation_edition_id};await this.openPanel('annotations');}},advanced:area=>this.legacyNotesPanel(area)});
    this.threadPane=pane;await pane.mount();
  }

  private async legacyNotesPanel(container:HTMLElement = this.inspectorBody) {
    if (!this.project || !this.edition) return;
    const projectId = this.project.project.project_id, edition = this.edition;
    const ownedRoot = el('section', 'editorial-workbench'); container.replaceChildren(ownedRoot);
    const pane = new EditorialPane(ownedRoot, {projectId, sourceId: edition.source_edition_id, libraryId: this.appearance.libraryId,
      anchor: async () => {
        if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== edition.translation_edition_id) throw new Error('Return to the original project and edition before capturing an annotation.');
        await this.flush();
        const id = this.selectionSegment && this.selectionEdition === edition.translation_edition_id ? this.selectionSegment : this.active;
        if (!id) return {};
        const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${id}`);
        const selected = this.selected && this.selectionSegment === id && this.selectionEdition === edition.translation_edition_id ? this.selected : null;
        const side = selected ? this.selectedSide : 'source';
        if (selected && this.selectionBase !== (side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '')) throw new Error('The selection changed. Select the exact annotation range again.');
        return {anchor_side: side, text_version_id: edition.text_version_id, segment_id: id,
          translation_edition_id: edition.translation_edition_id, revision: state.head?.revision ?? null,
          draft_sequence: side === 'target' ? state.draft?.sequence ?? null : null,
          start: selected?.start ?? null, end: selected?.end ?? null, anchor_text: selected?.text ?? ''} as Partial<NoteInput>;
      },
      openDraft: (draft, passage) => this.startSourceDraft(draft, passage),
      navigate: note => this.navigateNote(note),
    });
    this.editorialPane = pane; await pane.mount();
  }
  private async navigateProjectMatch(match: ProjectMatch) {
    if (this.project?.project.project_id !== match.project_id) throw new Error('The project changed. Reopen its search results.');
    const project = this.project;
    await this.flush();
    if (match.kind === 'annotations') {
      await this.openPanel('notes');
      this.threadPane?.dispose();this.threadPane=null;await this.legacyNotesPanel();
      await this.editorialPane?.showNote(match.annotation_id!, {field: match.field!, start: match.start, end: match.end, text_sha256: match.text_sha256});
      return;
    }
    const edition = project.editions.find(e => match.translation_edition_id ? e.translation_edition_id === match.translation_edition_id : e.text_version_id === match.text_version_id);
    if (!edition || !match.segment_id) {
      const retainedText = match.segment_id
        ? (await api<{source_text: string}>(`/sources/${match.text_version_id}/segments/${match.segment_id}`)).source_text
        : (await api<{version: {source_text: string}}>(`/sources/${match.text_version_id}`)).version.source_text;
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(retainedText));
      const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
      if (hash !== match.text_sha256) throw new Error('The retained source differs from the search snapshot. Refresh its results.');
      const modal = dialog('Retained source search match', true); const node = el('div', 'tibetan completion-prose');
      const chars = Array.from(retainedText); node.append(document.createTextNode(chars.slice(Math.max(0, match.start-100), match.start).join('')), el('mark', '', chars.slice(match.start, match.end).join('')), document.createTextNode(chars.slice(match.end, match.end+100).join('')));
      modal.append(el('p', 'muted', 'This exact retained source version has no editable translation passage.'), node); return;
    }
    const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${match.segment_id}`);
    const text = match.kind === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
    if (hash !== match.text_sha256 || (match.kind === 'target' && ((state.head?.revision ?? 0) !== match.revision || (state.draft?.sequence ?? null) !== match.draft_sequence))) throw new Error('The exact search target changed. Refresh results before navigating.');
    if (this.project?.project.project_id !== match.project_id) return;
    this.edition = edition; this.active = null; this.activeState = null; this.searchQuery = ''; this.searchScope = 'all'; this.passageFilter = 'all'; this.view = 'editor';
    await this.appearance.setContext(match.project_id, 'editor'); this.renderHeader(); await this.loadRows();
    if (this.project?.project.project_id !== match.project_id || this.edition?.translation_edition_id !== edition.translation_edition_id) return;
    await this.viewport?.jump(match.segment_id); await this.activate(match.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${match.segment_id}"] [data-side="${match.kind}"]`);
    if (!node || readText(node) !== text) throw new Error('The displayed passage changed. Refresh its search results.');
    restoreSelection(node, {start: match.start, end: match.end, text: match.matched_text}); this.rememberView();
  }
  private async navigateNote(note: Note) {
    if (!this.project || !note.segment_id || !note.text_version_id) return;
    const projectId = this.project.project.project_id;
    const edition = this.project.editions.find(e => note.translation_edition_id ? e.translation_edition_id === note.translation_edition_id : e.text_version_id === note.text_version_id);
    if (!edition) throw new Error('This historical source has no translation edition. Its retained anchor remains visible in the note history.');
    await this.flush();
    const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${note.segment_id}`);
    const content = note.anchor_side === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? '';
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content));
    const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2,'0')).join('');
    if (hash !== note.anchor_text_sha256) throw new Error('The note belongs to an earlier text. Its retained anchor remains in note history; reattachment requires a new explicit selection.');
    if (this.project?.project.project_id !== projectId) return;
    this.edition = edition; this.searchQuery = ''; this.passageFilter = 'all'; this.searchScope = 'all';
    this.active = null; this.activeState = null; this.view = 'editor';
    await this.appearance.setContext(projectId, 'editor'); this.renderHeader(); await this.loadRows();
    if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== edition.translation_edition_id) return;
    await this.viewport?.jump(note.segment_id); await this.activate(note.segment_id);
    const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${note.segment_id}"] [data-side="${note.anchor_side}"]`);
    if (!node || readText(node) !== content) throw new Error('The displayed note target changed during navigation. Reopen its retained anchor.');
    if (note.start !== null && note.end !== null) {
      const text = Array.from(content).slice(note.start, note.end).join('');
      if (text !== note.anchor_text) throw new Error('The exact annotation range is not valid for this text.');
      restoreSelection(node, {start: note.start, end: note.end, text});
    }
    this.rememberView();
  }
  private async pollProcessing() {
    if (this.polling || !this.project || !this.edition) return;
    this.polling = true; const projectId = this.project.project.project_id, eid = this.edition.translation_edition_id, textVersionId = this.edition.text_version_id;
    try {
      const [recent, pipelines] = await Promise.all([
        api<{items: Job[]}>(`/projects/${projectId}/jobs-page?limit=30`),
        api<{items: Job[]}>(`/projects/${projectId}/jobs-page?kind=pipeline&limit=1`)]);
      const jobs = [...recent.items, ...pipelines.items.filter(p => !recent.items.some(j => j.id === p.id))];
      if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== eid) return;
      void this.refreshNoteCounts().catch(()=>{});
      const changed = jobs.some(job => this.jobs.find(old => old.id === job.id)?.updated_at !== job.updated_at);
      this.jobs = jobs;
      const processingJob = jobs.find(job => job.kind === 'pipeline');
      if (processingJob) {
        const detail = await api<RunDetail>(`/jobs/${processingJob.id}/summary`); if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== eid) return; this.runDetails.set(processingJob.id, detail);
        const run = detail.run; this.processingLabel.textContent = run ? `${run.current_stage.replaceAll('_', ' ')} · ${run.completed_segments}/${run.total_segments || '…'}` : `Processing · ${processingJob.state}`;
        if (detail.job.state === 'blocked' || detail.job.state === 'failed') this.processingLabel.textContent = `Processing needs attention · ${run?.error?.code.toLowerCase().replaceAll('_', ' ') ?? detail.job.state}`;
        const control=this.appbar.querySelector<HTMLElement>('[data-panel=processing]');if(control){control.title=this.processingLabel.textContent??'Processing';control.dataset.attention=String(jobs.some(job=>['blocked','failed'].includes(job.state)));}
        if (this.panel === 'processing' && this.inspectorMotion.open && changed) this.inspectorBody.querySelector('.processing-workbench')?.dispatchEvent(new CustomEvent('kanava:processing-updated',{detail:jobs}));
      }
      if (this.viewport) {
        const reader = this.viewport;
        if (!reader.total && changed && jobs.some(j => ['running', 'completed'].includes(j.state))) {
          const source = await api<SourceVersion>(`/sources/${textVersionId}`);
          if (source.segment_count && this.edition?.translation_edition_id === eid && this.viewport === reader) await this.loadRows();
        }
        if (this.view === 'editor' && (changed || jobs.some(j => j.state === 'running'))) await reader.refreshMounted();
        return;
      }
    } finally { this.polling = false; }
  }
  private async processingPanel(container = this.inspectorBody) {
    if (!this.project || !this.edition) {container.append(el('p', 'muted', 'Open a project to view its processing runs.')); return;}
    const project = this.project, edition = this.edition, root = el('section', 'processing-workbench'); container.append(root);
    await processingHistory(root, project.project.project_id, edition.source_edition_id,
      project.editions.filter(e => e.source_edition_id === edition.source_edition_id).map(e => e.translation_edition_id), () => this.renderPanel());
  }
  private async phoneticsPanel() {
    if (!this.edition || !this.active) return;
    const edition = this.edition, segment = this.active, root = el('section', 'phonetic-workbench');
    this.inspectorBody.replaceChildren(root);
    await phoneticEditor(root, this.appearance.libraryId, edition.source_edition_id, edition.text_version_id, segment, async () => {
      if (this.edition?.translation_edition_id !== edition.translation_edition_id || this.active !== segment) return;
      await this.viewport?.refresh();
    });
  }

  private glossaryTableKey(){return `kanava-glossary-table:${this.appearance.libraryId}:${clientId}:${this.project?.project.project_id}`;}
  private async openGlossaryTable(policyId:string,entryId?:string) {
    await this.closeVersions(false);
    if(!this.edition||this.tableOpening)return;this.tableOpening=true;
    try {
    if(this.glossaryTable){await this.closeGlossaryTable(false);}
    await this.flush();this.tableFocus=document.activeElement as HTMLElement;this.tableInspector=this.inspectorMotion.open;
    const table=new GlossaryTable(policyId,this.appearance.libraryId,this.edition.target_language,()=>this.closeGlossaryTable());
    this.glossaryTable=table;localStorage.setItem(this.glossaryTableKey(),policyId);this.top.inert=true;this.scroll.inert=true;this.top.setAttribute('aria-hidden','true');this.scroll.setAttribute('aria-hidden','true');
    this.main.append(table.root);void this.inspectorMotion.set(false);this.syncToolbar();
    table.root.animate({opacity:[0,1],transform:['translateY(4px)','translateY(0)']},motion());
    try{await table.mount();if(entryId)table.focusEntry(entryId);}catch(error){await this.closeGlossaryTable(false);throw error;}
    }finally{this.tableOpening=false;}
  }
  private async closeGlossaryTable(restore=true) {
    const table=this.glossaryTable;if(!table)return;
    await table.flush();if(this.glossaryTable!==table)return;
    localStorage.removeItem(this.glossaryTableKey());table.root.inert=true;
    await table.root.animate({opacity:[1,0],transform:['translateY(0)','translateY(3px)']},motion('fast')).finished;
    table.dispose();localStorage.removeItem(this.glossaryTableKey());this.glossaryTable=null;this.top.inert=false;this.scroll.inert=false;this.top.removeAttribute('aria-hidden');this.scroll.removeAttribute('aria-hidden');
    if(restore&&this.tableInspector){await this.inspectorMotion.set(true);await this.renderPanel();}
    if(restore)(this.tableFocus?.isConnected?this.tableFocus:this.inspector.querySelector<HTMLElement>('.glossary-edit-collection'))?.focus({preventScroll:true});this.syncToolbar();
  }

  private async policyPanel(container = this.inspectorBody) {
    if (!this.project || !this.edition) return;
    const root = el('div', 'policy-pane'); container.replaceChildren(root);
    if(this.panel==='glossary') {
      this.glossaryPane=new GlossaryPane(root,this.project.project.project_id,this.edition,this.appearance.libraryId,{
        table:(id,entry)=>this.openGlossaryTable(id,entry),
        legacy:node=>this.mountPolicy(node,'glossary'),
        dictionaries:()=>this.openPanel('dictionaries'),
      });
      await this.glossaryPane.mount();return;
    }
    await this.mountPolicy(root,this.panel);
  }
  private async mountPolicy(root:HTMLElement, mode:string) {
    const pane = new PolicyPane(root, mode, this.project!.project.project_id, this.edition!, this.appearance.libraryId, async mode => {await this.openPanel(mode);if(mode==='glossary')await this.glossaryPane?.showLegacy();}, async impact => {
      await this.flush(); if (this.project?.project.project_id !== impact.project_id) await this.openProject(impact.project_id);
      await this.navigateProjectMatch({project_id: impact.project_id, kind: 'source', side: 'source', doc_key: '', record_id: '', record_ref: '',
        text_sha256: impact.source_sha256, text_version_id: impact.text_version_id, source_edition_id: impact.source_edition_id,
        translation_edition_id: impact.translation_edition_id, segment_id: impact.segment_id, start: impact.occurrences[0]?.start ?? 0,
        end: impact.occurrences[0]?.end ?? Array.from(impact.source_text).length, matched_text: impact.occurrences[0]?.term ?? impact.source_text, preview: '', preview_start: 0});
      await this.openPanel('alignment');
    }, policy => this.openGlossaryTable(policy.policy_id));await pane.mount();return pane;
  }
}
void new Workbench().start().catch(report);
