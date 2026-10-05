import {recoveryStorage} from './account';
import {autosave, type Autosave} from './autosave';
import {api, ApiError, button, clientId, dialog, el, field, input, notify, operation, report, select} from './client';
import {stamped} from './dates';
import {readText} from './text';
import {renderNoteBody} from './note_body';
import type {SourceDraftState} from './source_editor';
import type {Mark} from './types';

export interface Citation {title: string; author: string; url: string; locator: string; passage: string; passage_marks?: Mark[]}
export interface Reading {witness: string; witness_id?: string | null; reading: string; locator: string}
export interface NoteInput {
  type: 'research' | 'editorial' | 'pedurma'; body: string; anchor_side: 'source' | 'target';
  body_marks?: Mark[]; additional_segments?: number[];
  draft_sequence: number | null; text_version_id: string | null; segment_id: number | null;
  translation_edition_id: string | null; revision: number | null; start: number | null; end: number | null;
  anchor_text: string; reference: Citation | null; reference_ids: string[]; tags: string[];
  lemma: string; original_marker: string; raw_apparatus: string; variants: Reading[];
  parent_annotation_id: string | null; state: 'open' | 'resolved' | 'completed' | 'closed'; assigned_to?: 'reviewer' | 'translator' | 'unassigned'; closure_reason?: string; reattachment_reason: string;
}
export interface Note extends NoteInput {anchor_text_sha256: string | null; annotation_id: string; entity_version: number; anchor_status: string; updated_at: string; actor?: string; imported_note_id?: string; package_id?: string; assets?: {path:string;media_type:string}[]}
interface Resource {reference_id?: string; witness_id?: string; reference?: Citation; siglum?: string; description?: string; active: boolean; entity_version: number}
interface Page<T> {entries: T[]; next_before: number | null; total?: number}
export interface EditorialHost {
  projectId: string; sourceId: string; libraryId: string;
  anchor(): Promise<Partial<NoteInput>>;
  openDraft(draft: SourceDraftState, passage?: number): Promise<void>;
  navigate(note: Note): Promise<void>;
}
const empty = (): NoteInput => ({type: 'research', body: '', body_marks: [], additional_segments: [], anchor_side: 'source', draft_sequence: null,
  text_version_id: null, segment_id: null, translation_edition_id: null, revision: null, start: null, end: null,
  anchor_text: '', reference: null, reference_ids: [], tags: [], lemma: '', original_marker: '', raw_apparatus: '',
  variants: [], parent_annotation_id: null, state: 'open', assigned_to: 'reviewer', closure_reason: '', reattachment_reason: ''});
const noteInput = (note: Partial<NoteInput>): NoteInput => {
  const result = empty();
  for (const key of Object.keys(result) as (keyof NoteInput)[]) if (key in note) Object.assign(result, {[key]: note[key]});
  return result;
};
function prose(text: string, label: string, className = '') {
  const node = el('div', 'note-editor editable completion-prose ' + className);
  node.contentEditable = 'plaintext-only'; node.role = 'textbox'; node.ariaMultiLine = 'true';
  node.setAttribute('aria-label', label); node.textContent = text; return node;
}

