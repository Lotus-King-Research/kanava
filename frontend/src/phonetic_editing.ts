import {api, button, clientId, dialog, el, field, input, operation, report} from './client';
import {readText} from './text';
import type {Phonetic} from './types';
interface Draft {draft_id: string; base_revision: number; text: string; reason: string; state: string; entity_version: number; client_id: string; text_version_id: string}
interface State {current: Phonetic | null; draft: Draft | null; version: number; recoverable: {id: string; version: number; client_id: string; base_revision: number}[]; next_before: number | null; candidate_next_before: number | null; candidates: (Phonetic & {candidate_id: string})[]}
interface EditValue {text: string; reason: string}
interface Attempt extends EditValue {operation_id: string; client_id: string; text_version_id: string; expected_version: number; base_revision: number}
const sessions = new Map<string, PhoneticSession>();
export const phoneticComposing = () => [...sessions.values()].some(s => s.composing);
export const pendingPhonetics = () => [...sessions.values()].some(s => s.dirty || s.attempt || s.flight);
export async function flushPhonetics() {await Promise.all([...sessions.values()].map(s => s.flush()));}

class PhoneticSession {
  version: number; base: number; text: string; reason: string; composing = false; dirty = false;
  attempt: Attempt | null = null; flight?: Promise<void>; timer?: ReturnType<typeof setTimeout>;
  changed = () => {}; history: EditValue[]; cursor = 0; saved: EditValue;
  constructor(readonly path: string, readonly versionId: string, readonly key: string, state: State) {
    this.version = state.version; const draft = state.draft?.state === 'active' ? state.draft : null;
    this.base = draft?.base_revision ?? state.current!.revision;
    this.text = draft?.text ?? state.current!.output_text; this.reason = draft?.reason ?? '';
    this.saved = {text: this.text, reason: this.reason}; this.history = [this.saved];
  }
  retain() {
    localStorage.setItem(this.key, JSON.stringify({text: this.text, reason: this.reason, version: this.version,
      base: this.base, dirty: this.dirty, attempt: this.attempt, history: this.history, cursor: this.cursor}));
  }
  async recoverJournal() {
    const raw = localStorage.getItem(this.key); if (!raw) return;
    const local = JSON.parse(raw) as {text: string; reason: string; version: number; base: number; dirty: boolean; attempt: Attempt | null; history: EditValue[]; cursor: number};
    if (local.base === this.base && (local.version === this.version || local.attempt?.expected_version === this.version - 1)) {
      if (!local.dirty && !local.attempt && (local.text !== this.text || local.reason !== this.reason)) return;
      Object.assign(this, {text: local.text, reason: local.reason, dirty: local.dirty, attempt: local.attempt, history: local.history, cursor: local.cursor});
      if (this.attempt) this.version = this.attempt.expected_version;
      return;
    }
    await new Promise<void>((resolve, reject) => {
      const modal = dialog('Review phonetic recovery', true); let decided = false;
      modal.append(el('p', 'muted', 'The browser draft belongs to another saved base. Compare both versions before continuing. Closing keeps the recovery journal untouched.'),
        el('h3', '', 'Current saved phonetics'), el('blockquote', 'phonetics completion-prose', this.text),
        el('h3', '', 'Retained browser draft'), el('blockquote', 'phonetics completion-prose', local.text),
        button('Use recovered content as current-base draft', () => {
          localStorage.setItem(this.key + ':displaced:' + Date.now(), raw);
          this.edit({text: local.text, reason: local.reason}); decided = true; modal.close(); resolve();
        }, 'primary'),
        button('Keep current saved phonetics', () => {
          localStorage.setItem(this.key + ':displaced:' + Date.now(), raw);
          this.retain(); decided = true; modal.close(); resolve();
        }, 'quiet'));
      modal.addEventListener('close', () => {if (!decided) reject(new Error('Phonetic recovery remains pending. Its browser journal has not been changed.'));});
    });
  }

  edit(value: EditValue, record = true) {
    if (value.text === this.text && value.reason === this.reason) return;
    this.text = value.text; this.reason = value.reason; this.dirty = true;
    if (record) {this.history = this.history.slice(0, this.cursor + 1); this.history.push({...value}); this.cursor++;}
    this.retain(); this.changed(); clearTimeout(this.timer);
    if (!this.composing) this.timer = setTimeout(() => void this.flush().catch(report), 300);
  }
  move(direction: number) {
    if (this.composing) return;
    const next = this.cursor + direction; if (next < 0 || next >= this.history.length) return;
    this.cursor = next; this.edit(this.history[next], false); this.changed();
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer); if (this.composing) throw new Error('Finish phonetic composition before navigating.');
    if (this.flight) {await this.flight; if (this.dirty || this.attempt) await this.flush(); return;}
    if (!this.dirty && !this.attempt) return;
    this.flight = (async () => {
      while (this.dirty || this.attempt) {
        this.attempt ??= {operation_id: operation(), client_id: clientId, text_version_id: this.versionId,
          expected_version: this.version, base_revision: this.base, text: this.text, reason: this.reason};
        this.retain(); const sent = this.attempt;
        const saved = await api<Draft>(this.path + '/draft', 'PUT', sent);
        this.version = saved.entity_version; this.base = saved.base_revision; this.saved = {text: saved.text, reason: saved.reason};
        this.attempt = null; this.dirty = this.text !== saved.text || this.reason !== saved.reason; this.retain(); this.changed();
      }
    })();
    try {await this.flight;} finally {this.flight = undefined; this.changed();}
  }
}

