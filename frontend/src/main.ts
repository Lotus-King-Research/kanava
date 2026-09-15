import {clearAlignmentHighlight, highlightAlignment} from './alignment_selection';
import {alignmentProposals} from './alignment_proposals';
import {reviewPane} from './reviews';
import {wordAdoption} from './word_adoption';
import {wordBoundaries} from './token_boundaries';
import './style.css';
import {Appearance} from './appearance';
import {ResearchPane} from './research';
import {DictionaryPane} from './dictionaries';
import {BackupPane} from './backups';
import {Publications} from './publications';
import {TextViewport, type ReadingPosition, type ViewUnit} from './viewport';
import {SourceEditor, type SourceDraftState} from './source_editor';
import {api, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {DraftSession, pendingDrafts, undoPassage} from './drafts';
import {capture, extractMarks, insertPlainText, readText, renderText, restoreSelection, type TextSelection} from './text';
import type {Alignment, Annotation, Draft, Edition, GlossaryEntry, Job, Pair, Phonetic, Policy, Project, ProjectDetail, Row, RunDetail, SegmentState, SourceVersion, Token} from './types';

const passageFilters=[['all','All passages'],['untranslated','Untranslated'],['draft','Drafts'],['alignment','Alignment needs attention'],['ai_findings','AI findings'],['policy_updates','Glossary / guideline updates'],['not_ready','Not Ready'],['ready','Ready']] as const;
const searchScopes=[['all','Text & annotations'],['source','Tibetan source'],['target','This translation'],['annotations','Annotations']] as const;

class Workbench {
  private searchQuery=''; private searchScope='all'; private passageFilter='all';
  private unresolvedFlight=false;
  private viewport: TextViewport | null = null;
  private sourceEditor: SourceEditor | null = null;
  private recoveries: Awaited<ReturnType<typeof pendingDrafts>> = [];
  private projects: Project[] = []; private project: ProjectDetail | null = null; private edition: Edition | null = null;
  private readonly root = document.querySelector('#app')!; private readonly sidebar = el('aside', 'library');
  private readonly main = el('main', 'workspace'); private readonly top = el('header', 'workspace-header');
  private readonly scroll = el('section', 'text-scroll'); private readonly inspector = el('aside', 'inspector');
  private inspectorBody = el('div', 'inspector-body'); private readonly inspectorTitle = el('h2');
  private readonly research = new ResearchPane();
  private readonly appearance = new Appearance(); private sessions = new Map<number, DraftSession>();
  private formattingMenu = select([], 'body');
  private active: number | null = null; private activeState: SegmentState | null = null; private selected: TextSelection | null = null;
  private selectedSide: 'source' | 'target' = 'source'; private selectionSegment: number | null = null; private selectionEdition: string | null = null; private selectionBase = ''; private view: 'editor' | 'reader' = 'editor'; private panel = 'alignment';
  private jobs: Job[] = []; private runDetails = new Map<string, RunDetail>(); private polling = false; private processingLabel = el('span', 'processing-label'); private phonetics = new Map<number, Phonetic>();
  private loadSequence = 0; private returnFocus: HTMLElement | null = null;

  async start() {
    this.root.append(this.sidebar, this.main, this.inspector); this.main.append(this.top, this.scroll); this.inspector.hidden = true;
    const heading = el('header', 'inspector-header'); heading.append(this.inspectorTitle, button('Close', () => this.closePanel(), 'quiet')); this.inspector.append(heading, this.inspectorBody);
    document.addEventListener('keydown', event => {
      if (event.isComposing || event.keyCode === 229 || [...this.sessions.values()].some(s => s.composing)) return;
      if((event.metaKey||event.ctrlKey)&&event.altKey&&['ArrowDown','ArrowUp'].includes(event.key)&&!this.sourceEditor){event.preventDefault();void this.moveUnresolved(event.key==='ArrowDown'?1:-1).catch(report);return;}
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) this.closePanel();
      if ((event.metaKey || event.ctrlKey) && event.key === 's') { event.preventDefault(); void this.flush(true).then(() => notify('Drafts and appearance saved.')).catch(report); }
    });
    window.addEventListener('beforeunload', event => { if ([...this.sessions.values()].some(s => s.dirty) || this.appearance.pending || this.sourceEditor?.pending) { event.preventDefault(); void this.flush().catch(report); } });
    document.addEventListener('paste', event => { const target = event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[contenteditable]') : null; if (target && !event.defaultPrevented) { event.preventDefault(); insertPlainText(target, event.clipboardData?.getData('text/plain') ?? ''); } });
    document.addEventListener('selectionchange', () => {
      this.showAlignedSelection();
      const selection = window.getSelection(); const parent = selection?.anchorNode instanceof HTMLElement ? selection.anchorNode : selection?.anchorNode?.parentElement;
      const node = parent?.closest<HTMLElement>('[data-side]'); if (!node || selection?.isCollapsed) return;
      const captured = capture(node); if (captured && captured.text) { this.selected = captured; this.selectedSide = node.dataset.side as 'source' | 'target'; this.selectionSegment = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment); this.selectionEdition = this.edition?.translation_edition_id ?? null; this.selectionBase = readText(node); }
    });
    await this.appearance.load(); await this.reloadLibrary();
    void Promise.all([document.fonts.load('24px \"Noto Serif Tibetan\"', 'བོད་'), document.fonts.load('19px Lora', 'Translation')]).then(fonts => { if (fonts.some(f => f.length === 0)) notify('A bundled font could not load. The current display is using a fallback.', true); }).catch(report);
    const previous = localStorage.getItem('kanava-project'); if (previous && this.projects.some(p => p.project_id === previous)) await this.openProject(previous); else this.empty();
    window.setInterval(() => void this.pollProcessing().catch(() => {}), 1500);
    const pending = await pendingDrafts(); if (pending.length) notify(`${pending.length} local draft${pending.length === 1 ? '' : 's'} available for recovery. Open the corresponding passage to review.`);
  }
  private async flush(includeAppearance = false) { await this.sourceEditor?.flush(); await this.viewport?.flush(); await Promise.all([...this.sessions.values()].map(s => s.flush()).concat(includeAppearance ? [this.appearance.save()] : [])); if ([...this.sessions.values()].some(s => s.conflicted)) throw new Error('A draft has a save conflict. Its local recovery copy is retained.'); }
  private async reloadLibrary() { this.projects = await api<Project[]>('/projects'); this.renderLibrary(); }
  private renderLibrary() {
    this.sidebar.replaceChildren(); const masthead = el('div', 'masthead'); masthead.append(el('span', 'wordmark', 'kanava'), el('span', 'caption', 'A place for translation'));
    const search = input('', 'Find a text…'); search.setAttribute('aria-label', 'Search projects'); const list = el('nav', 'project-list'); list.setAttribute('aria-label', 'Projects');
    const render = () => { list.replaceChildren(); for (const project of this.projects.filter(p => !p.archived && `${p.title} ${p.author}`.toLowerCase().includes(search.value.toLowerCase()))) {
      const item = button('', () => this.openProject(project.project_id), 'project-link' + (this.project?.project.project_id === project.project_id ? ' selected' : ''));
      item.append(el('span', 'project-title', project.title), el('small', 'muted', project.author || 'Translation project')); list.append(item);
    } }; search.oninput = render; render();
    const row = el('div', 'section-label'); row.append(el('span', '', 'LIBRARY'), el('span', 'muted', String(this.projects.filter(p => !p.archived).length)));
    const bottom = el('footer', 'library-footer'); bottom.append(button('Backups', () => this.openPanel('backups'), 'quiet'), button('Dictionaries', () => this.openPanel('dictionaries'), 'quiet'), button('Appearance', () => this.openPanel('appearance'), 'quiet'), el('small', 'muted', 'Local library · single user'));
    this.sidebar.append(masthead, button('+  New translation', () => this.importDialog(), 'primary new-project'), search, row, list, bottom);
  }
  private empty() { this.top.replaceChildren(); this.scroll.replaceChildren(); const section = el('div', 'empty-state'); section.append(el('p', 'eyebrow', 'KANAVA'), el('h1', '', 'Begin with the source.'), el('p', 'muted', 'Bring a Tibetan text into your library. Its source, translations, research and editions stay together.'), button('Create a translation project', () => this.importDialog(), 'primary')); this.scroll.append(section); }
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
    clearAlignmentHighlight();
    await this.flush(); this.sourceEditor?.dispose(); this.sourceEditor = null; const sequence = ++this.loadSequence; const project = await api<ProjectDetail>(`/projects/${id}`); if (sequence !== this.loadSequence) return;
    let saved: {view?: 'editor' | 'reader'; editionId?: string; projectSourceId?: string; projectSourceVersion?: string; sourceDraftId?: string | null; searchQuery?:string; searchScope?:string; passageFilter?:string} = {};
    try { const parsed = JSON.parse(localStorage.getItem(`kanava-workspace:${this.appearance.libraryId}:${id}`) ?? '{}'); if (parsed && typeof parsed === 'object') saved = parsed; } catch { /* Invalid navigation preferences do not block a project. */ }
    this.searchQuery=typeof saved.searchQuery==='string'?saved.searchQuery:'';this.searchScope=searchScopes.some(([value])=>value===saved.searchScope)?saved.searchScope!:'all';this.passageFilter=passageFilters.some(([value])=>value===saved.passageFilter)?saved.passageFilter!:'all';
    this.view = saved.view === 'reader' ? 'reader' : 'editor';
    await this.appearance.setContext(id, this.view); if (sequence !== this.loadSequence) return;
    this.project = project; this.edition = (saved.projectSourceId === project.project.selected_source_edition_id && saved.projectSourceVersion === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id ? project.editions.find(e => e.translation_edition_id === saved.editionId) : null) ?? project.editions.find(e => e.source_edition_id === project.project.selected_source_edition_id && e.text_version_id === project.source_editions.find(s => s.source_edition_id === project.project.selected_source_edition_id)?.active_text_version_id && e.purpose === 'readable') ?? project.editions[0];
    this.active = null; this.activeState = null; this.selected = null; this.jobs = []; this.runDetails.clear(); localStorage.setItem('kanava-project', id); this.renderLibrary(); this.renderHeader();
    if (saved.sourceDraftId) { const draft = await api<SourceDraftState>(`/source-drafts/${saved.sourceDraftId}`); if (draft.project_id === id && draft.state === 'editing') { await this.startSourceDraft(draft); return; } }
    await this.loadRows();
  }
  private renderHeader() {
    if (!this.project || !this.edition) return; const project = this.project; const edition = this.edition; this.top.replaceChildren();
    const title = el('div', 'project-heading'); title.append(el('p', 'eyebrow', project.project.author || 'TRANSLATION PROJECT'), el('h1', '', project.project.title));
    if (this.sourceEditor) { const actions = el('div', 'header-actions'); actions.append(button('Appearance', () => this.openPanel('appearance'), 'quiet'), button('Return to translations', () => this.endSourceEdit(), 'quiet')); const line = el('div','title-line'); line.append(title,actions); this.top.append(line); return; }
    const actions = el('div', 'header-actions'); actions.append(button('Glossary', () => this.openPanel('glossary'), 'quiet'), button('Guidelines', () => this.openPanel('guidelines'), 'quiet'), button('Appearance', () => this.openPanel('appearance'), 'quiet'), button('Processing', () => this.openPanel('processing'), 'quiet'), button('Publish', () => new Publications(project, edition, () => this.flush(true), this.appearance).open(), 'primary'));
    const line = el('div', 'title-line'); line.append(title, actions);
    const tools = el('div', 'document-toolbar'); const editionMenu = select(project.editions.map(e => ({label: `${e.name} · ${e.target_language}`, value: e.translation_edition_id})), edition.translation_edition_id);
    editionMenu.setAttribute('aria-label', 'Translation edition'); editionMenu.onchange = () => {
      const selected = editionMenu.value;
      const outgoing = [...this.scroll.querySelectorAll<HTMLElement>('[contenteditable="true"]')];
      editionMenu.disabled = true; this.scroll.inert = true; outgoing.forEach(node => node.contentEditable = 'false');
      void (async () => {
        try { await this.flush(); this.edition = project.editions.find(e => e.translation_edition_id === selected)!; this.active = null; this.activeState = null; this.rememberView(); this.renderHeader(); if(!this.inspector.hidden)await this.renderPanel(); await this.loadRows(); }
        finally { this.scroll.inert = false; editionMenu.disabled = false; outgoing.filter(node => node.isConnected).forEach(node => node.contentEditable = 'true'); }
      })().catch(report);
    };
    const source = project.source_editions.find(s => s.source_edition_id === edition.source_edition_id)!;
    tools.append(editionMenu, button('+ Edition', () => this.editionDialog(), 'quiet'), el('span', 'toolbar-separator'), button(source.name, () => this.sourceDialog(), 'quiet source-switch'), el('span', 'spacer'), button(this.view === 'editor' ? 'Reader' : 'Editor', () => this.switchView(this.view === 'editor' ? 'reader' : 'editor'), 'quiet'), button('Research', async () => { if (this.selectionSegment && this.selectionEdition === this.edition?.translation_edition_id) await this.activate(this.selectionSegment); await this.openPanel('research'); }, 'quiet'), button('Notes', () => this.openPanel('notes'), 'quiet'));
    this.formattingMenu = select([{value:'body',label:'Paragraph'}, ...[1,2,3,4,5].map(rank => ({value:'h'+rank,label:'Heading '+rank})), {value:'citation',label:'Citation'},{value:'colophon',label:'Colophon'}], this.activeState?.formatting ?? 'body'); this.formattingMenu.disabled = !this.activeState; this.formattingMenu.setAttribute('aria-label', 'Passage style'); this.formattingMenu.onchange = () => void this.changeFormatting(this.formattingMenu.value).catch(report); tools.append(this.formattingMenu);
    const searchbar=el('div','passage-search');
    const search=input(this.searchQuery,'Search passages…');search.setAttribute('aria-label','Search text');search.className='text-search';
    const scope=select(searchScopes.map(([value,label])=>({value,label})),this.searchScope);scope.setAttribute('aria-label','Search scope');
    const status=select(passageFilters.map(([value,label])=>({value,label})),this.passageFilter);status.setAttribute('aria-label','Passage filter');
    const applySearch=async()=>{this.searchQuery=search.value;this.searchScope=scope.value;this.passageFilter=status.value;this.rememberView();this.active=null;this.activeState=null;if(!this.inspector.hidden)await this.renderPanel();await this.loadRows();};
    search.onchange=()=>void applySearch().catch(report);scope.onchange=()=>void applySearch().catch(report);status.onchange=()=>void applySearch().catch(report);
    const previous=button('Previous unresolved',()=>this.moveUnresolved(-1),'quiet'),next=button('Next unresolved',()=>this.moveUnresolved(1),'quiet');
    previous.title='Previous passage that is not Ready · Ctrl/⌘ + Alt + ↑';next.title='Next passage that is not Ready · Ctrl/⌘ + Alt + ↓';
    searchbar.append(search,scope,status,previous,next);
    for (const [label, action] of [['Undo', () => this.undoEdition()], ['Redo', () => this.undoEdition(true)], ['Bold', () => this.active && this.sessions.get(this.active)?.format('bold')], ['Italic', () => this.active && this.sessions.get(this.active)?.format('italic')], ['Link', () => this.linkDialog()]] as const) {
      if (this.view !== 'editor') break; const control = button(label, async () => { await action(); }, 'quiet'); control.onmousedown = event => event.preventDefault(); tools.append(control);
    }
    this.processingLabel = el('span', 'processing-label'); const processing = button('', () => this.openPanel('processing'), 'quiet run-status'); processing.append(this.processingLabel); tools.append(processing); this.top.append(line, tools, searchbar);
  }
  private rememberView(view = this.view) { if (this.project && this.edition) try { localStorage.setItem(`kanava-workspace:${this.appearance.libraryId}:${this.project.project.project_id}`, JSON.stringify({view,searchQuery:this.searchQuery,searchScope:this.searchScope,passageFilter:this.passageFilter,editionId: this.edition.translation_edition_id, projectSourceId: this.project.project.selected_source_edition_id, projectSourceVersion: this.project.source_editions.find(s => s.source_edition_id === this.project!.project.selected_source_edition_id)?.active_text_version_id, sourceDraftId: this.sourceEditor?.id ?? null})); } catch { notify('The view choice could not be saved in this browser.'); } }
  private async switchView(view: 'editor' | 'reader', position?: ReadingPosition) {
    if (!this.project || !this.edition) return; this.rememberView(view);
    const anchor = position ?? (this.view === 'reader' ? this.viewport?.location() : null); const selected = this.selected && this.selectionSegment === anchor?.segment_id && this.selectedSide === 'target' ? this.selected : null;
    const first = [...this.scroll.querySelectorAll<HTMLElement>('.segment-row')].find(node => node.getBoundingClientRect().bottom > this.scroll.getBoundingClientRect().top);
    const activeRow = this.active ? this.scroll.querySelector<HTMLElement>(`[data-segment="${this.active}"]`) : null;
    const bounds = this.scroll.getBoundingClientRect(); const activeVisible = activeRow && activeRow.getBoundingClientRect().bottom > bounds.top && activeRow.getBoundingClientRect().top < bounds.bottom;
    const id = anchor?.segment_id ?? (activeVisible ? this.active! : Number(first?.dataset.segment ?? 1));
    const controls = this.scroll.querySelector<HTMLElement>('.reading-toolbar'); if (controls) controls.hidden = true;
    try {
    await this.flush(); this.view = view;
    await this.appearance.setContext(this.project.project.project_id, view); this.rememberView(); this.renderHeader(); await this.loadRows();
    if (view === 'reader') { if (!this.viewport?.location() || id > 1) await this.viewport?.jump(id); }
    else { await this.viewport?.jump(id, anchor ?? undefined); await this.activate(id); const node = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"] .target-text`); node?.scrollIntoView({block: 'center'}); if (position && node) { node.focus({preventScroll: true}); if (selected) restoreSelection(node, selected); } }
    } finally { if (controls) controls.hidden = false; }
  }
  private async editionDialog() {
    if (!this.project || !this.edition) return; const project = this.project, parent = this.edition; const modal = dialog('Add translation edition'); const name = input('', 'Edition name'); const lang = input(parent.target_language); const purpose = select(['close', 'readable', 'custom'].map(x => ({label: x, value: x})), 'custom');
    modal.append(field('Name', name), field('Language tag', lang, 'For example en, fr, de or zh.'), field('Editorial purpose', purpose), button('Create edition', async () => { await api(`/projects/${project.project.project_id}/editions`, 'POST', {name: name.value, language: lang.value, purpose: purpose.value, source_edition_id: parent.source_edition_id, text_version_id: parent.text_version_id, parent_edition_id: null}); modal.close(); await this.openProject(project.project.project_id); }, 'primary'));
  }
  private async sourceDialog() {
    if (!this.edition || !this.project) return; await this.flush(); const project = await api<ProjectDetail>(`/projects/${this.project.project.project_id}`); this.project=project;
    const drafts=await api<SourceDraftState[]>(`/projects/${project.project.project_id}/source-drafts`); const modal=dialog('Source editions',true);
    modal.append(el('p','muted','The original source is retained. Edits are saved as a source-edition draft before a new immutable version is checkpointed.'));
    for (const source of project.source_editions.filter(s=>!s.archived)) {
      const section=el('section','source-edition-entry');const name=input(source.name);const commands=el('div','panel-actions');section.append(field(source.is_original?'Original source':'Source edition',name));
      const pending=drafts.find(d=>d.state==='editing'&&[d.parent_source_edition_id,d.working_source_edition_id].includes(source.source_edition_id));
      commands.append(button(pending?'Resume source draft':'Edit source',async()=>{const draft=pending??await api<SourceDraftState>(`/source-editions/${source.source_edition_id}/drafts/open`,'POST',{operation_id:operation(),base_text_version_id:source.active_text_version_id});const passage=!pending&&draft.base_text_version_id===this.edition?.text_version_id?this.active??this.viewport?.segmentId:undefined;modal.close();await this.startSourceDraft(draft,passage);},'primary'),button('Rename source edition',async()=>{await api(`/source-editions/${source.source_edition_id}`,'PATCH',{expected_revision:source.entity_version,name:name.value});modal.close();await this.openProject(project.project.project_id);},'quiet'));
      const editions=project.editions.filter(e=>e.source_edition_id===source.source_edition_id);const versions=[...new Set(editions.map(e=>e.text_version_id))];
      for(const [index,version]of versions.entries())commands.append(button(version===source.active_text_version_id?'Use this source edition':`Open earlier source · ${index+1}`,async()=>{await api(`/projects/${project.project.project_id}`,'PATCH',{expected_version:project.project.entity_version,title:project.project.title,author:project.project.author,description:project.project.description,archived:project.project.archived,selected_source_edition_id:source.source_edition_id});modal.close();await this.openProject(project.project.project_id);const chosen=editions.find(e=>e.text_version_id===version&&e.purpose==='readable')??editions.find(e=>e.text_version_id===version);if(chosen&&this.edition?.translation_edition_id!==chosen.translation_edition_id){await this.flush();this.edition=chosen;this.rememberView();this.renderHeader();await this.loadRows();}},'quiet'));
      section.append(commands);modal.append(section);
    }
    if(this.edition){const path=`/sources/${this.edition.text_version_id}/lineage`;type LineagePage={entries:{parent_segment_ids:number[];child_segment_ids:number[];relation:string}[];total:number;next_after:number|null};const first=await api<LineagePage|null>(path+'?after=0');if(first){const details=el('details'),body=el('div'),nav=el('div','panel-actions');details.append(el('summary','','Source correspondence'),body,nav);const render=(page:LineagePage)=>{body.replaceChildren();for(const entry of page.entries)body.append(el('p','muted',`${entry.parent_segment_ids.join(', ')} → ${entry.child_segment_ids.join(', ')||'removed'} · ${entry.relation.replaceAll('_',' ')}`));nav.replaceChildren();nav.append(button('First correspondences',()=>{render(first);},'quiet'));if(page.next_after!==null)nav.append(button('More correspondences',async()=>{render((await api<LineagePage>(path+'?after='+page.next_after)));},'quiet'));};render(first);modal.append(details);}}
  }
  private async startSourceDraft(draft:SourceDraftState,passage?:number) {
    if(!this.project||!this.edition||draft.project_id!==this.project.project.project_id)return;
    await this.flush();this.viewport?.dispose();this.viewport=null;this.sessions.clear();this.sourceEditor?.dispose();this.inspector.hidden=true;
    this.edition=this.project.editions.find(e=>e.source_edition_id===draft.parent_source_edition_id&&e.text_version_id===draft.base_text_version_id&&e.purpose==='readable')??this.edition;
    this.sourceEditor=new SourceEditor(this.scroll,draft,this.edition,this.appearance.libraryId,()=>this.endSourceEdit(),()=>this.rememberView());this.view='editor';await this.appearance.setContext(this.project.project.project_id,'editor');this.renderHeader();this.rememberView();await this.sourceEditor.mount(passage);
  }
  private async endSourceEdit(){if(!this.project)return;const id=this.project.project.project_id;await this.sourceEditor?.flush();this.sourceEditor?.dispose();this.sourceEditor=null;this.rememberView();await this.openProject(id);}
  private async loadRows(query = this.searchQuery) {
    clearAlignmentHighlight();
    if (!this.edition) return; await this.flush(); const sequence = ++this.loadSequence;
    this.viewport?.dispose(); this.viewport = null; this.sessions.clear(); this.phonetics.clear();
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
            session.review(ready); article.dataset.ready = String(ready); const control = article.querySelector('.ready-action'); if (control) control.textContent = ready ? 'Reopen review' : 'Mark Ready';
            if ((row.formatting_revision ?? 0) >= (session.row.formatting_revision ?? 0) && row.formatting !== session.row.formatting) { session.row.formatting = row.formatting; session.row.formatting_revision = row.formatting_revision; this.formatRow(article,row.formatting ?? row.segment.initial_formatting); }
          }
          const phonetic = this.scroll.querySelector<HTMLElement>(`[data-phonetic-segment="${row.segment.segment_id}"]`);
          if (phonetic && !getSelection()?.containsNode(phonetic, true)) phonetic.textContent = unit.phonetic_text ?? ''; return session?.row ?? row; },
        retain: id => { const session = this.sessions.get(id); return !!session && (this.active === id || session.dirty || session.composing || session.conflicted); },
        release: id => { this.sessions.get(id)?.dispose(); this.sessions.delete(id); },
      } : undefined, async()=>{
        if(this.viewport!==viewport)return;const position=viewport.location();await this.flush();if(this.viewport!==viewport)return;
        await this.loadRows();if(position&&this.viewport?.contains(position.segment_id))await this.viewport.jump(position.segment_id,position);
      });
    this.viewport = viewport; await viewport.mount(query,this.searchScope,this.passageFilter); if (sequence !== this.loadSequence) viewport.dispose();
  }
  private renderRow(row: Row, unit: ViewUnit) {
    const eid = this.edition!.translation_edition_id;
      const article = el('article', 'segment-row'); article.dataset.segment = String(row.segment.segment_id); article.dataset.kind = row.segment.type; article.dataset.ready = String(unit.ready);
      const rail = el('div', 'segment-rail'); const number = button(String(row.segment.segment_id).padStart(2, '0'), () => this.activate(row.segment.segment_id), 'segment-number'); number.setAttribute('aria-label', `Inspect passage ${row.segment.segment_id}`); rail.append(number);
      const source = el('div', 'source-text tibetan'); source.lang = 'bo'; source.dataset.side = 'source'; source.textContent = row.segment.source_text; source.addEventListener('mouseup', () => void this.activate(row.segment.segment_id).catch(report));
      const targetWrap = el('div', 'target-wrap'); const target = el('div', 'target-text editable'); target.lang = this.edition!.target_language; target.dataset.side = 'target'; target.dataset.placeholder = 'Translation will appear here. You can also begin writing.'; target.setAttribute('aria-label', `Translation passage ${row.segment.segment_id}`);
      const status = el('span', 'save-status', unit.ready ? 'Ready' : row.draft ? row.draft.alignment_valid ? 'Draft · aligned' : 'Draft · alignment needs review' : row.head ? 'Translated · awaiting review' : 'Awaiting translation');
      {
        target.contentEditable = 'true'; target.role = 'textbox'; target.ariaMultiLine = 'true';
        const session = new DraftSession(eid, row, target, status, () => { if (this.active === row.segment.segment_id) this.activeState = null; article.dataset.ready = 'false'; const ready = article.querySelector('.ready-action'); if (ready) ready.textContent = 'Mark Ready'; }); this.sessions.set(row.segment.segment_id, session);
        target.addEventListener('input',()=>{clearAlignmentHighlight();if(this.active===row.segment.segment_id&&this.panel==='alignment'&&!this.inspector.hidden&&readText(target)!==(this.activeState?.draft?.text??this.activeState?.head?.target_text??'')){this.inspectorBody.replaceChildren(el('p','finding','Translation edited. The previous mapping is stale.'),button('Refresh mapping',async()=>{await session.flush();await this.activate(row.segment.segment_id);},'primary'));}});
        target.addEventListener('kanava:undo', event => void this.undoEdition((event as CustomEvent<boolean>).detail).catch(report));
        target.addEventListener('kanava:next-passage', () => void this.moveEditor(row.segment.segment_id, 1).catch(report));
        target.addEventListener('keydown', event => this.editorKey(event, row.segment.segment_id));
        target.addEventListener('focus', () => { if(this.active!==row.segment.segment_id||!this.activeState)void this.activate(row.segment.segment_id).catch(report); });
        const actions = el('div', 'row-actions'); const ready = button(unit.ready ? 'Reopen review' : 'Mark Ready', () => this.markReady(row.segment.segment_id), 'quiet ready-action'); const map = button('Alignment', async () => { await this.activate(row.segment.segment_id); await this.openPanel('alignment'); }, 'quiet'); actions.append(status, el('span', 'spacer'), button('Previous', () => this.moveEditor(row.segment.segment_id, -1), 'quiet'), button('Next', () => this.moveEditor(row.segment.segment_id, 1), 'quiet'), map, ready);
        const conflict = button('Resolve save conflict', async () => {
          if (session.failed) { await session.flush(); conflict.hidden = !session.failed && !session.conflicted; return; }
          const modal = dialog('Resolve saved and local text', true);
          const local = el('div', 'translation-preview editable'); local.contentEditable = 'true'; local.role = 'textbox'; local.ariaMultiLine = 'true'; local.setAttribute('aria-label', 'Text to keep'); renderText(local, readText(target), extractMarks(target));
          const state = await api<SegmentState>(`/editions/${eid}/segments/${row.segment.segment_id}`);
          modal.append(el('h3', '', 'Saved text'), el('div', 'translation-preview', state.draft?.text ?? state.head?.target_text ?? ''), el('h3', '', 'Your text · edit to merge'), local,
            button('Save this text as a new draft', async () => { session.rebase(state); renderText(target, readText(local), extractMarks(local)); session.changed(); await session.flush(); conflict.hidden = !session.conflicted; if (!session.conflicted) modal.close(); }, 'primary'));
        }, 'recovery'); conflict.hidden = true; target.addEventListener('kanava:save-conflict', () => { conflict.textContent = session.failed ? 'Retry save' : 'Resolve save conflict'; conflict.hidden = false; });
        targetWrap.append(target, actions, conflict);
        const pending = this.recoveries.find(p => p.editionId === eid && p.segmentId === row.segment.segment_id);
        if (pending && (pending.text !== (row.draft?.text ?? row.head?.target_text ?? '') || JSON.stringify(pending.marks ?? []) !== JSON.stringify(row.draft?.marks ?? row.marks ?? []))) targetWrap.append(button('Review recovered local draft', () => { const modal = dialog('Recover local draft', true); modal.append(el('h3', '', 'Current saved text'), el('div', 'translation-preview', readText(target)), el('h3', '', 'Local recovery copy'), el('div', 'translation-preview', pending.text), button('Restore as a new draft', async () => { session.conflicted = false; session.recover(pending); await session.flush(); modal.close(); }, 'primary')); }, 'recovery'));
      }
      const sourceWrap = el('div', 'source-wrap'); sourceWrap.append(source); const phoneticLine = el('div', 'phonetics'); phoneticLine.dataset.phoneticSegment = String(row.segment.segment_id); phoneticLine.textContent = unit.phonetic_text ?? ''; phoneticLine.dataset.readerPart = 'phonetic'; sourceWrap.append(phoneticLine,button('Word boundaries',()=>this.editWordBoundaries(row.segment.segment_id,eid),'quiet source-word-action')); article.append(rail, sourceWrap, targetWrap); if (row.segment.boundary_uncertain) article.title = row.segment.boundary_reason ?? 'Uncertain source boundary'; this.formatRow(article, row.formatting ?? row.segment.initial_formatting); return article;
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
    await this.sessions.get(id)?.flush(); this.sessions.get(id)?.node.blur(); await this.viewport?.jump(next);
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
  private async activate(id: number) {
    if (!this.edition) return; if (this.selectionSegment !== id || this.selectionEdition !== this.edition.translation_edition_id) this.selected = null; this.active = id; this.scroll.querySelectorAll('.segment-row').forEach(row => row.classList.toggle('active', (row as HTMLElement).dataset.segment === String(id)));
    const eid = this.edition.translation_edition_id; const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`); if (this.active !== id || this.edition?.translation_edition_id !== eid) return; this.activeState = state; this.formattingMenu.disabled = false; this.formattingMenu.value = state.formatting;
    this.showAlignedSelection();
    if (!this.inspector.hidden && ['alignment', 'history', 'research', 'notes'].includes(this.panel)) await this.renderPanel();
  }
  private formatRow(article: HTMLElement, format: string) {
    article.dataset.format = format;
    const rank = /^h([1-5])$/.exec(format)?.[1];
    for (const node of article.querySelectorAll<HTMLElement>('.source-text, .target-text')) {
      if (rank && node.contentEditable !== 'true') { node.setAttribute('role','heading'); node.setAttribute('aria-level',rank); }
      else { node.removeAttribute('aria-level'); if (node.getAttribute('role') === 'heading') node.removeAttribute('role'); }
    }
  }
  private async changeFormatting(value: string) {
    if (!this.activeState || !this.edition) return;
    const state = this.activeState; const edition = this.edition; if (state.formatting === value) return;
    await this.flush();
    const result = await api<{formatting: string; formatting_revision: number}>(`/sources/${edition.text_version_id}/segments/${state.segment.segment_id}/formatting`, 'PUT', {operation_id: operation(), expected_revision: state.formatting_revision, old_formatting: state.formatting, new_formatting: value, reason: `Changed passage style from ${state.formatting} to ${value} in the editor.`});
    if (this.edition?.text_version_id === edition.text_version_id) {
      const row = this.sessions.get(state.segment.segment_id)?.row; if (row) Object.assign(row,result);
      this.viewport?.formatting(state.segment.segment_id, result.formatting);
      const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${state.segment.segment_id}"]`); if (article && this.view === 'editor') this.formatRow(article,result.formatting);
      if (this.active === state.segment.segment_id && this.activeState) Object.assign(this.activeState,result);
    }
  }
  private async openPanel(name: string) { this.returnFocus = document.activeElement as HTMLElement; this.panel = name; if (name === 'appearance') this.appearance.retainCaret(); this.inspector.hidden = false; await this.renderPanel(); }
  private closePanel() { this.inspector.hidden = true; this.inspector.inert = true; if (this.panel !== 'appearance' || !this.appearance.restoreCaret()) this.returnFocus?.focus(); }
  private async renderPanel() {
    const replacement = el('div', 'inspector-body'); this.inspectorBody.replaceWith(replacement); this.inspectorBody = replacement;
    this.inspector.inert = false; this.inspector.dataset.panel = this.panel; this.inspectorTitle.textContent = ({backups: 'Library backups', dictionaries: 'Padma dictionaries', processing: 'Processing', phonetics: 'Transliteration · KVP', appearance: 'Appearance', alignment: 'Alignment', history: 'Revision history', research: 'Research', notes: 'Notes & apparatus', glossary: 'Terminology', guidelines: 'Translation guidelines'} as Record<string, string>)[this.panel]; this.inspectorBody.replaceChildren();
    if (this.panel === 'processing') { await this.processingPanel(); return; }
    if (this.panel === 'phonetics') { await this.phoneticsPanel(); return; }
    if (this.panel === 'backups') { await this.flush(); if (replacement.isConnected) await new BackupPane().mount(replacement, () => this.flush(true)); return; }
    if (this.panel === 'dictionaries') { await new DictionaryPane().mount(this.inspectorBody, this.selected?.text ?? ''); return; }
    if (this.panel === 'appearance') { this.appearance.panel(this.inspectorBody); return; }
    if (this.panel === 'glossary' || this.panel === 'guidelines') { await this.policyPanel(); return; }
    if (!this.active || !this.edition) { this.inspectorBody.append(el('p', 'muted', 'Select a passage to begin.')); return; }
    if (this.panel === 'notes') { await this.notesPanel(); return; }
    if (this.panel === 'history') { await this.historyPanel(); return; }
    if (this.panel === 'research') { this.researchPanel(); return; }
    this.alignmentPanel();
  }
  private async editWordBoundaries(id:number,eid:string){
    const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the translation draft before changing its word grouping.');await this.activate(id);const state=this.activeState;
    if(!state||this.edition?.translation_edition_id!==eid||this.active!==id||this.sourceEditor)return;
    const row=this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`),source=row?.querySelector<HTMLElement>('[data-side="source"]');if(!row||!source)return;
    row.querySelector('.word-boundary-editor')?.remove();const panel=wordBoundaries(source,state,`kanava-word-boundaries:${this.appearance.libraryId}:${eid}:${id}`,async(boundaries,reason)=>{
      await session.flush();if(session.conflicted)throw new Error('Resolve the translation draft before saving word boundaries.');
      const result=await api<{draft:Draft}>(`/editions/${eid}/segments/${id}/source-tokens`,'POST',{operation_id:operation(),client_id:clientId,expected_sequence:state.draft?.sequence??0,expected_parent_revision:state.head?.revision??0,expected_source_snapshot_id:state.source_tokens?.token_snapshot_id??null,expected_preference_version:state.source_token_preference_version,boundaries,reason});
      session.replace(result.draft);if(this.edition?.translation_edition_id===eid&&this.active===id){await this.activate(id);await this.openPanel('alignment');}notify('Word grouping saved. Review the translation mapping before accepting a revision.');
    },()=>{});row.querySelector('.source-wrap')!.append(panel);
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
    const renderGroups = () => { relationships.replaceChildren(); groups.forEach((group, index) => { const left = (state.source_tokens?.tokens ?? []).filter(t => group.source_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const right = state.target_tokens.filter(t => group.target_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const item = el('div', 'relationship'); item.append(el('span', 'tibetan', left || '∅'), el('span', 'mapping-arrow', '↔'), el('span', '', right || '∅'), button('Edit relationship',()=>selectGroup(group),'quiet'),button('Remove', async () => { groups.splice(index, 1);await saveDraft();renderGroups(); }, 'quiet')); if (group.reason) item.title = group.reason; relationships.append(item); }); };
    const link = button('Link selected tokens', async () => { if (!sourceIds.size && !targetIds.size) return; groups = groups.filter(g => !g.source_token_ids.some(t => sourceIds.has(t)) && !g.target_token_ids.some(t => targetIds.has(t))); groups.push({source_token_ids: [...sourceIds].sort((a,b) => a-b), target_token_ids: [...targetIds].sort((a,b) => a-b), kind: kind.value as Alignment['kind'], reason: reason.value || null, transliteration_tag:kind.value==='transliteration'?tag.value:null,transliteration_profile_ref:kind.value==='transliteration'?state.transliteration_profile_ref:null});await saveDraft();sourceIds.clear(); targetIds.clear(); banks.querySelectorAll('.selected').forEach(x => { x.classList.remove('selected'); x.setAttribute('aria-pressed', 'false'); }); renderGroups(); }, 'primary');
    const save = button('Save mapping', async () => { const session = await this.editableSession(id, eid); await session.flush(); if (session.conflicted) return; if (readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '')||session.sourceSnapshot!==(state.source_tokens?.token_snapshot_id??null)&&session.sourceSnapshot!==null) { await this.activate(id); throw new Error('The text changed. Review its refreshed token mapping before saving.'); } const draft = await api<Draft>(`/editions/${eid}/segments/${id}/draft`, 'PUT', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: readText(session.node), source_token_snapshot_id: state.source_tokens?.token_snapshot_id, alignment: groups, marks: session.draft?.marks ?? [], origin: 'human', provenance_ref: null}); session.replace(draft);
      if (draft.alignment_valid) { const result = await api<{revision: Pair; draft: Draft}>(`/editions/${eid}/segments/${id}/commit`, 'POST', {operation_id: operation(), expected_sequence: draft.sequence, expected_parent_revision: session.revision, reason: 'Manual alignment review'}); session.replace(result.draft, result.revision); notify('Revision accepted. Ready remains a separate review decision.'); } else notify(draft.diagnostics.map(d => d.message).join(' '), true); await this.activate(id); }, 'primary');
    const proposals=alignmentProposals(eid,id,{
      prepare:async()=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict before requesting a mapping.');const fresh=await api<SegmentState>(`/editions/${eid}/segments/${id}`);if(!fresh.source_tokens)throw new Error('Define the source word grouping first.');await api(`/editions/${eid}/segments/${id}/alignment-proposals`,'POST',{operation_id:operation(),expected_sequence:fresh.draft?.sequence??0,expected_parent_revision:fresh.head?.revision??0,expected_source_snapshot_id:fresh.source_tokens.token_snapshot_id});},
      decide:async(requestId,decision)=>{const session=await this.editableSession(id,eid);await session.flush();if(session.conflicted)throw new Error('Resolve the draft conflict first.');const result=await api<{draft:Draft|null}>(`/alignment-proposals/${requestId}/decide`,'POST',{operation_id:operation(),client_id:clientId,decision});if(result.draft&&this.edition?.translation_edition_id===eid&&this.sessions.get(id)===session){session.replace(result.draft);if(this.active===id)await this.activate(id);}notify(decision==='accept'?'Mapping accepted into the draft. Save mapping to checkpoint the revision.':'Mapping declined.');}
    });
    this.inspectorBody.append(proposals);
    this.inspectorBody.append(banks, field('Relationship', kind), field('Explanation', reason),tagField,link,relationships,save); renderGroups();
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
    if (!this.edition) return; await this.flush(); await this.activate(id); const state = this.activeState!, eid = this.edition.translation_edition_id; if (!state.head) throw new Error('Accept an aligned translation revision before marking Ready.');
    const mark = async (acknowledge: boolean) => { await api(`/editions/${eid}/segments/${id}/ready`, 'POST', {revision: state.head!.revision, acknowledge_findings: acknowledge, ready: !state.ready}); notify(state.ready ? 'Ready marking removed.' : 'Passage marked Ready.'); await this.activate(id); const article = this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`); if (article) article.dataset.ready = String(!state.ready); const ready = article?.querySelector('.ready-action'); if (ready) ready.textContent = state.ready ? 'Mark Ready' : 'Reopen review'; article?.querySelector('.save-status')?.replaceChildren(document.createTextNode(state.ready ? 'Review reopened' : 'Ready · reviewed by you')); };
    try { await mark(false); } catch (error) { if ((error as {code?: string}).code !== 'REVIEW_ACKNOWLEDGEMENT_REQUIRED') throw error; const modal = dialog('Review remaining findings'); modal.append(el('p', '', 'Marking Ready records that you have reviewed this exact revision and acknowledge its remaining findings.'), ...(state.head?.translation_issues??[]).map(f=>el('p','finding',f.note)),...(state.validation_findings??[]).map(f=>el('p','finding',f.message)),...state.terminology_findings.map(f => el('p', 'finding', f.message)), ...state.reviews.flatMap(r => r.findings.map(f => el('p', 'finding', f.note))), button('Mark Ready with acknowledgement', async () => { await mark(true); modal.close(); }, 'primary')); }
  }
  private async editableSession(id: number, editionId: string) {
    if (this.edition?.translation_edition_id !== editionId) throw new Error('The translation edition changed. Reopen this action in its original edition.');
    if (this.view !== 'editor') await this.switchView('editor', {text_version_id: this.edition.text_version_id, segment_id: id, side: 'target', offset: 0, inset: 0, layout: 'target_source'});
    if (!this.sessions.has(id)) await this.viewport?.jump(id);
    const session = this.sessions.get(id); if (!session) throw new Error('This passage could not be opened for editing.'); return session;
  }
  private async historyPanel(container = this.inspectorBody) {
    if (!this.edition || !this.active) return; const eid = this.edition.translation_edition_id, id = this.active; const values = await api<Pair[]>(`/editions/${eid}/segments/${id}/history`);
    for (const pair of values) { const item = el('article', 'history-entry'); item.append(el('h3', '', `Revision ${pair.revision}`), el('small', 'muted', `${pair.origin} · ${new Date(pair.created_at).toLocaleString()}`), el('div', 'translation-preview', pair.target_text), button('Restore as a new draft', async () => { const session = await this.editableSession(id, eid); await session.flush(); const draft = await api<Draft>(`/editions/${eid}/segments/${id}/restore/${pair.revision}`, 'POST', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: '', alignment: null, marks: [], origin: 'human', provenance_ref: null}); session.replace(draft); notify('Historical text restored as a draft; accepted history is retained.'); }, 'quiet')); container.append(item); }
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
        if (entry.segment_id) { await this.viewport?.jump(entry.segment_id); await this.activate(entry.segment_id); this.scroll.querySelector(`[data-segment="${entry.segment_id}"]`)?.scrollIntoView({block: 'center'}); }
      },
    });
  }
  private async notesPanel(container = this.inspectorBody) {
    if (!this.project || !this.edition || !this.active) return; const project = this.project.project.project_id, edition = this.edition, id = this.active;
    const annotations = await api<Annotation[]>(`/projects/${project}/annotations?edition_id=${edition.translation_edition_id}&segment_id=${id}`);
    const type = select([{label: 'Research reference / note', value: 'research'}, {label: 'Editorial comment', value: 'editorial'}, {label: 'Pedurma apparatus', value: 'pedurma'}], 'research'); const body = el('div', 'note-editor editable'); body.contentEditable = 'true'; body.role = 'textbox'; body.ariaMultiLine = 'true'; body.dataset.placeholder = 'Write a note…';
    const lemma = input('', 'Lemma'), witness = input('', 'Witness'), reading = input('', 'Variant reading'); const variants = el('div'); variants.append(field('Lemma', lemma), field('Witness', witness), field('Reading', reading)); variants.hidden = true; type.onchange = () => { variants.hidden = type.value !== 'pedurma'; };
    container.append(field('Note type', type), body, variants, button('Save note', async () => { await this.flush(); const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${id}`); const selected = this.selected; if (selected && (this.selectionSegment !== id || this.selectionEdition !== edition.translation_edition_id || this.selectionBase !== (this.selectedSide === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? ''))) throw new Error('The annotation selection changed. Select the passage again.'); await api(`/projects/${project}/annotations/${operation()}`, 'PUT', {operation_id: operation(), expected_revision: 0, annotation: {type: type.value, body: readText(body), anchor_side: selected ? this.selectedSide : 'source', draft_sequence: selected && this.selectedSide === 'target' ? state.draft?.sequence ?? null : null, text_version_id: edition.text_version_id, segment_id: id, translation_edition_id: edition.translation_edition_id, revision: state.head?.revision ?? null, start: selected?.start ?? null, end: selected?.end ?? null, anchor_text: selected?.text ?? '', lemma: type.value === 'pedurma' ? lemma.value : '', variants: type.value === 'pedurma' && witness.value ? [{witness: witness.value, reading: reading.value, locator: ''}] : []}}); this.selected = null; await this.renderPanel(); }, 'primary'));
    for (const annotation of annotations) { const card = el('article', 'annotation'); card.append(el('p', 'eyebrow', `${annotation.type} · ${annotation.anchor_status}`)); if (annotation.anchor_text) card.append(el('blockquote', '', annotation.anchor_text)); card.append(el('p', '', annotation.body)); for (const v of annotation.variants) card.append(el('p', 'tibetan', `${v.witness}: ${v.reading}`)); container.append(card); }
  }
  private async pollProcessing() {
    if (this.polling || !this.project || !this.edition) return;
    this.polling = true; const projectId = this.project.project.project_id, eid = this.edition.translation_edition_id, textVersionId = this.edition.text_version_id;
    try {
      const jobs = await api<Job[]>(`/projects/${projectId}/jobs`);
      if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== eid) return;
      const changed = jobs.some(job => this.jobs.find(old => old.id === job.id)?.updated_at !== job.updated_at);
      this.jobs = jobs;
      const processingJob = jobs.find(job => job.kind === 'pipeline');
      if (processingJob) {
        const detail = await api<RunDetail>(`/jobs/${processingJob.id}`); if (this.project?.project.project_id !== projectId || this.edition?.translation_edition_id !== eid) return; this.runDetails.set(processingJob.id, detail);
        const run = detail.run; this.processingLabel.textContent = run ? `${run.current_stage.replaceAll('_', ' ')} · ${run.completed_segments}/${run.total_segments || '…'}` : `Processing · ${processingJob.state}`;
        if (detail.job.state === 'blocked' || detail.job.state === 'failed') this.processingLabel.textContent = `Processing needs attention · ${run?.error?.code.toLowerCase().replaceAll('_', ' ') ?? detail.job.state}`;
        if (this.panel === 'processing' && !this.inspector.hidden && changed) await this.renderPanel();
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
    if (!this.project || !this.edition) { container.append(el('p', 'muted', 'Open a project to view its processing runs.')); return; }
    const projectId = this.project.project.project_id;
    const jobs = await api<Job[]>(`/projects/${projectId}/jobs`);
    container.append(el('p', 'muted', 'Machine stages run sequentially through Astra 6 with extra-high reasoning. Your editing and review remain available while processing runs.'));
    container.append(button('Check CLI connection', async () => { const result = await api<{cli_version: string; authentication: string}>('/execution/preflight'); notify(`${result.cli_version} · signed in through ${result.authentication}`); }, 'quiet'));
    for (const job of jobs) {
      const detail = await api<RunDetail>(`/jobs/${job.id}`); const card = el('article', 'run-card');
      card.append(el('p', 'eyebrow', `${job.kind} · ${job.state}`), el('h3', '', detail.run?.current_stage.replaceAll('_', ' ') ?? 'Queued for processing'));
      if (detail.run) { const progress = el('progress'); progress.max = Math.max(1, detail.run.total_segments); progress.value = detail.run.completed_segments; progress.setAttribute('aria-label', 'Completed passages'); card.append(progress, el('p', 'muted', `${detail.run.completed_segments} of ${detail.run.total_segments} passages · ${detail.run.failed_segments} with failed stages`)); }
      if (detail.run?.error) card.append(el('p', 'finding', detail.run.error.message));
      if (detail.worker_error) card.append(el('p', 'muted', detail.worker_error));
      const actions = el('div', 'panel-actions');
      for (const action of (['running', 'queued'].includes(job.state) ? ['pause', 'cancel'] : ['paused', 'cancelled', 'failed', 'blocked'].includes(job.state) ? ['resume', 'cancel'] : [])) actions.append(button(action[0].toUpperCase() + action.slice(1), async () => { await api(`/jobs/${job.id}/control`, 'POST', {action}); await this.renderPanel(); }, 'quiet'));
      card.append(actions); const steps = el('details'); steps.append(el('summary', '', 'Stage details'));
      for (const step of detail.steps) { const item = el('div', 'step-status'); item.append(el('span', '', step.key), el('span', 'muted', step.state)); if (step.error) item.append(el('small', 'finding', step.error.message)); steps.append(item); }
      card.append(steps); container.append(card);
    }
    const edition = this.edition;
    container.append(button('Process missing translations', async () => { await api(`/projects/${projectId}/process`, 'POST', {source_edition_id: edition.source_edition_id, edition_ids: this.project!.editions.filter(e => e.source_edition_id === edition.source_edition_id).map(e => e.translation_edition_id)}); await this.renderPanel(); }, 'primary'));
  }
  private async phoneticsPanel(container = this.inspectorBody) {
    if (!this.edition || !this.active) { container.append(el('p', 'muted', 'Select a passage to inspect its phonetics.')); return; }
    const sourceId = this.edition.source_edition_id, segmentId = this.active;
    const result = await api<{revision: Phonetic | null}>(`/source-editions/${sourceId}/phonetics/${segmentId}`);
    if (!result.revision) { container.append(el('p', 'muted', 'Phonetics are generated after source word boundaries are available.'), button('Generate KVP phonetics', async () => { await api(`/source-editions/${sourceId}/phonetics/${segmentId}/generate`, 'POST'); await this.renderPanel(); }, 'primary')); return; }
    const revision = result.revision; const text = el('div', 'phonetics editable phonetic-editor'); text.contentEditable = 'true'; text.role = 'textbox'; text.ariaMultiLine = 'true'; text.setAttribute('aria-label', 'KVP phonetics'); text.textContent = revision.output_text;
    container.append(el('p', 'muted', 'Shared by translations of this source version. Corrections create a retained phonetic revision.'), text);
    if (revision.unresolved_token_ids.length) container.append(el('p', 'finding', `${revision.unresolved_token_ids.length} source tokens need explicit phonetic correction before final publication.`));
    const reason = input('', 'Reason for the correction'); container.append(field('Editorial explanation', reason), button('Save phonetic revision', async () => { const saved = await api<Phonetic>(`/source-editions/${sourceId}/phonetics/${segmentId}`, 'PUT', {operation_id: operation(), expected_revision: revision.revision, text: readText(text), reason: reason.value}); this.phonetics.set(segmentId, saved); const line = this.scroll.querySelector(`[data-phonetic-segment="${segmentId}"]`); if (line) line.textContent = saved.output_text; await this.renderPanel(); }, 'primary'));
  }
  private async policyPanel(container = this.inspectorBody) {
    const policies = await api<Policy[]>('/policies'); const projectId = this.project?.project.project_id; const relevant = policies.filter(p => p.scope === 'global' || p.scope_id === projectId || p.scope_id === this.edition?.translation_edition_id);
    const menu = select([{label: 'New project collection', value: ''}, ...relevant.map(p => ({label: `${p.name} · ${p.scope}`, value: p.policy_id}))], relevant[0]?.policy_id ?? ''); const content = el('div'); container.append(field('Collection', menu), content);
    const render = () => {
      content.replaceChildren(); const old = relevant.find(p => p.policy_id === menu.value); const value: Policy = structuredClone(old ?? {policy_id: operation(), name: 'Translation policy', scope: projectId ? 'project' : 'global', scope_id: projectId ?? null, revision: 0, entries: [], guidelines: {translation: '', terminology: '', style: '', context: ''}, active: true});
      const name = input(value.name); content.append(field('Collection name', name));
      if (this.panel === 'guidelines') {
        for (const [key, label] of [['translation', 'Translation instructions'], ['terminology', 'Terminology conventions'], ['style', 'Style and voice'], ['context', 'Project context']] as const) { const editor = el('div', 'guideline-editor editable'); editor.contentEditable = 'true'; editor.role = 'textbox'; editor.ariaMultiLine = 'true'; editor.textContent = value.guidelines[key]; editor.dataset.placeholder = key === 'style' ? 'Define your English or target-language style…' : 'Add instructions…'; editor.setAttribute('aria-label', label); editor.oninput = () => { value.guidelines[key] = readText(editor); }; content.append(field(label, editor)); }
      } else {
        const search = input('', 'Filter glossary'); const entries = el('div', 'glossary-entries'); content.append(search, entries); const renderEntries = () => { entries.replaceChildren(); for (const entry of value.entries.filter(e => `${e.headword} ${e.preferred} ${e.definition}`.toLowerCase().includes(search.value.toLowerCase()))) {
          const details = el('details', 'glossary-entry'); details.open = !entry.headword; const summary = el('summary'); summary.append(el('span', 'tibetan', entry.headword || 'New term'), el('span', '', entry.preferred)); details.append(summary);
          const headword = input(entry.headword); headword.classList.add('tibetan'); headword.oninput = () => { entry.headword = headword.value; };
          const preferred = input(entry.preferred); preferred.oninput = () => { entry.preferred = preferred.value; }; details.append(field('Tibetan term', headword), field('Preferred translation', preferred));
          for (const [key, label] of [['definition', 'Definition'], ['context', 'Usage context'], ['rationale', 'Rationale'], ['phonetic', 'Phonetic exception']] as const) { const editor = input(entry[key]); editor.oninput = () => { entry[key] = editor.value; }; details.append(field(label, editor)); }
          for (const [key, label] of [['aliases', 'Aliases'], ['allowed', 'Allowed renderings'], ['discouraged', 'Discouraged renderings']] as const) { const editor = input(entry[key].join('; ')); editor.onchange = () => { entry[key] = editor.value.split(';').map(v => v.trim()).filter(Boolean); }; details.append(field(label, editor, 'Separate alternatives with semicolons.')); }
          const mandatory = input(); mandatory.type = 'checkbox'; mandatory.checked = entry.mandatory; mandatory.onchange = () => { entry.mandatory = mandatory.checked; }; details.append(field('Mandatory rendering', mandatory), button(entry.active ? 'Retire term' : 'Reactivate term', () => { entry.active = !entry.active; renderEntries(); }, 'quiet')); entries.append(details);
        } }; search.oninput = renderEntries; renderEntries(); content.append(button('+ Add term', () => { const entry: GlossaryEntry = {entry_id: operation(), headword: '', preferred: '', language: this.edition?.target_language ?? 'en', aliases: [], allowed: [], discouraged: [], definition: '', context: '', rationale: '', references: [], phonetic: '', mandatory: true, active: true}; value.entries.push(entry); search.value = ''; renderEntries(); }, 'quiet'));
      }
      content.append(button('Save policy revision', async () => { const saved = await api<{policy: Policy}>(`/policies/${value.policy_id}`, 'PUT', {name: name.value, scope: value.scope, scope_id: value.scope_id, expected_revision: value.revision, entries: value.entries, guidelines: value.guidelines, active: value.active}); notify('Policy revision saved. Existing translations remain unchanged.'); const impact = await api<{affected: unknown[]}>(`/policies/${saved.policy.policy_id}/impact`); if (impact.affected.length) notify(`${impact.affected.length} passages need policy review.`); await this.renderPanel(); }, 'primary'));
    }; menu.onchange = render; render();
  }
}
void new Workbench().start().catch(report);
