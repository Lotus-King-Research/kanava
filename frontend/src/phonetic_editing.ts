import {recoveryStorage} from './account';
import {autosave} from './autosave';
import {api, ApiError, button, clientId, dialog, el, field, input, operation, report} from './client';
import {readText} from './text';
import type {Phonetic} from './types';
interface Draft {
  draft_id: string;
  base_revision: number;
  text: string;
  reason: string;
  state: string;
  entity_version: number;
  client_id: string;
  text_version_id: string;
}
interface State {
  current: Phonetic | null;
  draft: Draft | null;
  version: number;
  recoverable: {id: string; version: number; client_id: string; base_revision: number}[];
  next_before: number | null;
  candidate_next_before: number | null;
  candidates: (Phonetic & {candidate_id: string})[];
}
interface EditValue {
  text: string;
  reason: string;
}
interface AcceptAttempt {
  operation_id: string;
  client_id: string;
  text_version_id: string;
  expected_version: number;
}
interface Attempt extends EditValue {
  operation_id: string;
  client_id: string;
  text_version_id: string;
  expected_version: number;
  base_revision: number;
}
const sessions = new Map<string, PhoneticSession>();
export const phoneticComposing = () => [...sessions.values()].some(s => s.composing);
export const pendingPhonetics = () =>
  [...sessions.values()].some(s => s.dirty || s.attempt || s.flight || s.headFlight || s.acceptance);
export async function flushPhonetics() {
  await Promise.all([...sessions.values()].map(s => s.flush()));
}

class PhoneticSession {
  version: number;
  base: number;
  text: string;
  reason: string;
  composing = false;
  dirty = false;
  active: boolean;
  recovery?: Promise<void>;
  headFlight?: Promise<void>;
  acceptance: AcceptAttempt | null = null;
  attempt: Attempt | null = null;
  flight?: Promise<void>;
  timer?: ReturnType<typeof setTimeout>;
  changed = () => {};
  history: EditValue[];
  cursor = 0;
  saved: EditValue;
  constructor(
    readonly path: string,
    readonly versionId: string,
    readonly key: string,
    state: State
  ) {
    this.version = state.version;
    const draft = state.draft?.state === 'active' ? state.draft : null;
    this.active = !!draft;
    this.base = draft?.base_revision ?? state.current!.revision;
    this.text = draft?.text ?? state.current!.output_text;
    this.reason = draft?.reason ?? '';
    this.saved = {text: this.text, reason: this.reason};
    this.history = [this.saved];
  }
  retain() {
    recoveryStorage.setItem(
      this.key,
      JSON.stringify({
        text: this.text,
        reason: this.reason,
        version: this.version,
        base: this.base,
        dirty: this.dirty,
        attempt: this.attempt,
        acceptance: this.acceptance,
        history: this.history,
        cursor: this.cursor
      })
    );
  }
  async recoverJournal() {
    const raw = recoveryStorage.getItem(this.key);
    if (!raw) return;
    const local = JSON.parse(raw) as {
      text: string;
      reason: string;
      version: number;
      base: number;
      dirty: boolean;
      attempt: Attempt | null;
      acceptance?: AcceptAttempt | null;
      history: EditValue[];
      cursor: number;
    };
    if (local.acceptance) {
      Object.assign(this, {
        text: local.text,
        reason: local.reason,
        dirty: local.dirty,
        attempt: local.attempt,
        acceptance: local.acceptance,
        version: local.version,
        base: local.base,
        history: local.history,
        cursor: local.cursor
      });
      await this.accept();
      return;
    }
    if (
      local.base === this.base &&
      (local.version === this.version || local.attempt?.expected_version === this.version - 1)
    ) {
      if (!local.dirty && !local.attempt && (local.text !== this.text || local.reason !== this.reason))
        return;
      Object.assign(this, {
        text: local.text,
        reason: local.reason,
        dirty: local.dirty,
        attempt: local.attempt,
        history: local.history,
        cursor: local.cursor
      });
      if (this.attempt) this.version = this.attempt.expected_version;
      return;
    }
    await new Promise<void>((resolve, reject) => {
      const modal = dialog('Review phonetic recovery', true);
      let decided = false;
      modal.append(
        el(
          'p',
          'muted',
          'Local phonetic draft is based on an earlier version. Compare with the current version before continuing.'
        ),
        el('h3', '', 'Current saved phonetics'),
        el('blockquote', 'phonetics completion-prose', this.text),
        el('h3', '', 'Kept in this browser'),
        el('blockquote', 'phonetics completion-prose', local.text),
        button(
          'Use recovered content as current-base draft',
          () => {
            recoveryStorage.setItem(this.key + ':displaced:' + Date.now(), raw);
            this.edit({text: local.text, reason: local.reason});
            decided = true;
            modal.close();
            resolve();
          },
          'primary'
        ),
        button(
          'Keep current saved phonetics',
          () => {
            recoveryStorage.setItem(this.key + ':displaced:' + Date.now(), raw);
            this.retain();
            decided = true;
            modal.close();
            resolve();
          },
          'quiet'
        )
      );
      modal.addEventListener('close', () => {
        if (!decided) reject(new Error('Phonetic draft stored in this browser.'));
      });
    });
  }