export async function phoneticEditor(root: HTMLElement, libraryId: string, sourceId: string, versionId: string, segment: number, refreshed: () => Promise<void>) {
  const path = `/source-editions/${sourceId}/phonetics/${segment}`;
  const key = `kanava-phonetic:${libraryId}:${versionId}:${segment}:${clientId}`;
  const query = new URLSearchParams({text_version_id: versionId, client_id: clientId});
  const state = await api<State>(path + '/editor?' + query); if (!root.isConnected) return;
  if (!state.current) {
    root.replaceChildren(el('p', 'muted', 'KVP phonetics are not generated for this exact source passage.'), button('Generate KVP phonetics', async () => {await api(path + '/generate', 'POST', {}); await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);}, 'primary')); return;
  }
  let session = sessions.get(key);
  if (!session) {session = new PhoneticSession(path, versionId, key, state); await session.recoverJournal(); sessions.set(key, session);}
  if (!root.isConnected) return;
  const edit = session;
  const text = el('div', 'phonetics editable completion-prose', edit.text); text.contentEditable = 'plaintext-only'; text.role = 'textbox'; text.ariaMultiLine = 'true';
  const reason = input(edit.reason), status = el('p', 'phonetic-save-status muted'), actions = el('div', 'panel-actions');
  const undo = button('Undo phonetic edit', () => {edit.move(-1); text.textContent = edit.text; reason.value = edit.reason;}, 'quiet');
  const redo = button('Redo phonetic edit', () => {edit.move(1); text.textContent = edit.text; reason.value = edit.reason;}, 'quiet');
  edit.changed = () => {if (!root.isConnected) return; status.textContent = edit.flight ? 'Saving phonetic draft…' : edit.dirty || edit.attempt ? 'Phonetic draft needs saving' : 'Phonetic draft saved'; undo.disabled = edit.cursor === 0; redo.disabled = edit.cursor === edit.history.length - 1;};
  const changed = () => edit.edit({text: readText(text), reason: reason.value});
  text.oninput = () => {if (!edit.composing) changed();}; reason.oninput = changed;
  text.addEventListener('compositionstart', () => {edit.composing = true; clearTimeout(edit.timer);});
  text.addEventListener('compositionend', () => {edit.composing = false; changed();});
  text.onblur = () => {if (!edit.composing) void edit.flush().catch(report);};
  const move = (direction: number) => {edit.move(direction); text.textContent = edit.text; reason.value = edit.reason;};
  text.onkeydown = event => {if ((event.metaKey || event.ctrlKey) && ['z', 'y'].includes(event.key.toLowerCase()) && !event.isComposing) {event.preventDefault(); event.stopPropagation(); move(event.key.toLowerCase() === 'y' || event.shiftKey ? 1 : -1);}};
  text.onbeforeinput = event => {if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') {event.preventDefault(); event.stopPropagation(); move(event.inputType === 'historyUndo' ? -1 : 1);}};
  actions.append(undo, redo, button('Retry phonetic draft save', () => edit.flush(), 'quiet'), button('Accept phonetic correction', async () => {
    if (!edit.dirty && !edit.attempt && state.draft?.state !== 'active') {edit.dirty = true; edit.retain();}
    await edit.flush();
    const result = await api<{revision: Phonetic; draft: Draft}>(path + '/draft/accept', 'POST', {operation_id: operation(), text_version_id: versionId, client_id: clientId, expected_version: edit.version});
    edit.version = result.draft.entity_version; edit.base = result.revision.revision; edit.dirty = false; edit.attempt = null; edit.retain();
    await refreshed(); if (root.isConnected) await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
  }, 'primary'));
  root.replaceChildren(el('p', 'muted', `KVP revision ${state.current.revision} · ${state.current.origin}. Editing saves a draft; acceptance appends an immutable phonetic correction, never a translation Ready mark.`),
    field('Phonetic text', text), field('Reason for phonetic correction', reason), status, actions);
  if (edit.base !== state.current.revision) root.append(el('p', 'finding', 'This draft is based on an earlier phonetic revision. Compare and recover it against the current revision before acceptance.'));
  root.append(button('Compare retained phonetic drafts', async () => {
    await edit.flush(); const modal = dialog('Phonetic draft recovery', true), list = el('div'), nav = el('div'); modal.append(list, nav);
    const load = async (before = 0) => {
      const current = await api<State>(path + '/editor?' + query + '&before=' + before); list.replaceChildren(); nav.replaceChildren();
      for (const item of current.recoverable) list.append(button(`Draft based on revision ${item.base_revision} · ${item.client_id === clientId ? 'this browser' : 'another browser'}`, async () => {
        const draft = await api<Draft>('/phonetic-drafts/' + item.id), compare = dialog('Review phonetic recovery', true);
        compare.append(el('h3', '', 'Current saved phonetics'), el('blockquote', 'phonetics', current.current!.output_text), el('h3', '', 'Retained draft'), el('blockquote', 'phonetics', draft.text),
          button('Recover against this saved revision', async () => {
            const saved = await api<Draft>(path + '/draft/recover', 'POST', {operation_id: operation(), client_id: clientId, text_version_id: versionId, expected_version: edit.version,
              expected_head_revision: current.current!.revision, recovery_draft_id: item.id, expected_recovery_version: item.version});
            sessions.delete(key); localStorage.removeItem(key); compare.close(); modal.close(); void saved;
            if (root.isConnected) await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
          }, 'primary'));
      }, 'quiet'));
      if (before) nav.append(button('Newest drafts', () => load(), 'quiet'));
      if (current.next_before !== null) nav.append(button('Older drafts', () => load(current.next_before!), 'quiet'));
    }; await load();
  }, 'quiet'), button('KVP name and phrase exceptions', () => exceptions(sourceId, versionId), 'quiet'), button('Generate engine comparison', async () => {
    await edit.flush(); await api(path + '/generate', 'POST', {}); await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
  }, 'quiet'));
  const renderCandidate = (candidate: State['candidates'][number]) => {
    const card = el('section', 'completion-card'); card.append(el('p', 'muted', `Engine candidate revision ${candidate.revision} · ${candidate.unresolved_token_ids.length} unresolved tokens`), el('p', 'phonetics', candidate.output_text),
      button('Compare phonetic candidate', () => {
        const modal = dialog('Review engine phonetic candidate', true), why = input('Explicitly adopt the reviewed engine rendering.');
        modal.append(el('h3', '', 'Current saved phonetics'), el('blockquote', 'phonetics', state.current!.output_text), el('h3', '', 'Engine proposal'), el('blockquote', 'phonetics', candidate.output_text), field('Reason for candidate adoption', why),
          button('Accept reviewed phonetic candidate', async () => {await edit.flush(); await api(path + '/candidates/accept', 'POST', {operation_id: operation(), text_version_id: versionId, expected_revision: state.current!.revision, candidate_id: candidate.candidate_id, reason: why.value}); modal.close(); await refreshed(); if (root.isConnected) await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);}, 'primary'));
      }, 'quiet')); return card;
  };
  const candidateList = el('div'), candidateNav = el('div', 'panel-actions'); root.append(candidateList, candidateNav);
  const candidatePage = (page: State, before = 0) => {
    candidateList.replaceChildren(...page.candidates.map(renderCandidate)); candidateNav.replaceChildren();
    const load = async (cursor: number) => {const next = await api<State>(path + '/editor?' + query + '&candidate_before=' + cursor); if (root.isConnected) candidatePage(next, cursor);};
    if (before) candidateNav.append(button('Newest engine candidates', () => load(0), 'quiet'));
    if (page.candidate_next_before !== null) candidateNav.append(button('Older engine candidates', () => load(page.candidate_next_before!), 'quiet'));
  };
  candidatePage(state);
  edit.changed();
}

