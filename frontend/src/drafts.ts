import {api, clientId, operation, report} from './client';
import {extractMarks, readText, renderText} from './text';
import type {Draft, Pair, Row} from './types';

interface Pending { key: string; editionId: string; segmentId: number; text: string; baseRevision: number; sequence: number; savedAt: number }
const openDb = new Promise<IDBDatabase>((resolve, reject) => {
  const request = indexedDB.open('kanava-drafts', 1);
  request.onupgradeneeded = () => request.result.createObjectStore('pending', {keyPath: 'key'});
  request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
});
async function persist(value: Pending | string) {
  const db = await openDb; await new Promise<void>((resolve, reject) => { const tx = db.transaction('pending', 'readwrite'); if (typeof value === 'string') tx.objectStore('pending').delete(value); else tx.objectStore('pending').put(value); tx.oncomplete = () => resolve(); tx.onerror = () => reject(tx.error); });
}
export async function pendingDrafts(): Promise<Pending[]> {
  const db = await openDb; return new Promise((resolve, reject) => { const request = db.transaction('pending').objectStore('pending').getAll(); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error); });
}
export class DraftSession {
  sequence: number; revision: number; draft: Draft | null; head: Pair | null; composing = false; dirty = false; conflicted = false;
  private timer?: number; private flight: Promise<void> | null = null; private generation = 0;
  constructor(public editionId: string, public row: Row, public node: HTMLElement, private status: HTMLElement, private onSaved: (draft: Draft) => void) {
    this.draft = row.draft; this.head = row.head; this.sequence = row.draft?.sequence ?? 0; this.revision = row.head?.revision ?? 0;
    renderText(node, row.draft?.text ?? row.head?.target_text ?? '', row.draft?.marks ?? row.marks ?? []);
    node.addEventListener('compositionstart', () => { this.composing = true; clearTimeout(this.timer); });
    node.addEventListener('compositionend', () => { this.composing = false; this.changed(); });
    node.addEventListener('input', () => { if (!this.composing) this.changed(); });
    node.addEventListener('beforeinput', event => {
      if (event.inputType === 'insertParagraph' && !this.composing) { event.preventDefault(); document.execCommand('insertLineBreak'); }
    });
    node.addEventListener('paste', event => { event.preventDefault(); document.execCommand('insertText', false, event.clipboardData?.getData('text/plain') ?? ''); });
    node.addEventListener('blur', () => { if (!this.composing) void this.flush().catch(report); });
  }
  private get key() { return `${this.editionId}:${this.row.segment.segment_id}`; }
  changed() {
    this.dirty = true; this.generation++; this.status.textContent = 'Saving…';
    void persist({key: this.key, editionId: this.editionId, segmentId: this.row.segment.segment_id, text: readText(this.node), sequence: this.sequence, baseRevision: this.revision, savedAt: Date.now()}).catch(report);
    clearTimeout(this.timer); this.timer = window.setTimeout(() => void this.flush().catch(report), 500);
  }
  async flush(): Promise<void> {
    clearTimeout(this.timer); if (this.composing || this.conflicted) return;
    if (this.flight) { await this.flight; if (this.dirty) await this.flush(); return; }
    if (!this.dirty) return;
    const generation = this.generation; const text = readText(this.node); const op = operation();
    this.flight = (async () => {
      try {
        const draft = await api<Draft>(`/editions/${this.editionId}/segments/${this.row.segment.segment_id}/draft`, 'PUT', {
          client_id: clientId, operation_id: op, expected_sequence: this.sequence, expected_parent_revision: this.revision,
          text, source_token_snapshot_id: this.draft?.source_token_snapshot_id ?? this.head?.source_token_snapshot_id ?? null,
          alignment: null, marks: extractMarks(this.node), origin: 'human', provenance_ref: null,
        }, op);
        this.sequence = draft.sequence; this.draft = draft; this.row.draft = draft;
        if (generation === this.generation) { this.dirty = false; await persist(this.key); this.status.textContent = 'Saved · alignment needs review'; }
        this.onSaved(draft);
      } catch (error) { this.conflicted = true; this.status.textContent = 'Save conflict · local copy retained'; this.node.dispatchEvent(new Event('kanava:save-conflict')); throw error; }
      finally { this.flight = null; }
    })();
    await this.flight; if (this.dirty && !this.conflicted) await this.flush();
  }
  acceptGenerated(head: Pair) {
    if (this.dirty || this.conflicted || this.draft || this.revision !== 0 || readText(this.node) || document.activeElement === this.node) return false;
    this.head = head; this.row.head = head; this.revision = head.revision;
    renderText(this.node, head.target_text); this.status.textContent = 'Translated · awaiting review';
    return true;
  }
  rebase(state: Row) {
    this.head = state.head; this.revision = state.head?.revision ?? 0; this.draft = state.draft;
    this.sequence = state.draft?.sequence ?? 0; this.conflicted = false;
  }
  replace(draft: Draft, head?: Pair) {
    if (this.dirty || this.composing || this.conflicted) {
      this.conflicted = true; this.status.textContent = 'Incoming edit · local copy retained';
      this.node.dispatchEvent(new Event('kanava:save-conflict'));
      return false;
    }
    if (head) { this.head = head; this.revision = head.revision; }
    this.draft = draft; this.sequence = draft.sequence; this.dirty = false; this.conflicted = false;
    renderText(this.node, draft.text, draft.marks); this.status.textContent = draft.alignment_valid ? 'Saved · alignment checked' : 'Saved · alignment needs review';
    this.row.draft = draft; if (head) this.row.head = head;
    return true;
  }
}