  edit(value: EditValue, record = true) {
    if (value.text === this.text && value.reason === this.reason) return;
    this.text = value.text;
    this.reason = value.reason;
    this.dirty = true;
    if (record) {
      this.history = this.history.slice(0, this.cursor + 1);
      this.history.push({...value});
      this.cursor++;
    }
    this.retain();
    this.changed();
    clearTimeout(this.timer);
    if (!this.composing) this.timer = setTimeout(() => void this.flush().catch(report), 300);
  }
  move(direction: number) {
    if (this.composing) return;
    const next = this.cursor + direction;
    if (next < 0 || next >= this.history.length) return;
    this.cursor = next;
    this.edit(this.history[next], false);
    this.changed();
  }
  reconcile(state: State) {
    if (
      !state.current ||
      this.dirty ||
      this.attempt ||
      this.flight ||
      this.headFlight ||
      this.acceptance ||
      state.draft?.state === 'active'
    )
      return;
    if (this.base === state.current.revision && this.version === state.version) return;
    this.base = state.current.revision;
    this.version = state.version;
    this.active = false;
    this.text = state.current.output_text;
    this.reason = '';
    this.saved = {text: this.text, reason: this.reason};
    this.history = [this.saved];
    this.cursor = 0;
    this.retain();
  }
  async accept(): Promise<void> {
    if (this.headFlight) return this.headFlight;
    this.headFlight = (async () => {
      if (!this.acceptance) {
        await this.flushDraft();
        if (!this.active) {
          this.dirty = true;
          this.retain();
          await this.flushDraft();
        }
        this.acceptance = {
          operation_id: operation(),
          text_version_id: this.versionId,
          client_id: clientId,
          expected_version: this.version
        };
        this.retain();
      }
      const result = await api<{revision: Phonetic; draft: Draft}>(
        this.path + '/draft/accept',
        'POST',
        this.acceptance
      );
      this.acceptance = null;
      this.version = result.draft.entity_version;
      this.base = result.revision.revision;
      this.active = false;
      this.saved = {text: result.draft.text, reason: result.draft.reason};
      // Typing during acceptance belongs to a later draft, not the accepted checkpoint.
      this.dirty = this.text !== this.saved.text || this.reason !== this.saved.reason;
      this.retain();
      this.changed();
    })();
    try {
      await this.headFlight;
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        this.acceptance = null;
        this.retain();
      }
      throw error;
    } finally {
      this.headFlight = undefined;
      this.changed();
    }
    if (!this.composing) await this.flushDraft();
  }
  async flush(): Promise<void> {
    if (this.recovery) await this.recovery;
    if (this.headFlight) await this.headFlight;
    if (this.acceptance) return this.accept();
    return this.flushDraft();
  }
  private async flushDraft(): Promise<void> {
    clearTimeout(this.timer);
    if (this.composing) throw new Error('Finish phonetic composition before navigating.');
    if (this.flight) {
      await this.flight;
      if (this.dirty || this.attempt) await this.flushDraft();
      return;
    }
    if (!this.dirty && !this.attempt) return;
    this.flight = (async () => {
      while (this.dirty || this.attempt) {
        this.attempt ??= {
          operation_id: operation(),
          client_id: clientId,
          text_version_id: this.versionId,
          expected_version: this.version,
          base_revision: this.base,
          text: this.text,
          reason: this.reason
        };
        this.retain();
        const sent = this.attempt;
        const saved = await api<Draft>(this.path + '/draft', 'PUT', sent);
        this.active = true;
        this.version = saved.entity_version;
        this.base = saved.base_revision;
        this.saved = {text: saved.text, reason: saved.reason};
        this.attempt = null;
        this.dirty = this.text !== saved.text || this.reason !== saved.reason;
        this.retain();
        this.changed();
      }
    })();
    try {
      await this.flight;
    } finally {
      this.flight = undefined;
      this.changed();
    }
  }
}

