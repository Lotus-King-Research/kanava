import './style.css';
import {Appearance} from './appearance';
import {api, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {DraftSession, pendingDrafts} from './drafts';
import {capture, readText, renderText, type TextSelection} from './text';
import type {Alignment, Annotation, Draft, Edition, GlossaryEntry, Pair, Policy, Project, ProjectDetail, Row, SegmentState, SourceVersion, Token} from './types';

class Workbench {
  private projects: Project[] = []; private project: ProjectDetail | null = null; private edition: Edition | null = null;
  private readonly root = document.querySelector('#app')!; private readonly sidebar = el('aside', 'library');
  private readonly main = el('main', 'workspace'); private readonly top = el('header', 'workspace-header');
  private readonly scroll = el('section', 'text-scroll'); private readonly inspector = el('aside', 'inspector');
  private readonly inspectorBody = el('div', 'inspector-body'); private readonly inspectorTitle = el('h2');
  private readonly appearance = new Appearance(); private sessions = new Map<number, DraftSession>();
  private active: number | null = null; private activeState: SegmentState | null = null; private selected: TextSelection | null = null;
  private selectedSide: 'source' | 'target' = 'source'; private selectionSegment: number | null = null; private selectionEdition: string | null = null; private selectionBase = ''; private view: 'editor' | 'reader' = 'editor'; private panel = 'alignment';
  private rows: Row[] = []; private nextAfter: number | null = null; private pageAfter = 0; private loadSequence = 0; private returnFocus: HTMLElement | null = null;

  async start() {
    this.root.append(this.sidebar, this.main, this.inspector); this.main.append(this.top, this.scroll); this.inspector.hidden = true;
    const heading = el('header', 'inspector-header'); heading.append(this.inspectorTitle, button('Close', () => this.closePanel(), 'quiet')); this.inspector.append(heading, this.inspectorBody);
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !document.querySelector('dialog[open]')) this.closePanel();
      if ((event.metaKey || event.ctrlKey) && event.key === 's') { event.preventDefault(); void this.flush().then(() => notify('Drafts saved.')).catch(report); }
    });
    window.addEventListener('beforeunload', event => { if ([...this.sessions.values()].some(s => s.dirty)) { event.preventDefault(); void this.flush(); } });
    document.addEventListener('paste', event => { const target = event.target instanceof HTMLElement ? event.target.closest('[contenteditable]') : null; if (target && !event.defaultPrevented) { event.preventDefault(); document.execCommand('insertText', false, event.clipboardData?.getData('text/plain') ?? ''); } });
    document.addEventListener('selectionchange', () => {
      const selection = window.getSelection(); const parent = selection?.anchorNode?.parentElement;
      const node = parent?.closest<HTMLElement>('[data-side]'); if (!node || selection?.isCollapsed) return;
      const captured = capture(node); if (captured && captured.text) { this.selected = captured; this.selectedSide = node.dataset.side as 'source' | 'target'; this.selectionSegment = Number(node.closest<HTMLElement>('[data-segment]')?.dataset.segment); this.selectionEdition = this.edition?.translation_edition_id ?? null; this.selectionBase = readText(node); }
    });
    await this.appearance.load(); await this.reloadLibrary();
    void Promise.all([document.fonts.load('24px \"Noto Serif Tibetan\"', 'བོད་'), document.fonts.load('19px Lora', 'Translation')]).then(fonts => { if (fonts.some(f => f.length === 0)) notify('A bundled font could not load. The current display is using a fallback.', true); }).catch(report);
    const previous = localStorage.getItem('kanava-project'); if (previous && this.projects.some(p => p.project_id === previous)) await this.openProject(previous); else this.empty();
    const pending = await pendingDrafts(); if (pending.length) notify(`${pending.length} local draft${pending.length === 1 ? '' : 's'} available for recovery. Open the corresponding passage to review.`);
  }
  private async flush() { await Promise.all([...this.sessions.values()].map(s => s.flush())); if ([...this.sessions.values()].some(s => s.conflicted)) throw new Error('A draft has a save conflict. Its local recovery copy is retained.'); }
  private async reloadLibrary() { this.projects = await api<Project[]>('/projects'); this.renderLibrary(); }
  private renderLibrary() {
    this.sidebar.replaceChildren(); const masthead = el('div', 'masthead'); masthead.append(el('span', 'wordmark', 'kanava'), el('span', 'caption', 'A place for translation'));
    const search = input('', 'Find a text…'); search.setAttribute('aria-label', 'Search projects'); const list = el('nav', 'project-list'); list.setAttribute('aria-label', 'Projects');
    const render = () => { list.replaceChildren(); for (const project of this.projects.filter(p => !p.archived && `${p.title} ${p.author}`.toLowerCase().includes(search.value.toLowerCase()))) {
      const item = button('', () => this.openProject(project.project_id), 'project-link' + (this.project?.project.project_id === project.project_id ? ' selected' : ''));
      item.append(el('span', 'project-title', project.title), el('small', 'muted', project.author || 'Translation project')); list.append(item);
    } }; search.oninput = render; render();
    const row = el('div', 'section-label'); row.append(el('span', '', 'LIBRARY'), el('span', 'muted', String(this.projects.filter(p => !p.archived).length)));
    const bottom = el('footer', 'library-footer'); bottom.append(button('Appearance', () => this.openPanel('appearance'), 'quiet'), el('small', 'muted', 'Local library · single user'));
    this.sidebar.append(masthead, button('+  New translation', () => this.importDialog(), 'primary new-project'), search, row, list, bottom);
  }
  private empty() { this.top.replaceChildren(); this.scroll.replaceChildren(); const section = el('div', 'empty-state'); section.append(el('p', 'eyebrow', 'KANAVA'), el('h1', '', 'Begin with the source.'), el('p', 'muted', 'Bring a Tibetan text into your library. Its source, translations, research and editions stay together.'), button('Create a translation project', () => this.importDialog(), 'primary')); this.scroll.append(section); }
  private importDialog() {
    const modal = dialog('New translation', true); const title = input('', 'Text title'); const author = input('', 'Author'); const mode = select([{label: 'Paste Tibetan text', value: 'paste'}, {label: 'Lotsawa House URL', value: 'url'}], 'paste');
    const text = el('div', 'source-import tibetan editable'); text.contentEditable = 'true'; text.role = 'textbox'; text.ariaMultiLine = 'true'; text.dataset.placeholder = 'Paste the Tibetan source here…'; text.setAttribute('aria-label', 'Tibetan source');
    text.addEventListener('paste', e => { e.preventDefault(); document.execCommand('insertText', false, e.clipboardData?.getData('text/plain') ?? ''); });
    const url = input('', 'https://www.lotsawahouse.org/bo/…'); url.type = 'url'; url.hidden = true; mode.onchange = () => { text.hidden = mode.value !== 'paste'; url.hidden = mode.value !== 'url'; };
    const metadata = el('div', 'form-columns'); metadata.append(field('Title', title), field('Author', author));
    const submit = button('Create project', async () => { submit.disabled = true; try { const result = await api<{project: Project}>('/projects', 'POST', {title: title.value, author: author.value, text: mode.value === 'paste' ? readText(text) : null, url: mode.value === 'url' ? url.value : null, target_language: 'en'}); modal.close(); await this.reloadLibrary(); await this.openProject(result.project.project_id); } finally { submit.disabled = false; } }, 'primary');
    modal.append(metadata, field('Source', mode), text, url, el('p', 'muted', 'The imported source is retained unchanged. Corrections create a source edition.'), submit); text.focus();
  }
  private async openProject(id: string) {
    await this.flush(); const sequence = ++this.loadSequence; const project = await api<ProjectDetail>(`/projects/${id}`); if (sequence !== this.loadSequence) return;
    this.project = project; this.edition = project.editions.find(e => e.source_edition_id === project.project.selected_source_edition_id && e.purpose === 'readable') ?? project.editions[0];
    this.active = null; this.activeState = null; this.selected = null; this.pageAfter = 0; localStorage.setItem('kanava-project', id); this.renderLibrary(); this.renderHeader(); await this.loadRows();
  }
  private renderHeader() {
    if (!this.project || !this.edition) return; const project = this.project; const edition = this.edition; this.top.replaceChildren();
    const title = el('div', 'project-heading'); title.append(el('p', 'eyebrow', project.project.author || 'TRANSLATION PROJECT'), el('h1', '', project.project.title));
    const actions = el('div', 'header-actions'); actions.append(button('Glossary', () => this.openPanel('glossary'), 'quiet'), button('Guidelines', () => this.openPanel('guidelines'), 'quiet'), button('Appearance', () => this.openPanel('appearance'), 'quiet'));
    const line = el('div', 'title-line'); line.append(title, actions);
    const tools = el('div', 'document-toolbar'); const editionMenu = select(project.editions.map(e => ({label: `${e.name} · ${e.target_language}`, value: e.translation_edition_id})), edition.translation_edition_id);
    editionMenu.setAttribute('aria-label', 'Translation edition'); editionMenu.onchange = () => void (async () => { await this.flush(); this.edition = project.editions.find(e => e.translation_edition_id === editionMenu.value)!; this.active = null; this.activeState = null; this.pageAfter = 0; this.renderHeader(); await this.loadRows(); })().catch(report);
    const source = project.source_editions.find(s => s.source_edition_id === edition.source_edition_id)!;
    tools.append(editionMenu, button('+ Edition', () => this.editionDialog(), 'quiet'), el('span', 'toolbar-separator'), button(source.name, () => this.sourceDialog(), 'quiet source-switch'), el('span', 'spacer'), button(this.view === 'editor' ? 'Reader' : 'Editor', async () => { await this.flush(); this.view = this.view === 'editor' ? 'reader' : 'editor'; this.renderHeader(); await this.loadRows(); }, 'quiet'), button('Research', () => this.openPanel('research'), 'quiet'), button('Notes', () => this.openPanel('notes'), 'quiet'));
    const search = input('', 'Search source or translation'); search.setAttribute('aria-label', 'Search text'); search.className = 'text-search'; search.addEventListener('change', () => { this.pageAfter = 0; void this.loadRows(search.value).catch(report); }); tools.append(search);
    this.top.append(line, tools);
  }
  private async editionDialog() {
    if (!this.project || !this.edition) return; const project = this.project, parent = this.edition; const modal = dialog('Add translation edition'); const name = input('', 'Edition name'); const lang = input(parent.target_language); const purpose = select(['close', 'readable', 'custom'].map(x => ({label: x, value: x})), 'custom');
    modal.append(field('Name', name), field('Language tag', lang, 'For example en, fr, de or zh.'), field('Editorial purpose', purpose), button('Create edition', async () => { await api(`/projects/${project.project.project_id}/editions`, 'POST', {name: name.value, language: lang.value, purpose: purpose.value, source_edition_id: parent.source_edition_id, text_version_id: parent.text_version_id, parent_edition_id: null}); modal.close(); await this.openProject(project.project.project_id); }, 'primary'));
  }
  private async sourceDialog() {
    if (!this.edition || !this.project) return; await this.flush(); const edition = this.edition; const source = this.project.source_editions.find(s => s.source_edition_id === edition.source_edition_id)!; const projectId = this.project.project.project_id;
    const document = await api<SourceVersion>(`/sources/${edition.text_version_id}`); const modal = dialog(source.name, true); const text = el('div', 'source-import tibetan editable'); text.contentEditable = 'true'; text.role = 'textbox'; text.ariaMultiLine = 'true'; text.textContent = document.version.source_text; text.setAttribute('aria-label', 'Source edition text');
    const name = input('Edited source'); const reason = input('', 'What are you correcting?'); modal.append(el('p', 'muted', 'Edit the source directly. Saving creates a source edition and corresponding translation editions.'), text, field('New source edition', name), field('Reason', reason), button('Create source edition', async () => { await api(`/source-editions/${source.source_edition_id}/derive`, 'POST', {operation_id: operation(), expected_version: source.entity_version, text: readText(text), name: name.value, reason: reason.value, proposals: null}); modal.close(); await this.openProject(projectId); }, 'primary'));
  }
  private async loadRows(query = '') {
    if (!this.edition) return; await this.flush(); const eid = this.edition.translation_edition_id; const sequence = ++this.loadSequence;
    const result = await api<{rows: Row[]; total: number; next_after: number | null}>(`/editions/${eid}/segments?after=${this.pageAfter}&limit=50&query=${encodeURIComponent(query)}`);
    if (sequence !== this.loadSequence || eid !== this.edition.translation_edition_id) return; this.rows = result.rows; this.nextAfter = result.next_after; this.sessions.clear(); this.scroll.replaceChildren(); this.scroll.classList.toggle('reader-view', this.view === 'reader');
    if (!result.rows.length) { const source = await api<SourceVersion>(`/sources/${this.edition.text_version_id}`); const box = el('div', 'source-preview'); box.append(el('p', 'eyebrow', source.segment_count ? 'NO MATCHING PASSAGES' : 'SOURCE IMPORTED'), el('p', 'muted', source.segment_count ? 'Try a different search.' : 'Automatic processing is queued. The preserved source is available below.'), el('div', 'tibetan', source.version.source_text)); this.scroll.append(box); return; }
    if (this.view === 'editor') { const labels = el('div', 'column-labels'); labels.append(el('span', '', 'TIBETAN SOURCE'), el('span', '', `${this.edition.name.toUpperCase()} · ${result.total} PASSAGES`)); this.scroll.append(labels); }
    const recoveries = await pendingDrafts();
    for (const row of result.rows) {
      const article = el('article', 'segment-row'); article.dataset.segment = String(row.segment.segment_id); article.dataset.kind = row.segment.type;
      const rail = el('div', 'segment-rail'); const number = button(String(row.segment.segment_id).padStart(2, '0'), () => this.activate(row.segment.segment_id), 'segment-number'); number.setAttribute('aria-label', `Inspect passage ${row.segment.segment_id}`); rail.append(number);
      const source = el('div', 'source-text tibetan'); source.lang = 'bo'; source.dataset.side = 'source'; source.textContent = row.segment.source_text; source.addEventListener('mouseup', () => void this.activate(row.segment.segment_id).catch(report));
      const targetWrap = el('div', 'target-wrap'); const target = el('div', 'target-text editable'); target.lang = this.edition.target_language; target.dataset.side = 'target'; target.dataset.placeholder = 'Translation will appear here. You can also begin writing.'; target.setAttribute('aria-label', `Translation passage ${row.segment.segment_id}`);
      const status = el('span', 'save-status', row.draft ? row.draft.alignment_valid ? 'Draft · aligned' : 'Draft · alignment needs review' : row.head ? 'Translated · awaiting review' : 'Awaiting translation');
      if (this.view === 'editor') {
        target.contentEditable = 'true'; target.role = 'textbox'; target.ariaMultiLine = 'true';
        const session = new DraftSession(eid, row, target, status, () => { if (this.active === row.segment.segment_id) this.activeState = null; }); this.sessions.set(row.segment.segment_id, session);
        target.addEventListener('focus', () => void this.activate(row.segment.segment_id).catch(report));
        const actions = el('div', 'row-actions'); const ready = button('Mark Ready', () => this.markReady(row.segment.segment_id), 'quiet'); const map = button('Alignment', async () => { await this.activate(row.segment.segment_id); await this.openPanel('alignment'); }, 'quiet'); actions.append(status, el('span', 'spacer'), map, ready);
        targetWrap.append(target, actions);
        const pending = recoveries.find(p => p.editionId === eid && p.segmentId === row.segment.segment_id);
        if (pending && pending.text !== (row.draft?.text ?? row.head?.target_text ?? '')) targetWrap.append(button('Review recovered local draft', () => { const modal = dialog('Recover local draft', true); modal.append(el('h3', '', 'Current saved text'), el('div', 'translation-preview', readText(target)), el('h3', '', 'Local recovery copy'), el('div', 'translation-preview', pending.text), button('Restore as a new draft', async () => { renderText(target, pending.text); session.conflicted = false; session.changed(); await session.flush(); modal.close(); }, 'primary')); }, 'recovery'));
      } else { renderText(target, row.draft?.text ?? row.head?.target_text ?? '', row.draft?.marks ?? []); targetWrap.append(target); }
      article.append(rail, source, targetWrap); if (row.segment.boundary_uncertain) article.title = row.segment.boundary_reason ?? 'Uncertain source boundary'; this.scroll.append(article);
    }
    const pagination = el('footer', 'pagination'); if (this.pageAfter) pagination.append(button('Previous passages', async () => { this.pageAfter = Math.max(0, this.pageAfter - 50); await this.loadRows(query); }, 'quiet')); pagination.append(el('span', 'muted', `${this.rows[0].segment.segment_id}–${this.rows.at(-1)!.segment.segment_id} of ${result.total}`)); if (this.nextAfter !== null) pagination.append(button('Next passages', async () => { this.pageAfter = this.nextAfter!; await this.loadRows(query); }, 'quiet')); this.scroll.append(pagination);
  }
  private async activate(id: number) {
    if (!this.edition) return; if (this.selectionSegment !== id || this.selectionEdition !== this.edition.translation_edition_id) this.selected = null; this.active = id; this.scroll.querySelectorAll('.segment-row').forEach(row => row.classList.toggle('active', (row as HTMLElement).dataset.segment === String(id)));
    const eid = this.edition.translation_edition_id; const state = await api<SegmentState>(`/editions/${eid}/segments/${id}`); if (this.active !== id || this.edition?.translation_edition_id !== eid) return; this.activeState = state;
    if (!this.inspector.hidden && ['alignment', 'history', 'research', 'notes'].includes(this.panel)) await this.renderPanel();
  }
  private async openPanel(name: string) { this.returnFocus = document.activeElement as HTMLElement; this.panel = name; this.inspector.hidden = false; await this.renderPanel(); }
  private closePanel() { this.inspector.hidden = true; this.inspector.inert = true; this.returnFocus?.focus(); }
  private async renderPanel() {
    this.inspector.inert = false; this.inspectorTitle.textContent = ({appearance: 'Appearance', alignment: 'Alignment', history: 'Revision history', research: 'Research', notes: 'Notes & apparatus', glossary: 'Terminology', guidelines: 'Translation guidelines'} as Record<string, string>)[this.panel]; this.inspectorBody.replaceChildren();
    if (this.panel === 'appearance') { this.appearance.panel(this.inspectorBody); return; }
    if (this.panel === 'glossary' || this.panel === 'guidelines') { await this.policyPanel(); return; }
    if (!this.active || !this.edition) { this.inspectorBody.append(el('p', 'muted', 'Select a passage to begin.')); return; }
    if (this.panel === 'notes') { await this.notesPanel(); return; }
    if (this.panel === 'history') { await this.historyPanel(); return; }
    if (this.panel === 'research') { this.researchPanel(); return; }
    this.alignmentPanel();
  }
  private alignmentPanel() {
    const state = this.activeState; if (!state || !this.edition || !this.active) return; const eid = this.edition.translation_edition_id, id = this.active;
    const sourceIds = new Set<number>(), targetIds = new Set<number>(); let groups: Alignment[] = structuredClone(state.draft?.alignment ?? state.head?.alignment ?? []);
    this.inspectorBody.append(el('p', 'muted', 'Select Tibetan and translation tokens, then link them. Every occurrence needs one relationship.'), button('Revision history', () => this.openPanel('history'), 'quiet'));
    const banks = el('div', 'token-banks'); const relationships = el('div', 'relationships');
    const renderTokens = (tokens: Token[], chosen: Set<number>, label: string, tibetan: boolean) => { const section = el('section'); section.append(el('h3', 'eyebrow', label)); const bank = el('div', 'token-bank' + (tibetan ? ' tibetan' : ''));
      for (const token of tokens.filter(t => t.kind !== 'whitespace')) { const b = button(token.text, () => { if (chosen.has(token.token_id)) chosen.delete(token.token_id); else chosen.add(token.token_id); b.classList.toggle('selected', chosen.has(token.token_id)); b.setAttribute('aria-pressed', String(chosen.has(token.token_id))); }, 'token'); b.title = `Token ${token.token_id} · ${token.start}–${token.end}`; bank.append(b); } section.append(bank); return section; };
    banks.append(renderTokens(state.source_tokens?.tokens ?? [], sourceIds, 'Source', true), renderTokens(state.target_tokens, targetIds, 'Translation', false));
    const kind = select(['lexical', 'punctuation', 'target_grammar', 'source_implicit'].map(x => ({label: x.replaceAll('_', ' '), value: x})), 'lexical'); const reason = input('', 'Reason for grammar or implicit meaning');
    const renderGroups = () => { relationships.replaceChildren(); groups.forEach((group, index) => { const left = (state.source_tokens?.tokens ?? []).filter(t => group.source_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const right = state.target_tokens.filter(t => group.target_token_ids.includes(t.token_id)).map(t => t.text).join(' '); const item = el('div', 'relationship'); item.append(el('span', 'tibetan', left || '∅'), el('span', 'mapping-arrow', '↔'), el('span', '', right || '∅'), button('Remove', () => { groups.splice(index, 1); renderGroups(); }, 'quiet')); if (group.reason) item.title = group.reason; relationships.append(item); }); };
    const link = button('Link selected tokens', () => { if (!sourceIds.size && !targetIds.size) return; groups = groups.filter(g => !g.source_token_ids.some(t => sourceIds.has(t)) && !g.target_token_ids.some(t => targetIds.has(t))); groups.push({source_token_ids: [...sourceIds].sort((a,b) => a-b), target_token_ids: [...targetIds].sort((a,b) => a-b), kind: kind.value as Alignment['kind'], reason: reason.value || null, transliteration_tag: null, transliteration_profile_ref: null}); sourceIds.clear(); targetIds.clear(); banks.querySelectorAll('.selected').forEach(x => { x.classList.remove('selected'); x.setAttribute('aria-pressed', 'false'); }); renderGroups(); }, 'primary');
    const save = button('Save mapping', async () => { const session = this.sessions.get(id); if (!session) return; await session.flush(); if (session.conflicted) return; if (readText(session.node) !== (state.draft?.text ?? state.head?.target_text ?? '')) { await this.activate(id); throw new Error('The text changed. Review its refreshed token mapping before saving.'); } const draft = await api<Draft>(`/editions/${eid}/segments/${id}/draft`, 'PUT', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: readText(session.node), source_token_snapshot_id: state.source_tokens?.token_snapshot_id, alignment: groups, marks: session.draft?.marks ?? [], origin: 'human', provenance_ref: null}); session.replace(draft);
      if (draft.alignment_valid) { const result = await api<{revision: Pair; draft: Draft}>(`/editions/${eid}/segments/${id}/commit`, 'POST', {operation_id: operation(), expected_sequence: draft.sequence, expected_parent_revision: session.revision, reason: 'Manual alignment review'}); session.replace(result.draft, result.revision); notify('Revision accepted. Ready remains a separate review decision.'); } else notify(draft.diagnostics.map(d => d.message).join(' '), true); await this.activate(id); }, 'primary');
    this.inspectorBody.append(banks, field('Relationship', kind), field('Explanation', reason), link, relationships, save); renderGroups();
    for (const finding of state.terminology_findings) this.inspectorBody.append(el('p', 'finding', finding.message));
    this.suggestions(state, this.inspectorBody);
  }
  private suggestions(state: SegmentState, container: HTMLElement) {
    for (const proposal of state.proposals) { const card = el('article', 'suggestion'); card.append(el('p', 'eyebrow', proposal.state), el('p', '', proposal.reason), el('small', 'muted', 'BEFORE'), el('div', 'before translation-preview', proposal.old_text || 'Insertion'), el('small', 'muted', 'AFTER'), el('div', 'after translation-preview', proposal.new_text || 'Deletion'));
      if (['pending', 'conflicted'].includes(proposal.state)) { const actions = el('div', 'panel-actions'); actions.append(button('Accept', async () => { const session = this.sessions.get(state.segment.segment_id)!; await session.flush(); const result = await api<{draft: Draft}>('/proposals/decide', 'POST', {operation_id: operation(), client_id: clientId, proposal_ids: [proposal.proposal_id], decision: 'accept'}); session.replace(result.draft); await this.activate(state.segment.segment_id); }, 'primary'), button('Decline', async () => { await api('/proposals/decide', 'POST', {operation_id: operation(), client_id: clientId, proposal_ids: [proposal.proposal_id], decision: 'decline'}); await this.activate(state.segment.segment_id); }, 'quiet')); card.append(actions); } container.append(card); }
  }
  private async markReady(id: number) {
    if (!this.edition) return; await this.flush(); await this.activate(id); const state = this.activeState!, eid = this.edition.translation_edition_id; if (!state.head) throw new Error('Accept an aligned translation revision before marking Ready.');
    const mark = async (acknowledge: boolean) => { await api(`/editions/${eid}/segments/${id}/ready`, 'POST', {revision: state.head!.revision, acknowledge_findings: acknowledge, ready: !state.ready}); notify(state.ready ? 'Ready marking removed.' : 'Passage marked Ready.'); await this.activate(id); const article = this.scroll.querySelector(`[data-segment="${id}"]`); article?.querySelector('.save-status')?.replaceChildren(document.createTextNode(state.ready ? 'Review reopened' : 'Ready · reviewed by you')); };
    try { await mark(false); } catch (error) { if ((error as {code?: string}).code !== 'REVIEW_ACKNOWLEDGEMENT_REQUIRED') throw error; const modal = dialog('Review remaining findings'); modal.append(el('p', '', 'Marking Ready records that you have reviewed this exact revision and acknowledge its remaining findings.'), ...state.terminology_findings.map(f => el('p', 'finding', f.message)), ...state.reviews.flatMap(r => r.findings.map(f => el('p', 'finding', f.note))), button('Mark Ready with acknowledgement', async () => { await mark(true); modal.close(); }, 'primary')); }
  }
  private async historyPanel() {
    if (!this.edition || !this.active) return; const eid = this.edition.translation_edition_id, id = this.active; const values = await api<Pair[]>(`/editions/${eid}/segments/${id}/history`);
    for (const pair of values) { const item = el('article', 'history-entry'); item.append(el('h3', '', `Revision ${pair.revision}`), el('small', 'muted', `${pair.origin} · ${new Date(pair.created_at).toLocaleString()}`), el('div', 'translation-preview', pair.target_text), button('Restore as a new draft', async () => { const session = this.sessions.get(id)!; await session.flush(); const draft = await api<Draft>(`/editions/${eid}/segments/${id}/restore/${pair.revision}`, 'POST', {client_id: clientId, operation_id: operation(), expected_sequence: session.sequence, expected_parent_revision: session.revision, text: '', alignment: null, marks: [], origin: 'human', provenance_ref: null}); session.replace(draft); notify('Historical text restored as a draft; accepted history is retained.'); }, 'quiet')); this.inspectorBody.append(item); }
  }
  private researchPanel() {
    this.inspectorBody.append(el('p', 'muted', this.selected ? 'Selected passage' : 'Select Tibetan or translation text to research it.'));
    if (this.selected) this.inspectorBody.append(el('div', this.selectedSide === 'source' ? 'selection-preview tibetan' : 'selection-preview', this.selected.text));
    for (const name of ['Research keyword', 'Suggest translation', 'Lookup word', 'Find examples', 'Explain grammar']) this.inspectorBody.append(button(name, () => notify('The CLI research worker is not connected yet.', true), 'research-command'));
    if (this.activeState) this.suggestions(this.activeState, this.inspectorBody);
  }
  private async notesPanel() {
    if (!this.project || !this.edition || !this.active) return; const project = this.project.project.project_id, edition = this.edition, id = this.active;
    const annotations = await api<Annotation[]>(`/projects/${project}/annotations?edition_id=${edition.translation_edition_id}&segment_id=${id}`);
    const type = select([{label: 'Research reference / note', value: 'research'}, {label: 'Editorial comment', value: 'editorial'}, {label: 'Pedurma apparatus', value: 'pedurma'}], 'research'); const body = el('div', 'note-editor editable'); body.contentEditable = 'true'; body.role = 'textbox'; body.ariaMultiLine = 'true'; body.dataset.placeholder = 'Write a note…';
    const lemma = input('', 'Lemma'), witness = input('', 'Witness'), reading = input('', 'Variant reading'); const variants = el('div'); variants.append(field('Lemma', lemma), field('Witness', witness), field('Reading', reading)); variants.hidden = true; type.onchange = () => { variants.hidden = type.value !== 'pedurma'; };
    this.inspectorBody.append(field('Note type', type), body, variants, button('Save note', async () => { await this.flush(); const state = await api<SegmentState>(`/editions/${edition.translation_edition_id}/segments/${id}`); const selected = this.selected; if (selected && (this.selectionSegment !== id || this.selectionEdition !== edition.translation_edition_id || this.selectionBase !== (this.selectedSide === 'source' ? state.segment.source_text : state.draft?.text ?? state.head?.target_text ?? ''))) throw new Error('The annotation selection changed. Select the passage again.'); await api(`/projects/${project}/annotations/${operation()}`, 'PUT', {operation_id: operation(), expected_revision: 0, annotation: {type: type.value, body: readText(body), anchor_side: selected ? this.selectedSide : 'source', draft_sequence: selected && this.selectedSide === 'target' ? state.draft?.sequence ?? null : null, text_version_id: edition.text_version_id, segment_id: id, translation_edition_id: edition.translation_edition_id, revision: state.head?.revision ?? null, start: selected?.start ?? null, end: selected?.end ?? null, anchor_text: selected?.text ?? '', lemma: type.value === 'pedurma' ? lemma.value : '', variants: type.value === 'pedurma' && witness.value ? [{witness: witness.value, reading: reading.value, locator: ''}] : []}}); this.selected = null; await this.renderPanel(); }, 'primary'));
    for (const annotation of annotations) { const card = el('article', 'annotation'); card.append(el('p', 'eyebrow', `${annotation.type} · ${annotation.anchor_status}`)); if (annotation.anchor_text) card.append(el('blockquote', '', annotation.anchor_text)); card.append(el('p', '', annotation.body)); for (const v of annotation.variants) card.append(el('p', 'tibetan', `${v.witness}: ${v.reading}`)); this.inspectorBody.append(card); }
  }
  private async policyPanel() {
    const policies = await api<Policy[]>('/policies'); const projectId = this.project?.project.project_id; const relevant = policies.filter(p => p.scope === 'global' || p.scope_id === projectId || p.scope_id === this.edition?.translation_edition_id);
    const menu = select([{label: 'New project collection', value: ''}, ...relevant.map(p => ({label: `${p.name} · ${p.scope}`, value: p.policy_id}))], relevant[0]?.policy_id ?? ''); const content = el('div'); this.inspectorBody.append(field('Collection', menu), content);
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
