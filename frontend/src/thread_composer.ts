import {recoveryStorage} from './account';
import {api, ApiError, button, clientId, dialog, el, operation, select} from './client';
import {bindFormRecovery, settleFormRecovery} from './form_recovery';
import type {Note, NoteInput} from './editorial';
import {iconButton} from './navigation_icons';
import {
  clock,
  dropRecording,
  keepRecording,
  keptRecording,
  MAX_VOICE_MS,
  type Recording,
  type VoiceClip,
  VoiceRecorder,
  uploadVoice,
  voicePlayer,
  voiceSupported
} from './voice_notes';

export interface SourceNoteAnchor {
  start: number;
  end: number;
  text: string;
}
/** The words a new passage note is about, as selected (note_contracts.PassageNoteAnchor). */
export interface NoteAnchor {
  side: 'source' | 'target';
  start: number;
  end: number;
  text: string;
  revision: number | null;
  draft_sequence: number | null;
}
export interface ComposeHost {
  sourceAnchor?: SourceNoteAnchor;
  projectId: string;
  editionId: string;
  libraryId: string;
  segmentId: number | null;
  prepare?: () => Promise<void>;
  posted: () => Promise<void>;
  /** A research reference or Pedurma apparatus continues in the note's details, which hold its citation or readings. */
  details?: (type: NoteInput['type'], body: string) => Promise<void>;
  /** A note about one of the passage's points (passage_points.py). Its thread's verbs say whom it is for, so the field
   * has no recipient of its own; the translator, asked with nothing written, is asked the point itself. */
  point?: {id: string; anchor: NoteAnchor | null; question: () => string};
  /** The field's words, where it does more than one thing. */
  placeholder?: string;
  /** A voice note can be recorded here (voice_notes.ts): a new note or a reply, for people. */
  voice?: boolean;
}
const composingInputs = new Set<HTMLElement>();
export function threadComposing() {
  return composingInputs.size > 0;
}
export async function flushThreadInput() {
  while (composingInputs.size)
    await new Promise<void>(resolve => {
      const node = composingInputs.keys().next().value!;
      node.addEventListener('compositionend', () => resolve(), {once: true});
    });
}
type Role = 'reviewer' | 'translator' | 'unassigned';
interface Attempt {
  op: string;
  id: string;
  body: string;
  assigned: Role;
  revision: number;
  anchor?: NoteAnchor | null;
  /** The recording, once uploaded: sending again names the same one. */
  voice?: VoiceClip;
}
interface Journal {
  body: string;
  assigned: Role;
  attempt?: Attempt;
  baseRevision?: number;
  baseBody?: string;
  anchor?: NoteAnchor | null;
}
/** The words a selection quotes, shortened for a line. */
const quote = (text: string) => {
  const chars = Array.from(text.trim());
  return chars.length > 48 ? chars.slice(0, 47).join('') + '…' : chars.join('');
};

/** The one composer, for a new note, a reply and an edit, in a passage's Review tab and in Notes. It is one quiet line
 * until you write in it. A new note says whom it is for (no one, or the translator) and, when it began from a selection,
 * the words it is about; both go back to their defaults once it is posted. Submitted messages and newer typing never
 * share a mutable request object, and a note whose answer was lost is sent again with the same operation. */