export async function phoneticEditor(
  root: HTMLElement,
  libraryId: string,
  sourceId: string,
  versionId: string,
  segment: number,
  refreshed: () => Promise<void>
) {
  const path = `/source-editions/${sourceId}/phonetics/${segment}`;
  const key = `kanava-phonetic:${libraryId}:${versionId}:${segment}:${clientId}`;
  const query = new URLSearchParams({text_version_id: versionId, client_id: clientId});
  let state = await api<State>(path + '/editor?' + query);
  if (!root.isConnected) return;
  if (!state.current) {
    root.replaceChildren(
      el('p', 'muted', 'Phonetics unavailable for this passage.'),
      button(
        'Generate LKT phonetics',
        async () => {
          await api(path + '/generate', 'POST', {});
          await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
        },
        'primary'
      )
    );
    return;
  }
  let session = sessions.get(key);
  if (!session) {
    session = new PhoneticSession(path, versionId, key, state);
    sessions.set(key, session);
    const created = session;
    created.recovery = created
      .recoverJournal()
      .catch(error => {
        if (sessions.get(key) === created) sessions.delete(key);
        throw error;
      })
      .finally(() => {
        created.recovery = undefined;
      });
  }
  if (session.recovery) await session.recovery;
  if (session.version !== state.version) state = await api<State>(path + '/editor?' + query);
  if (!root.isConnected || !state.current) return;
  session.reconcile(state);
  const edit = session;
  const text = el('div', 'phonetics editable completion-prose', edit.text);
  text.contentEditable = 'plaintext-only';
  text.role = 'textbox';
  text.ariaMultiLine = 'true';
  const reason = input(edit.reason),
    status = el('p', 'phonetic-save-status muted'),
    actions = el('div', 'panel-actions');
  const undo = button(
    'Undo phonetic edit',
    () => {
      edit.move(-1);
      text.textContent = edit.text;
      reason.value = edit.reason;
    },
    'quiet'
  );
  const redo = button(
    'Redo phonetic edit',
    () => {
      edit.move(1);
      text.textContent = edit.text;
      reason.value = edit.reason;
    },
    'quiet'
  );
  edit.changed = () => {
    if (!root.isConnected) return;
    status.textContent =
      edit.flight || edit.headFlight
        ? 'Saving phonetic draft…'
        : edit.dirty || edit.attempt || edit.acceptance
          ? 'Phonetic draft needs saving'
          : 'Phonetic draft saved';
    undo.disabled = edit.cursor === 0;
    redo.disabled = edit.cursor === edit.history.length - 1;
  };
  const changed = () => edit.edit({text: readText(text), reason: reason.value});
  text.oninput = () => {
    if (!edit.composing) changed();
  };
  reason.oninput = changed;
  text.addEventListener('compositionstart', () => {
    edit.composing = true;
    clearTimeout(edit.timer);
  });
  text.addEventListener('compositionend', () => {
    edit.composing = false;
    changed();
  });
  text.onblur = () => {
    if (!edit.composing) void edit.flush().catch(report);
  };
  const move = (direction: number) => {
    edit.move(direction);
    text.textContent = edit.text;
    reason.value = edit.reason;
  };
  text.onkeydown = event => {
    if (
      (event.metaKey || event.ctrlKey) &&
      ['z', 'y'].includes(event.key.toLowerCase()) &&
      !event.isComposing
    ) {
      event.preventDefault();
      event.stopPropagation();
      move(event.key.toLowerCase() === 'y' || event.shiftKey ? 1 : -1);
    }
  };
  text.onbeforeinput = event => {
    if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') {
      event.preventDefault();
      event.stopPropagation();
      move(event.inputType === 'historyUndo' ? -1 : 1);
    }
  };
  actions.append(
    undo,
    redo,
    button('Retry phonetic draft save', () => edit.flush(), 'quiet'),
    button(
      'Accept phonetic correction',
      async () => {
        await edit.accept();
        await refreshed();
        if (root.isConnected) await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
      },
      'primary'
    )
  );
  root.replaceChildren(
    el('p', 'muted', `Phonetic revision ${state.current.revision} · ${state.current.origin}`),
    field('Phonetic text', text),
    field('Reason for phonetic correction', reason),
    status,
    actions
  );
  if (edit.base !== state.current.revision)
    root.append(
      el(
        'p',
        'finding',
        'This draft is based on an earlier phonetic revision. Compare and recover it against the current revision before acceptance.'
      )
    );
  root.append(
    button(
      'Compare phonetic drafts',
      async () => {
        await edit.flush();
        const modal = dialog('Phonetic draft recovery', true),
          list = el('div'),
          nav = el('div');
        modal.append(list, nav);
        const load = async (before = 0) => {
          const current = await api<State>(path + '/editor?' + query + '&before=' + before);
          list.replaceChildren();
          nav.replaceChildren();
          for (const item of current.recoverable)
            list.append(
              button(
                `Draft based on revision ${item.base_revision} · ${item.client_id === clientId ? 'this browser' : 'another browser'}`,
                async () => {
                  const draft = await api<Draft>('/phonetic-drafts/' + item.id),
                    compare = dialog('Review phonetic recovery', true);
                  compare.append(
                    el('h3', '', 'Current saved phonetics'),
                    el('blockquote', 'phonetics', current.current!.output_text),
                    el('h3', '', 'Kept draft'),
                    el('blockquote', 'phonetics', draft.text),
                    button(
                      'Recover against this saved revision',
                      async () => {
                        const saved = await api<Draft>(path + '/draft/recover', 'POST', {
                          operation_id: operation(),
                          client_id: clientId,
                          text_version_id: versionId,
                          expected_version: edit.version,
                          expected_head_revision: current.current!.revision,
                          recovery_draft_id: item.id,
                          expected_recovery_version: item.version
                        });
                        sessions.delete(key);
                        recoveryStorage.removeItem(key);
                        compare.close();
                        modal.close();
                        void saved;
                        if (root.isConnected)
                          await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
                      },
                      'primary'
                    )
                  );
                },
                'quiet'
              )
            );
          if (before) nav.append(button('Newest drafts', () => load(), 'quiet'));
          if (current.next_before !== null)
            nav.append(button('Older drafts', () => load(current.next_before!), 'quiet'));
        };
        await load();
      },
      'quiet'
    ),
    button('Phonetic exceptions', () => exceptions(sourceId, versionId), 'quiet'),
    button(
      'Generate engine comparison',
      async () => {
        await edit.flush();
        await api(path + '/generate', 'POST', {});
        await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
      },
      'quiet'
    )
  );
  const renderCandidate = (candidate: State['candidates'][number]) => {
    const card = el('section', 'completion-card');
    card.append(
      el(
        'p',
        'muted',
        `Engine candidate revision ${candidate.revision} · ${candidate.unresolved_token_ids.length} unresolved words`
      ),
      el('p', 'phonetics', candidate.output_text),
      button(
        'Compare phonetic candidate',
        () => {
          const modal = dialog('Review engine phonetic candidate', true),
            why = input('Adopt reviewed engine candidate.');
          modal.append(
            el('h3', '', 'Current saved phonetics'),
            el('blockquote', 'phonetics', state.current!.output_text),
            el('h3', '', 'Engine proposal'),
            el('blockquote', 'phonetics', candidate.output_text),
            field('Reason for candidate adoption', why),
            button(
              'Accept reviewed phonetic candidate',
              async () => {
                await edit.flush();
                await api(path + '/candidates/accept', 'POST', {
                  operation_id: operation(),
                  text_version_id: versionId,
                  expected_revision: state.current!.revision,
                  candidate_id: candidate.candidate_id,
                  reason: why.value
                });
                modal.close();
                await refreshed();
                if (root.isConnected)
                  await phoneticEditor(root, libraryId, sourceId, versionId, segment, refreshed);
              },
              'primary'
            )
          );
        },
        'quiet'
      )
    );
    return card;
  };
  const candidateList = el('div'),
    candidateNav = el('div', 'panel-actions');
  root.append(candidateList, candidateNav);
  const candidatePage = (page: State, before = 0) => {
    candidateList.replaceChildren(...page.candidates.map(renderCandidate));
    candidateNav.replaceChildren();
    const load = async (cursor: number) => {
      const next = await api<State>(path + '/editor?' + query + '&candidate_before=' + cursor);
      if (root.isConnected) candidatePage(next, cursor);
    };
    if (before) candidateNav.append(button('Newest engine candidates', () => load(0), 'quiet'));
    if (page.candidate_next_before !== null)
      candidateNav.append(
        button('Older engine candidates', () => load(page.candidate_next_before!), 'quiet')
      );
  };
  candidatePage(state);
  edit.changed();
}