async function exceptions(sourceId: string, versionId: string) {
  const result = await api<{entries: {entry_id: string; source: string; phonetic: string}[]; version: number}>(`/source-editions/${sourceId}/phonetic-exceptions?text_version_id=${encodeURIComponent(versionId)}`);
  const modal = dialog('KVP source exceptions', true), list = el('div'), entries = structuredClone(result.entries);
  const render = () => {list.replaceChildren(); for (const [index, entry] of entries.entries()) {
    const row = el('section', 'completion-card'), source = input(entry.source), phonetic = input(entry.phonetic); source.oninput = () => {entry.source = source.value;}; phonetic.oninput = () => {entry.phonetic = phonetic.value;};
    row.append(field('Exact Tibetan word or phrase', source), field('Preferred KVP rendering', phonetic), button('Remove exception', () => {entries.splice(index, 1); render();}, 'quiet')); list.append(row);
  }};
  modal.append(el('p', 'muted', 'These exceptions apply to this source edition. They never change source characters or silently replace saved human phonetics. Generate and review a new engine comparison afterwards.'), list,
    button('Add phonetic exception', () => {entries.push({entry_id: operation(), source: '', phonetic: ''}); render();}, 'quiet'),
    button('Save source phonetic exceptions', async () => {await api(`/source-editions/${sourceId}/phonetic-exceptions`, 'PUT', {operation_id: operation(), text_version_id: versionId, expected_version: result.version, entries}); modal.close();}, 'primary'));
  render();
}