export class ThreadComposer {
  readonly root = el('section', 'thread-composer');
  readonly text = el('textarea', 'thread-input');
  private status = el('span', 'thread-compose-status');
  private hint = el('p', 'thread-assignment-hint');
  private anchorLine = el('p', 'thread-anchor');
  /** + Reference and + Apparatus, which go on to a note's details. */
  private kinds: HTMLButtonElement[] = [];
  private assigned: Role = 'reviewer';
  private initial: Role = 'reviewer';
  private attempt?: Attempt;
  private anchor: NoteAnchor | null = null;
  private busy = false;
  private composing = false;
  private available = true;
  private to = select(
    [
      {value: 'reviewer', label: 'No one'},
      {value: 'translator', label: 'The translator'}
    ],
    'reviewer'
  );
  private keys = el('kbd', 'conversation-keys', '⌘↵');
  private send: HTMLButtonElement;
  private editBase = 0;
  private editOriginal = '';
  private conflict = button('Compare', () => this.compare(), 'conv-link');
  /** The field and, on its right, the microphone; a recording made here sits at its top until it is sent. */
  private field = el('div', 'thread-field');
  private mic: HTMLButtonElement | null = null;
  private recorder: VoiceRecorder | null = null;
  private recordingRow = el('div', 'voice-recording');
  private clipRow = el('div', 'voice-draft');
  private recording: Recording | null = null;
  private preview: string | null = null;
  private voiceable = false;
  private voiceAllowed = false;
  private voiceHint = el('p', 'thread-assignment-hint');
  private placeholder = '';
  readonly key: string;
  constructor(
    private host: ComposeHost,
    private parent?: Note,
    private edit?: Note
  ) {
    const root = !parent && !edit;
    this.send = button(
      edit ? 'Update note' : parent ? 'Reply' : 'Add note',
      async () => {
        await this.submit();
      },
      'conversation-send'
    );
    this.key = `kanava-thread:${host.libraryId}:${clientId}:${host.projectId}:${host.editionId}:${host.segmentId ?? 'project'}:${edit?.annotation_id ?? 'new:' + (parent?.annotation_id ?? (host.point ? 'point:' + host.point.id : 'root'))}`;
    if (host.sourceAnchor) this.key += ':' + host.sourceAnchor.start + ':' + host.sourceAnchor.end;
    this.root.dataset.variant = 'conversation';
    this.text.rows = 1;
    this.text.setAttribute(
      'aria-label',
      edit ? 'Edit note' : parent ? 'Reply to this note' : host.point ? 'Answer this point' : 'New note'
    );
    this.text.placeholder = this.placeholder =
      host.placeholder ??
      (edit
        ? edit.voice
          ? 'Add a line (optional)…'
          : ''
        : parent
          ? 'Reply…'
          : host.segmentId === null && !host.sourceAnchor
            ? 'New note on the whole project…'
            : 'New note…');
    // Every new note asks no one until you choose the translator; replies and edits keep the note's own.
    this.initial = edit ? (edit.assigned_to ?? 'reviewer') : 'reviewer';
    this.text.value = edit?.body ?? '';
    this.assigned = this.initial;
    this.editBase = edit?.entity_version ?? 0;
    this.editOriginal = edit?.body ?? '';
    try {
      const saved = JSON.parse(recoveryStorage.getItem(this.key) ?? 'null') as Journal | null;
      if (saved) {
        this.text.value = saved.body;
        this.assigned = saved.assigned === 'unassigned' && root ? 'reviewer' : saved.assigned;
        this.attempt = saved.attempt;
        this.editBase = saved.baseRevision ?? this.editBase;
        this.editOriginal = saved.baseBody ?? this.editOriginal;
        this.anchor = root ? (saved.anchor ?? null) : null;
      }
    } catch {
      this.status.textContent = 'The local recovery copy could not be read.';
    }
    const rail = el('div', 'thread-compose-rail');
    // Whom a new note is for. Source commentary in a Golden Edition is editorial only.
    if (root && !host.sourceAnchor && !host.point) {
      const to = el('label', 'conversation-to');
      to.append('To ', this.to);
      this.to.setAttribute('aria-label', 'Send to');
      this.to.onchange = () => {
        this.assigned = this.to.value as Role;
        this.retain();
        this.sync();
      };
      rail.append(to);
    }
    // A research reference or a Pedurma apparatus goes on to its details, with what was typed so far.
    if (root && !host.sourceAnchor && !host.point && host.details) {
      for (const [type, label, name] of [
        ['research', '+ Reference', 'Add a research reference'],
        ['pedurma', '+ Apparatus', 'Add a Pedurma apparatus']
      ] as const) {
        const kind = button(label, () => this.details(type), 'conv-link thread-kind');
        kind.setAttribute('aria-label', name);
        rail.append(kind);
        this.kinds.push(kind);
      }
    }
    this.conflict.hidden = true;
    rail.append(this.conflict, this.keys, this.send);
    // A point's field is sent by its thread's verbs (Reply is also ⌘↵).
    if (host.point) this.keys.hidden = this.send.hidden = true;
    this.status.role = 'status';
    this.anchorLine.hidden = true;
    this.field.append(this.clipRow, this.text);
    // A voice note, where people talk: never an edit, a point's answer or Golden Edition commentary.
    this.voiceable = !edit && !host.point && !host.sourceAnchor && voiceSupported();
    if (this.voiceable) {
      this.mic = iconButton('mic', 'Record a voice note', () => this.record());
      this.mic.classList.add('thread-mic');
      this.field.append(this.mic);
      this.setVoice(host.voice ?? false);
      void keptRecording(this.key).then(kept => {
        if (kept && !this.recording && !this.recorder) {
          this.hold(kept);
          if (!this.attempt) this.status.textContent = 'Recovered unsent recording';
        }
      });
    }
    this.recordingRow.hidden = this.clipRow.hidden = this.voiceHint.hidden = true;
    this.voiceHint.textContent =
      'Voice notes are for people: the translator can’t listen, so it isn’t offered under To.';
    this.root.append(
      this.anchorLine,
      this.recordingRow,
      this.field,
      rail,
      this.status,
      this.hint,
      this.voiceHint
    );
    this.root.addEventListener('focusin', () => this.sync());
    this.root.addEventListener('focusout', () => requestAnimationFrame(() => this.sync()));
    this.text.addEventListener('compositionstart', () => {
      this.composing = true;
      composingInputs.add(this.text);
      this.sync();
    });
    this.text.addEventListener('compositionend', () => {
      this.composing = false;
      composingInputs.delete(this.text);
      this.retain();
      this.sync();
    });
    this.text.addEventListener('input', event => {
      if (!(event as InputEvent).isComposing && !this.composing) {
        if (this.status.textContent !== 'Draft kept on this device')
          this.status.textContent = 'Draft kept on this device';
        this.retain();
      }
      this.sync();
    });
    this.root.addEventListener('keydown', event => {
      if (event.key === 'Escape' && this.recorder) {
        event.preventDefault();
        event.stopPropagation();
        this.cancelRecording();
        return;
      }
      if (
        event.key === 'Enter' &&
        (event.ctrlKey || event.metaKey) &&
        !event.altKey &&
        !event.repeat &&
        !event.isComposing &&
        !this.composing
      ) {
        event.preventDefault();
        event.stopPropagation();
        void this.submit();
      }
    });
    bindFormRecovery<Journal>(this.root, this.key, ({value, message, saved}) => {
      if (!this.composing && this.text.value !== value.body) this.text.value = value.body;
      this.assigned = value.assigned;
      this.attempt = value.attempt;
      this.editBase = value.baseRevision ?? this.editBase;
      this.editOriginal = value.baseBody ?? this.editOriginal;
      if (root) this.anchor = value.anchor ?? null;
      const post = saved as Note | undefined;
      if (this.edit && post) this.edit = post;
      this.status.textContent =
        post && this.text.value && (this.edit ? this.text.value !== post.body : true)
          ? 'Sent · newer typing kept'
          : message;
      this.conflict.hidden = !(this.edit && !post && message.startsWith('Note changed elsewhere'));
      this.sync();
      if (this.edit && post && !this.composing && this.text.value === post.body) {
        recoveryStorage.removeItem(this.key);
        this.root.dispatchEvent(new CustomEvent('thread:edited', {detail: post}));
      }
    });
    this.sync();
    if (this.attempt) this.status.textContent = 'Note unconfirmed · send again to reconcile';
    else if (this.text.value && !edit) this.status.textContent = 'Recovered unsent draft';
  }
  /** The words a new note is about, from a selection in the passage; null writes about the whole passage. */
  setAnchor(anchor: NoteAnchor | null) {
    if (this.parent || this.edit || this.host.sourceAnchor) return;
    this.anchor = anchor;
    this.retain();
    this.sync();
  }
  /** Whether a voice note can be left here now: a thread with the translator is written. */
  setVoice(allowed: boolean) {
    this.voiceAllowed = this.voiceable && allowed;
    if (!this.voiceAllowed && this.recorder) this.cancelRecording();
    this.sync();
  }
  private async record() {
    if (!this.voiceAllowed || !this.available || this.busy || this.attempt || this.recorder || this.recording)
      return;
    const dot = el('span', 'voice-dot'),
      time = el('span', 'voice-time', '0:00'),
      levels = el('div', 'voice-levels'),
      stop = button('Stop', () => this.stopRecording(), 'voice-stop'),
      box = el('div', 'voice-recording-box'),
      foot = el('div', 'voice-recording-foot');
    levels.setAttribute('aria-hidden', 'true');
    stop.prepend(el('span', 'voice-stop-mark'));
    stop.setAttribute('aria-label', 'Stop recording');
    box.append(dot, time, levels, stop);
    foot.append(
      button('Cancel', () => this.cancelRecording(), 'conv-link'),
      el('kbd', 'conversation-keys voice-esc', 'Esc'),
      el('span', 'voice-limit', `Up to ${clock(MAX_VOICE_MS)}`)
    );
    const recorder = new VoiceRecorder(
      (level, elapsed) => {
        // A field taken away mid-recording (another passage, another place) lets the microphone go.
        if (!this.root.isConnected) return this.cancelRecording();
        time.textContent = clock(elapsed);
        const bar = el('span', 'voice-bar');
        bar.style.blockSize = `${Math.max(12, Math.round(level * 100))}%`;
        levels.append(bar);
        while (levels.childElementCount > 36) levels.firstElementChild!.remove();
      },
      () => void this.stopRecording()
    );
    this.recorder = recorder;
    this.status.textContent = '';
    try {
      await recorder.start();
    } catch (error) {
      recorder.cancel();
      this.recorder = null;
      this.status.textContent =
        (error as DOMException).name === 'NotAllowedError'
          ? 'Kanava may not use the microphone. Allow it in the browser’s settings for this site.'
          : 'No microphone could be used.';
      this.sync();
      return;
    }
    if (this.recorder !== recorder) return;
    this.recordingRow.replaceChildren(box, foot);
    this.status.textContent = 'Recording';
    this.sync();
    stop.focus({preventScroll: true});
  }
  private async stopRecording() {
    const recorder = this.recorder;
    if (!recorder) return;
    this.recorder = null;
    const recording = await recorder.stop();
    if (!recording) {
      this.status.textContent = 'Nothing was recorded.';
      this.sync();
      this.mic?.focus({preventScroll: true});
      return;
    }
    this.hold(recording);
    this.status.textContent = (await keepRecording(this.key, recording))
      ? 'Recording kept on this device until you send it.'
      : 'Recording not kept on this device · send it before you leave.';
    this.text.focus({preventScroll: true});
  }
  private cancelRecording() {
    this.recorder?.cancel();
    this.recorder = null;
    this.status.textContent = '';
    this.sync();
    this.mic?.focus({preventScroll: true});
  }
  /** A recording to send, at the top of the field: listen to it, or discard it. */
  private hold(recording: Recording) {
    this.recording = recording;
    if (!this.parent) this.assigned = 'reviewer';
    const discard = iconButton('close', 'Discard the recording', () => this.discard());
    discard.classList.add('voice-discard');
    const player = voicePlayer(
      recording,
      () => (this.preview ??= URL.createObjectURL(recording.blob)),
      'your recording'
    );
    player.append(discard);
    this.clipRow.replaceChildren(player);
    this.text.placeholder = 'Add a line (optional)…';
    this.retain();
    this.sync();
  }
  private discard() {
    if (this.busy || this.attempt) return;
    this.release();
    this.status.textContent = '';
    this.sync();
    this.mic?.focus({preventScroll: true});
  }
  /** Lets the recording go, sent or discarded. */
  private release() {
    this.recording = null;
    if (this.preview) URL.revokeObjectURL(this.preview);
    this.preview = null;
    this.clipRow.replaceChildren();
    this.text.placeholder = this.placeholder;
    void dropRecording(this.key);
  }
  private async details(type: NoteInput['type']) {
    // An unconfirmed note keeps its field and recovery copy until sending again reconciles it (#393).
    if (!this.host.details || this.busy || this.attempt) return;
    const body = this.text.value;
    this.text.value = '';
    this.anchor = null;
    this.assigned = this.initial;
    recoveryStorage.removeItem(this.key);
    this.status.textContent = '';
    this.sync();
    await this.host.details(type, body);
  }
  private retain() {
    try {
      if (
        this.text.value ||
        this.attempt ||
        (!this.parent && !this.edit && (this.assigned !== this.initial || this.anchor))
      )
        recoveryStorage.setItem(
          this.key,
          JSON.stringify({
            body: this.text.value,
            assigned: this.assigned,
            attempt: this.attempt,
            baseRevision: this.editBase,
            baseBody: this.editOriginal,
            anchor: this.anchor
          })
        );
      else recoveryStorage.removeItem(this.key);
    } catch {
      this.status.textContent = 'Local recovery unavailable · keep this pane open';
    }
  }
  /** Something to send: words, a recording, or a voice note's line changed (it may be cleared). */
  private get sendable() {
    return (
      !!this.text.value.trim() ||
      !!this.recording ||
      (!!this.edit?.voice && this.text.value.trim() !== this.editOriginal.trim())
    );
  }
  private sync() {
    const voice = !!this.recording || !!this.attempt?.voice;
    this.send.disabled =
      !this.available || this.busy || this.composing || !!this.recorder || (!this.sendable && !this.attempt);
    this.send.setAttribute('aria-busy', String(this.busy));
    for (const kind of this.kinds) kind.disabled = !this.available || this.busy || !!this.attempt || voice;
    if (this.mic) {
      this.mic.hidden = !this.voiceAllowed || voice;
      this.mic.disabled = !this.available || this.busy || !!this.attempt;
    }
    this.root.toggleAttribute('data-recording', !!this.recorder);
    this.field.toggleAttribute('data-voice', voice);
    this.recordingRow.hidden = !this.recorder;
    this.field.hidden = !!this.recorder;
    this.clipRow.hidden = !voice;
    // A voice note goes to people: the translator is not offered under To while one is held.
    const translator = this.to.querySelector<HTMLOptionElement>('option[value=translator]');
    if (translator) translator.hidden = translator.disabled = voice;
    if (voice && this.assigned === 'translator') this.assigned = 'reviewer';
    this.voiceHint.hidden = !voice || !!this.parent;
    if (this.to.value !== this.assigned && (this.assigned === 'reviewer' || this.assigned === 'translator'))
      this.to.value = this.assigned;
    const toTranslator = !this.parent && !this.edit && this.assigned === 'translator';
    this.hint.hidden = !toTranslator;
    this.hint.textContent =
      this.host.segmentId === null
        ? 'The translator replies here.'
        : 'The translator replies here, and any change it makes is saved as a draft.';
    // The words a selection quoted, with a way back to the whole passage.
    this.anchorLine.hidden = !this.anchor;
    // The same words on the other side are another anchor, quoted and tagged for their language (#393).
    const anchored = this.anchor ? `${this.anchor.side}:${this.anchor.text}` : '';
    if (this.anchor && this.anchorLine.dataset.words !== anchored) {
      const words = el(
        'span',
        this.anchor.side === 'source' ? 'thread-anchor-words conv-bo' : 'thread-anchor-words',
        this.anchor.side === 'source' ? quote(this.anchor.text) : `“${quote(this.anchor.text)}”`
      );
      if (this.anchor.side === 'source') words.lang = 'bo';
      const drop = button(
        '×',
        () => {
          this.setAnchor(null);
          this.focus();
        },
        'conv-link thread-anchor-drop'
      );
      drop.setAttribute('aria-label', 'Write about the whole passage instead');
      this.anchorLine.replaceChildren('On ', words, ' ', drop);
      this.anchorLine.dataset.words = anchored;
    } else if (!this.anchor) delete this.anchorLine.dataset.words;
    // The field opens while you write in it, and stays open while it holds words, a choice or an unconfirmed note.
    this.root.toggleAttribute(
      'data-open',
      this.root.contains(document.activeElement) ||
        !!this.text.value ||
        !!this.recording ||
        !!this.recorder ||
        !!this.attempt ||
        !!this.edit ||
        !!this.anchor ||
        this.assigned !== this.initial ||
        (!!this.status.textContent && this.status.textContent !== 'Sent')
    );
  }
  setAvailable(value: boolean) {
    this.available = value;
    this.text.disabled = !value;
    this.sync();
  }
  focus() {
    this.text.focus({preventScroll: true});
  }
  /** What is written, unsent: the reason when a point's wording is kept. */
  get written() {
    return this.attempt ? '' : this.text.value.trim();
  }
  /** Empties the field after its words were used another way (a kept point's reason). */
  clear() {
    if (this.attempt || this.busy) return;
    this.text.value = '';
    recoveryStorage.removeItem(this.key);
    this.status.textContent = '';
    this.sync();
  }
  /** A point's verbs: Ask the translator sends to the translator, Reply to no one. Reply with nothing written goes to
   * the field instead. */
  async submitTo(role: 'reviewer' | 'translator') {
    if (!this.host.point || this.busy) return false;
    if (!this.attempt) this.assigned = role;
    if (!this.text.value.trim() && !this.attempt && role !== 'translator') {
      this.focus();
      return false;
    }
    return this.submit(role === 'translator' ? this.host.point.question() : undefined);
  }
  async submit(fallback?: string) {
    if (!this.available || this.busy || this.composing || this.recorder) return false;
    if (!this.sendable && !this.attempt && !fallback) return false;
    const root = !this.parent && !this.edit;
    let voice: VoiceClip | undefined;
    const recording = this.attempt ? null : this.recording;
    if (recording) {
      // The recording goes first; the note then names it, and sending again names the same one.
      this.busy = true;
      this.status.textContent = 'Sending…';
      this.sync();
      try {
        const stored = await uploadVoice(this.host.projectId, recording.blob);
        voice = {ref: stored.voice_ref, duration_ms: recording.duration_ms, peaks: recording.peaks};
      } catch (error) {
        this.status.textContent =
          error instanceof ApiError
            ? error.message
            : 'Recording not sent · kept on this device. Send again to retry.';
        return false;
      } finally {
        this.busy = false;
        this.sync();
      }
    }
    this.attempt ??= {
      op: operation(),
      id: this.edit?.annotation_id ?? operation(),
      body: this.text.value.trim() || !fallback ? this.text.value : fallback,
      assigned: voice ? 'reviewer' : this.assigned,
      revision: this.editBase,
      anchor: root ? (this.anchor ?? this.host.point?.anchor ?? null) : null,
      ...(voice ? {voice} : {})
    };
    const sent = this.attempt;
    this.busy = true;
    this.retain();
    this.status.textContent = 'Sending…';
    this.sync();
    try {
      await this.host.prepare?.();
      let saved: Note;
      const path = `/projects/${this.host.projectId}/threads`;
      if (this.edit)
        saved = await api<Note>(path + '/' + sent.id, 'PATCH', {
          operation_id: sent.op,
          edition_id: this.host.editionId,
          expected_revision: sent.revision,
          body: sent.body
        });
      else
        saved = await api<Note>(path, 'POST', {
          operation_id: sent.op,
          note_id: sent.id,
          edition_id: this.host.editionId,
          segment_id: this.host.segmentId,
          parent_id: this.parent?.annotation_id ?? null,
          body: sent.body,
          ...(sent.voice ? {voice: sent.voice} : {}),
          assigned_to: sent.assigned,
          ...(root && this.host.sourceAnchor ? {source_anchor: this.host.sourceAnchor} : {}),
          ...(root && sent.anchor && this.host.segmentId !== null ? {anchor: sent.anchor} : {}),
          ...(root && this.host.point ? {point_id: this.host.point.id} : {})
        });
      settleFormRecovery<Journal>(
        this.key,
        j => j.attempt?.op === sent.op,
        j => {
          const next = structuredClone(j);
          delete next.attempt;
          if (this.edit) {
            next.baseRevision = saved.entity_version;
            next.baseBody = saved.body;
          }
          // Sent: whom it was for and the words it was about go back to their defaults with the field.
          else if (next.body === sent.body) {
            next.body = '';
            next.assigned = this.initial;
            next.anchor = null;
          }
          return next;
        },
        'Sent',
        saved
      );
      if (sent.voice) this.release();
      document.dispatchEvent(new Event('kanava:notes-changed'));
      await this.host.posted();
      if (!this.text.value && !this.edit && this.root.isConnected) this.focus();
      return true;
    } catch (error) {
      this.conflict.hidden = !(this.edit && error instanceof ApiError && error.status === 409);
      const anchorLost =
        error instanceof ApiError &&
        ['ANNOTATION_ANCHOR_UNRESOLVED', 'DRAFT_CONFLICT'].includes(error.code ?? '') &&
        !!sent.anchor;
      const message = anchorLost
        ? 'The selected words changed. Select them again, or write about the whole passage.'
        : error instanceof ApiError && error.status === 409 && error.code !== 'POINT_SUPERSEDED'
          ? 'Note changed elsewhere. Reopen to compare with the local draft.'
          : error instanceof ApiError
            ? error.message
            : 'Note unconfirmed · local draft retained. Send again to retry.';
      if (
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500 &&
        ![408, 429].includes(error.status)
      )
        settleFormRecovery<Journal>(
          this.key,
          j => j.attempt?.op === sent.op,
          j => {
            const next = structuredClone(j);
            delete next.attempt;
            return next;
          },
          message
        );
      this.status.textContent = message;
      return false;
    } finally {
      this.busy = false;
      this.sync();
    }
  }
  private async compare() {
    if (!this.edit || this.busy) return;
    const current = await api<Note>(
      `/projects/${this.host.projectId}/editorial/notes/${this.edit.annotation_id}`
    );
    if (!this.root.isConnected) return;
    const modal = dialog('Compare note changes', true);
    modal.append(
      el('h3', '', 'Saved note'),
      el('p', 'thread-prose', current.body),
      el('h3', '', 'Recovered draft'),
      el('p', 'thread-prose', this.text.value),
      button(
        'Use saved note',
        () => {
          this.edit = current;
          this.editBase = current.entity_version;
          this.editOriginal = current.body;
          this.text.value = current.body;
          this.attempt = undefined;
          recoveryStorage.removeItem(this.key);
          this.conflict.hidden = true;
          modal.close();
          this.root.dispatchEvent(new CustomEvent('thread:edited', {detail: current}));
        },
        'quiet'
      ),
      button(
        'Keep recovered draft',
        async () => {
          this.edit = current;
          this.editBase = current.entity_version;
          this.editOriginal = current.body;
          this.attempt = undefined;
          this.retain();
          modal.close();
          await this.submit();
        },
        'primary'
      )
    );
  }
}