async function exceptions(sourceId: string, versionId: string) {
  const result = await api<{
    entries: {entry_id: string; source: string; phonetic: string}[];
    version: number;
  }>(`/source-editions/${sourceId}/phonetic-exceptions?text_version_id=${encodeURIComponent(versionId)}`);
  const modal = dialog('Phonetic exceptions', true),
    list = el('div'),
    entries = structuredClone(result.entries);
  let version = result.version;
  // The list saves itself once every row is complete (H2).
  const saver = autosave(
    [list],
    async () => {
      const saved = await api<{version: number}>(`/source-editions/${sourceId}/phonetic-exceptions`, 'PUT', {
        operation_id: operation(),
        text_version_id: versionId,
        expected_version: version,
        entries: structuredClone(entries)
      });
      version = saved.version;
    },
    {
      valid: () =>
        entries.every(entry => entry.source.trim() && entry.phonetic.trim()) &&
        new Set(entries.map(entry => entry.source)).size === entries.length,
      invalid: 'each exception needs its own Tibetan word or phrase and a KVP rendering.',
      within: modal
    }
  );
  const render = () => {
    list.replaceChildren();
    for (const [index, entry] of entries.entries()) {
      const row = el('section', 'completion-card'),
        source = input(entry.source),
        phonetic = input(entry.phonetic);
      source.oninput = () => {
        entry.source = source.value;
      };
      phonetic.oninput = () => {
        entry.phonetic = phonetic.value;
      };
      row.append(
        field('Tibetan word or phrase', source),
        field('Preferred phonetics', phonetic),
        button(
          'Remove exception',
          () => {
            entries.splice(index, 1);
            render();
            saver.changed(true);
          },
          'quiet'
        )
      );
      list.append(row);
    }
  };
  modal.append(
    el('p', 'muted', 'Exceptions autosave for this Tibetan edition. Manual phonetic corrections are kept.'),
    list,
    button(
      'Add phonetic exception',
      () => {
        entries.push({entry_id: operation(), source: '', phonetic: ''});
        render();
        list.querySelector<HTMLInputElement>('.completion-card:last-child input')?.focus();
      },
      'quiet'
    )
  );
  render();
}