export class EditorialPane {
  constructor(private root: HTMLElement, private host: EditorialHost) {}
  async mount() {
    const filters = el('div', 'panel-actions');
    const kind = select(['all', 'research', 'editorial', 'pedurma'].map(value => ({value, label: value === 'all' ? 'All note types' : value})), 'all');
    kind.setAttribute('aria-label', 'Annotation type filter');
    const state = select(['all', 'open', 'completed', 'closed'].map(value => ({value, label: value === 'all' ? 'All note states' : value})), 'all');
    state.setAttribute('aria-label', 'Annotation state filter');
    const query = input('', 'Search notes literally…'); query.setAttribute('aria-label', 'Search notes');
    const list = el('div'), nav = el('div', 'panel-actions'), count = el('p', 'muted');
    const actions = el('div', 'panel-actions'); actions.append(
      button('New note', () => this.edit(), 'primary'),
      button('Bibliography', () => this.resources('bibliography'), 'quiet'),
      button('Witnesses', () => this.resources('witness'), 'quiet'));
    filters.append(kind, state, query); this.root.replaceChildren(actions, filters, count, list, nav);
    let sequence = 0;
    const load = async (before = 0) => {
      const request = ++sequence;
      const params = new URLSearchParams({query: query.value, before: String(before), limit: '30'});
      if (kind.value !== 'all') params.set('kind', kind.value);
      if (state.value !== 'all') params.set('state', state.value);
      const result = await api<Page<Note>>(`/projects/${this.host.projectId}/editorial/notes?${params}`);
      if (request !== sequence || !this.root.isConnected) return;
      count.textContent = `${result.total} notes · only this page is loaded`;
      list.replaceChildren(...result.entries.map(note => this.card(note))); nav.replaceChildren();
      if (before) nav.append(button('Newest notes', () => load(), 'quiet'));
      if (result.next_before !== null) nav.append(button('Older notes', () => load(result.next_before!), 'quiet'));
      if (!result.entries.length) list.append(el('p', 'muted', 'No notes match these filters.'));
    };
    kind.onchange = state.onchange = query.onchange = () => void load().catch(report);
    await load();
  }
  async showNote(annotationId: string, selection?: {field: string; start: number; end: number; text_sha256: string}) {
    const note = await api<Note>(`/projects/${this.host.projectId}/editorial/notes/${annotationId}`);
    if (!this.root.isConnected) return;
    const card = this.card(note);
    if (selection) {
      const node = card.querySelector<HTMLElement>(`[data-note-field="${selection.field}"]`);
      if (!node) throw new Error('The matched annotation field is no longer available. Refresh search.');
      const text = node.textContent ?? '';
      const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
      const hash = [...new Uint8Array(bytes)].map(value => value.toString(16).padStart(2, '0')).join('');
      if (hash !== selection.text_sha256) throw new Error('The annotation changed after search. Refresh before navigating.');
      const scalars = Array.from(text); node.replaceChildren(document.createTextNode(scalars.slice(0, selection.start).join('')), el('mark', '', scalars.slice(selection.start, selection.end).join('')), document.createTextNode(scalars.slice(selection.end).join('')));
    }
    this.root.replaceChildren(button('Back to all notes', () => this.mount(), 'quiet'), card);
  }
  private card(note: Note) {
    const card = el('article', 'annotation completion-card');
    card.append(el('p', 'eyebrow', `${note.type} · ${note.state==='resolved'?'completed':note.state} · ${note.anchor_status}`));
    if (note.parent_annotation_id) card.append(el('small', 'muted', 'Reply to ' + note.parent_annotation_id));
    if (note.anchor_text) {const anchor = el('blockquote', note.anchor_side === 'source' ? 'tibetan' : '', note.anchor_text); anchor.dataset.noteField = 'anchor_text'; card.append(anchor);}
    card.append(renderNoteBody(note, 'completion-prose'));
    if (note.tags.length) card.append(el('small', 'muted', note.tags.join(' · ')));
    if (note.reference) card.append(el('p', 'muted', `${note.reference.title} · ${note.reference.locator}`), el('blockquote', '', note.reference.passage));
    if (note.raw_apparatus) {const raw = el('p', 'completion-prose tibetan', note.raw_apparatus); raw.dataset.noteField = 'raw_apparatus'; card.append(raw);}
    for (const [index, variant] of note.variants.entries()) {
      const row = el('section', 'completion-card'); row.append(el('small', 'muted', `${variant.witness} · ${variant.locator}`), el('p', 'tibetan', variant.reading));
      row.append(button('Apply variant to source draft', () => this.variant(note, index), 'quiet')); card.append(row);
    }
    const actions = el('div', 'panel-actions'); actions.append(
      button('Edit note', () => this.edit(note), 'quiet'),
      button(note.state === 'open' ? 'Complete note' : 'Reopen note', async () => {
        await this.save(note.annotation_id, note.entity_version, {...noteInput(note), state: note.state === 'open' ? 'completed' : 'open', closure_reason:''});
        await this.mount();
      }, 'quiet'), button('Reply', () => this.edit(undefined, note), 'quiet'),
      button('Note history', () => this.history(note), 'quiet'));
    if (note.segment_id) actions.append(button('Open anchored passage', () => this.host.navigate(note), 'quiet'));
    for (const sid of note.additional_segments ?? []) actions.append(button(`Open passage ${sid}`, () => this.host.navigate({...note, segment_id:sid}), 'quiet'));
    actions.append(button('Reattach to current selection', async () => {
      const anchor = await this.host.anchor();
      if (anchor.start === null || anchor.start === undefined) throw new Error('Select the exact replacement anchor first.');
      const modal = dialog('Review annotation reattachment', true); const reason = input('', 'Reason for the new anchor');
      modal.append(el('h3', '', 'Where it is now'), el('blockquote', '', note.anchor_text), el('h3', '', 'New exact selection'), el('blockquote', '', anchor.anchor_text ?? ''), field('Reattachment reason', reason),
        button('Confirm exact reattachment', async () => {
          await api(`/projects/${this.host.projectId}/annotations/${note.annotation_id}/reattach`, 'POST', {
            operation_id: operation(), expected_revision: note.entity_version, anchor: {...noteInput(note), ...anchor}, reason: reason.value});
          modal.close(); await this.mount();
        }, 'primary'));
    }, 'quiet'));
    card.append(actions, stamped(el('small', 'muted', `Version ${note.entity_version} · ${note.actor ?? 'you'} · `), note.updated_at));
    return card;
  }
  private save(id: string, version: number, value: NoteInput, op: string = operation()) {
    return api<Note>(`/projects/${this.host.projectId}/annotations/${id}`, 'PUT', {operation_id: op, expected_revision: version, annotation: value});
  }
  private async edit(note?: Note, parent?: Note) {
    const anchor = note ? {} : parent ? noteInput(parent) : await this.host.anchor();
    let draft = noteInput(note ?? {...empty(), ...anchor, ...(parent ? {body: '', body_marks: [], parent_annotation_id: parent.annotation_id, assigned_to:'reviewer',state:'open',closure_reason:''} : {})});
    const modal = dialog(note ? 'Edit note' : parent ? 'Reply to note' : 'New note', true);
    let id = note?.annotation_id ?? operation(), version = note?.entity_version ?? 0;
    const legacyKey = `kanava-note:${this.host.libraryId}:${this.host.projectId}:${note?.annotation_id ?? 'new'}`;
    let journalKey = `${legacyKey}:${clientId}`, recoveredLegacy: string | null = null;
    let pending: {op: string; version: number; value: NoteInput} | null = null;
    const type = select(['research', 'editorial', 'pedurma'].map(value => ({value, label: value === 'research' ? 'Research reference / note' : value === 'editorial' ? 'Editorial comment' : 'Pedurma apparatus'})), draft.type);
    type.disabled = !!parent;
    const body = prose(draft.body, 'Note text'), tags = input(draft.tags.join(', '));
    const scope = select([{value: 'captured', label: 'This passage or selection'}, {value: 'project', label: 'The whole text'}], draft.segment_id ? 'captured' : 'project');
    scope.disabled = !!note || !!parent;
    const lemma = input(draft.lemma), marker = input(draft.original_marker), raw = prose(draft.raw_apparatus, 'Raw apparatus', 'tibetan');
    const variants = el('div'), apparatus = el('section');
    const collect = (): NoteInput => ({...draft, type: type.value as NoteInput['type'], body: readText(body), body_marks: readText(body) === draft.body ? draft.body_marks : [], tags: tags.value.split(',').map(v => v.trim()).filter(Boolean),
      ...(scope.value === 'project' && !note && !parent ? {anchor_side: 'source' as const, text_version_id: null, segment_id: null, translation_edition_id: null, revision: null, draft_sequence: null, start: null, end: null, anchor_text: ''} : {}),
      lemma: type.value === 'pedurma' ? lemma.value : '', original_marker: type.value === 'pedurma' ? marker.value : '',
      raw_apparatus: type.value === 'pedurma' ? readText(raw) : '', variants: type.value === 'pedurma' ? draft.variants : []});
    const journal = () => { try { recoveryStorage.setItem(journalKey, JSON.stringify({id, base: version, value: collect(), pending})); } catch { notify('The local note recovery copy could not be saved.', true); } };
    // An existing note saves as you type (H2); a change made by a button, not typing, says so here.
    let saver: Autosave | null = null; const edited = () => { journal(); saver?.changed(); };
    const renderVariants = () => {
      variants.replaceChildren();
      for (const [index, v] of draft.variants.entries()) {
        const box = el('div', 'completion-card'), witness = input(v.witness), reading = prose(v.reading, 'Variant reading', 'tibetan'), locator = input(v.locator);
        witness.disabled = !!v.witness_id;
        witness.oninput = () => { v.witness = witness.value; journal(); };
        reading.oninput = () => { v.reading = readText(reading); journal(); };
        locator.oninput = () => { v.locator = locator.value; journal(); };
        box.append(field('Witness siglum', witness), field('Reading', reading), field('Locator', locator), button('Remove variant', () => { draft.variants.splice(index, 1); renderVariants(); edited(); }, 'quiet'));
        variants.append(box);
      }
    };
    const chooseWitness = async () => {
      await this.pickResource('witness', item => { draft.variants.push({witness_id: item.witness_id, witness: item.siglum!, reading: '', locator: ''}); renderVariants(); edited(); });
    };
    apparatus.append(field('Lemma', lemma), field('Original marker', marker), field('Raw apparatus', raw), variants,
      button('Add witness reading', chooseWitness, 'quiet'), button('Add unregistered witness reading', () => { draft.variants.push({witness: '', reading: '', locator: ''}); renderVariants(); edited(); }, 'quiet'));
    apparatus.hidden = type.value !== 'pedurma'; type.onchange = () => { apparatus.hidden = type.value !== 'pedurma'; journal(); }; renderVariants();
    const references = el('div');
    const renderReferences = () => { references.replaceChildren(); for (const rid of draft.reference_ids) references.append(el('p', 'muted', rid), button('Remove reference', () => { draft.reference_ids = draft.reference_ids.filter(x => x !== rid); renderReferences(); edited(); }, 'quiet')); };
    renderReferences();
    // One save: the operation is retained until the library acknowledges it, so a retry never saves twice.
    const commit = async () => {
      pending ??= {op: operation(), version, value: structuredClone(collect())};
      const sent = pending; journal(); scope.disabled = true;
      try {
        const saved = await this.save(id, sent.version, sent.value, sent.op);
        version = saved.entity_version; pending = null;
        if (recoveredLegacy !== null && recoveryStorage.getItem(legacyKey) === recoveredLegacy) recoveryStorage.removeItem(legacyKey);
        recoveredLegacy = null;
        const oldKey = journalKey; journalKey = `kanava-note:${this.host.libraryId}:${this.host.projectId}:${id}:${clientId}`;
        if (oldKey !== journalKey) recoveryStorage.removeItem(oldKey);
        if (JSON.stringify(collect()) !== JSON.stringify(sent.value)) journal(); else recoveryStorage.removeItem(journalKey);
      } catch (error) {
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {pending = null; journal();}
        throw error;
      } finally {scope.disabled = version > 0 || !!parent;}
    };
    // A new note or reply is added on purpose; an existing note saves as you type and on closing.
    const add = note ? null : button(parent ? 'Add reply' : 'Add note', async () => {
      add!.disabled = true;
      try {
        await commit();
        // Text typed while the note was being added stays here, and adding again saves it to the same note.
        if (recoveryStorage.getItem(journalKey) !== null) { notify('Note added. Your newer changes are still here; add them again to save them too.'); return; }
        modal.close(); if (this.root.isConnected) await this.mount();
      } finally { add!.disabled = false; }
    }, 'primary');
    if (note) {
      saver = autosave([modal], commit, {delay: 1500, valid: () => !!readText(body).trim() || draft.type === 'pedurma', invalid: 'a note needs text.', within: modal});
      modal.addEventListener('close', () => void saver?.flush().then(() => this.root.isConnected ? this.mount() : undefined).catch(report));
    }
    modal.append(field('Note type', type), field('Attached to', scope), el('blockquote', '', draft.anchor_text || 'No text selected; the note is attached to the passage, or to the whole text.'),
      field('Note body', body), field('Tags, comma separated', tags), apparatus, references,
      button('Attach bibliography reference', () => this.pickResource('bibliography', item => { if (!draft.reference_ids.includes(item.reference_id!)) draft.reference_ids.push(item.reference_id!); renderReferences(); edited(); }), 'quiet'),
      el('p', 'muted', note ? 'Changes save as you type; each save is kept in the note’s history.' : 'What you write is kept in this browser until you add it.'), ...(add ? [add] : []));
    modal.addEventListener('input', journal);
    try {
      const localRaw = recoveryStorage.getItem(journalKey), legacyRaw = localRaw === null ? recoveryStorage.getItem(legacyKey) : null;
      const recovered = JSON.parse(localRaw ?? legacyRaw ?? 'null') as {id?: string; base: number; value: NoteInput; pending?: {op: string; version: number; value: NoteInput} | null} | null;
      if (recovered) modal.append(button('Review recovered note draft', () => {
        const compare = dialog('Recovered note draft', true); compare.append(el('p', 'muted', `Recovery base ${recovered.base}; current note ${version}. Review differences before saving.`), el('div', 'completion-prose', recovered.value.body),
          button('Use recovered note content', () => { recoveredLegacy = legacyRaw; if (recovered.pending && recovered.id && (!note || recovered.id === note.annotation_id)) {id = recovered.id; pending = recovered.pending;} draft = {...noteInput(recovered.value), ...Object.fromEntries(['anchor_side','draft_sequence','text_version_id','segment_id','translation_edition_id','revision','start','end','anchor_text'].map(key => [key, (note ?? anchor)[key as keyof typeof anchor]]).filter(([,v]) => v !== undefined))}; body.textContent = draft.body; tags.value = draft.tags.join(', '); lemma.value = draft.lemma; marker.value = draft.original_marker; raw.textContent = draft.raw_apparatus; type.value = draft.type; apparatus.hidden = draft.type !== 'pedurma'; renderVariants(); renderReferences(); journal(); compare.close(); }, 'primary'));
      }, 'recovery'));
    } catch { notify('The note kept in this browser could not be read, so it was not used.', true); }
    body.focus();
  }
  private async history(note: Note) {
    const modal = dialog('Annotation revision history', true), rows = el('div'), nav = el('div', 'panel-actions'); modal.append(rows, nav);
    const load = async (before = 0) => {
      const page = await api<Page<{entity_version: number; created_at: string; value: Note}>>(`/projects/${this.host.projectId}/editorial/${note.annotation_id}/history?before=${before}`);
      rows.replaceChildren(); nav.replaceChildren();
      for (const entry of page.entries) {
        const card = el('article', 'completion-card'); card.append(el('h3', '', `Note revision ${entry.entity_version}`), el('blockquote', '', entry.value.anchor_text), el('div', 'completion-prose', entry.value.body), stamped(el('small', 'muted', `${entry.value.state} · `), entry.created_at));
        card.append(button('Restore content as new note revision', async () => {
          const value = {...noteInput(entry.value), reattachment_reason: 'Explicit restoration of note revision ' + entry.entity_version};
          await this.save(note.annotation_id, note.entity_version, value); modal.close(); await this.mount();
        }, 'quiet')); rows.append(card);
      }
      if (before) nav.append(button('Newest revisions', () => load(), 'quiet'));
      if (page.next_before !== null) nav.append(button('Earlier revisions', () => load(page.next_before!), 'quiet'));
    }; await load();
  }
  private async pickResource(kind: 'bibliography' | 'witness', pick: (item: Resource) => void) {
    const modal = dialog(kind === 'bibliography' ? 'Choose bibliography reference' : 'Choose witness'), list = el('div'), nav = el('div'); modal.append(list, nav);
    const load = async (before = 0) => {
      const page = await api<Page<Resource>>(`/projects/${this.host.projectId}/editorial/resources/${kind}?before=${before}`);
      list.replaceChildren(); nav.replaceChildren();
      for (const item of page.entries) list.append(button((item.siglum ?? item.reference!.title) + (item.active ? '' : ' · retired'), () => { pick(item); modal.close(); }, 'quiet'));
      if (page.next_before !== null) nav.append(button('More resources', () => load(page.next_before!), 'quiet'));
      if (!page.entries.length) list.append(el('p', 'muted', 'Create a bibliography reference or witness first.'));
    }; await load();
  }
  async resources(kind: 'bibliography' | 'witness') {
    const modal = dialog(kind === 'bibliography' ? 'Project bibliography' : 'Project witnesses', true), list = el('div'), nav = el('div');
    const edit = (item?: Resource) => {
      const form = dialog(item ? (kind === 'bibliography' ? 'Edit bibliography reference' : 'Edit witness') : (kind === 'bibliography' ? 'New bibliography reference' : 'New witness'), true);
      const rid = item?.reference_id ?? null, wid = item?.witness_id ?? operation(); let version = item?.entity_version ?? 0;
      const title = input(item?.reference?.title ?? item?.siglum ?? ''), author = input(item?.reference?.author ?? ''), url = input(item?.reference?.url ?? ''), locator = input(item?.reference?.locator ?? ''), passage = prose(item?.reference?.passage ?? item?.description ?? '', kind === 'bibliography' ? 'Reference passage' : 'Witness description');
      let referenceId: string | null = kind === 'witness' ? rid : null;
      form.append(field(kind === 'bibliography' ? 'Reference title' : 'Witness siglum', title));
      if (kind === 'bibliography') form.append(field('Author', author), field('URL or local reference', url), field('Locator', locator));
      else form.append(button('Choose witness bibliography reference', () => this.pickResource('bibliography', selected => { referenceId = selected.reference_id!; notify('Reference selected: ' + selected.reference!.title); form.dispatchEvent(new Event('kanava:resource-chosen')); }), 'quiet'));
      const put = async () => {
        const base = {operation_id: operation(), expected_version: version, active: item?.active ?? true};
        const saved = kind === 'bibliography'
          ? await api<Resource>(`/projects/${this.host.projectId}/bibliography/${rid ?? wid}`, 'PUT', {...base, reference: {title: title.value, author: author.value, url: url.value, locator: locator.value, passage: readText(passage), passage_marks: readText(passage) === item?.reference?.passage ? item.reference.passage_marks ?? [] : []}})
          : await api<Resource>(`/projects/${this.host.projectId}/witnesses/${wid}`, 'PUT', {...base, siglum: title.value, description: readText(passage), reference_id: referenceId});
        version = saved.entity_version;
      };
      form.append(field(kind === 'bibliography' ? 'Exact supplied passage' : 'Description', passage));
      // A new reference or witness is added on purpose; an existing one saves as you type (H2).
      if (!item) form.append(button(kind === 'bibliography' ? 'Add reference' : 'Add witness', async () => {await put(); form.close(); await load();}, 'primary'));
      else {
        const saver = autosave([form], put, {valid: () => !!title.value.trim(), invalid: kind === 'bibliography' ? 'a reference needs a title.' : 'a witness needs a siglum.', within: form});
        form.addEventListener('kanava:resource-chosen', () => saver.changed(true));
        form.addEventListener('close', () => void load().catch(report));
      }
    };
    const load = async (before = 0) => {
      const page = await api<Page<Resource>>(`/projects/${this.host.projectId}/editorial/resources/${kind}?before=${before}`);
      list.replaceChildren(); nav.replaceChildren();
      for (const item of page.entries) {
        const card = el('article', 'completion-card'); card.append(el('h3', '', item.siglum ?? item.reference!.title), el('p', 'completion-prose', item.description ?? item.reference!.passage), el('small', 'muted', `Revision ${item.entity_version} · ${item.active ? 'active' : 'retired'}`), button('Edit resource', () => edit(item), 'quiet'));
        card.append(button(item.active ? 'Retire resource' : 'Reactivate resource', async () => {
          const base = {operation_id: operation(), expected_version: item.entity_version, active: !item.active};
          if (kind === 'bibliography') await api(`/projects/${this.host.projectId}/bibliography/${item.reference_id}`, 'PUT', {...base, reference: item.reference});
          else await api(`/projects/${this.host.projectId}/witnesses/${item.witness_id}`, 'PUT', {...base, siglum: item.siglum, description: item.description, reference_id: item.reference_id ?? null});
          await load(before);
        }, 'quiet')); list.append(card);
      }
      if (before) nav.append(button('Newest resources', () => load(), 'quiet'));
      if (page.next_before !== null) nav.append(button('Older resources', () => load(page.next_before!), 'quiet'));
    };
    modal.append(button('New resource', () => edit(), 'primary'), list, nav); await load();
  }
  private async variant(note: Note, index: number) {
    const modal = dialog('Review source variant', true), variant = note.variants[index];
    const drafts = await api<SourceDraftState[]>(`/projects/${this.host.projectId}/source-drafts`);
    const existing = drafts.find(d => d.state === 'editing' && [d.parent_source_edition_id, d.working_source_edition_id].includes(this.host.sourceId));
    modal.append(el('h3', '', 'Original reading'), el('blockquote', 'tibetan', note.anchor_text), el('h3', '', variant.witness + ' · ' + variant.locator), el('blockquote', 'tibetan', variant.reading),
      el('p', 'muted', existing ? 'This adds the exact variant to the existing source draft. Conflicting passage edits will be rejected.' : 'This creates a derived source draft. Original source and accepted translations remain unchanged.'),
      button('Create reviewed variant draft', async () => {
        const draft = await api<SourceDraftState>(`/projects/${this.host.projectId}/annotations/${note.annotation_id}/variant-draft`, 'POST', {
          operation_id: operation(), client_id: clientId, expected_annotation_revision: note.entity_version,
          source_edition_id: this.host.sourceId, variant_index: index,
          expected_source_draft_id: existing?.source_draft_id ?? null, expected_source_draft_revision: existing?.entity_version ?? 0});
        modal.close(); await this.host.openDraft(draft, note.segment_id ?? undefined);
      }, 'primary'));
  }
}
