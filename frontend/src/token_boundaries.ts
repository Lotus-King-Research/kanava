import {recoveryStorage} from './account';
import {button, clientId, el, input} from './client';
import {renderSourceText} from './source_content';
import {capture, readText, restoreSelection} from './text';
import type {SegmentState, SourceJoin} from './types';

// Corrections describe offsets in the retained source, never a replacement text string.
// The Tibetan line itself is the editing surface: Space splits the word at the caret,
// Backspace or Delete joins across a boundary or a selection, and ⌘Z undoes. Any input
// that would change the source text is refused, so only boundaries can change.
/** A passage's word-boundary recovery key in this window: each window keeps its own copy (#120). A copy kept before then is
 * taken up by one window only, under a lock (#221), and only by an editor still `wanted` there. One that cannot be copied,
 * for a full store, stays where it is for a later window: two windows never share it, where one could discard the other's. */
export async function boundaryRecovery(passage: string, wanted: () => boolean = () => true): Promise<string> {
  const own = `${passage}:${clientId}`;
  const adopt = () => {
    if (!wanted()) return own;
    const legacy = recoveryStorage.getItem(passage);
    if (legacy === null || recoveryStorage.getItem(own) !== null) return own;
    try {
      recoveryStorage.setItem(own, legacy);
    } catch {
      return own;
    }
    recoveryStorage.removeItem(passage);
    return own;
  };
  try {
    return typeof navigator.locks?.request === 'function'
      ? await navigator.locks.request('kanava-legacy-recovery', adopt)
      : adopt();
  } catch {
    return own;
  }
}
export function wordBoundaries(
  source: HTMLElement,
  state: SegmentState,
  joins: SourceJoin[] | undefined,
  key: string,
  save: (boundaries: number[], reason: string) => Promise<void>,
  closed: () => void
) {
  const text = state.segment.source_text,
    chars = Array.from(text);
  const initial = (state.source_tokens?.tokens ?? []).slice(0, -1).map(t => t.end);
  let cuts = [...initial];
  const undo: number[][] = [],
    redo: number[][] = [];
  let conflict = false;
  let recovered: {cuts: number[]; reason: string} | null = null;
  const same = (a: number[], b: number[]) => a.length === b.length && a.every((n, i) => n === b[i]);
  const panel = el('section', 'word-boundary-editor');
  panel.setAttribute('aria-label', 'Source word boundaries');
  const status = el('p', 'muted boundary-status');
  status.setAttribute('role', 'status');
  const reason = input('', 'Reason (optional)');
  reason.className = 'boundary-reason';
  reason.setAttribute('aria-label', 'Word grouping reason');
  const help = el(
    'p',
    'muted boundary-help',
    'Space splits a word. Backspace or Delete joins words at a boundary or across a selection. ⌘Z undoes. Done or Esc saves the grouping. The passage is then a draft to accept.'
  );
  help.id = `boundary-help-${crypto.randomUUID()}`;
  help.hidden = true;
  const about = button(
    '?',
    () => {
      help.hidden = !help.hidden;
      about.setAttribute('aria-expanded', String(!help.hidden));
    },
    'quiet boundary-about'
  );
  about.setAttribute('aria-label', 'About word boundaries');
  about.setAttribute('aria-expanded', 'false');
  about.setAttribute('aria-controls', help.id);
  const store = () => {
    if (conflict) return;
    try {
      if (!reason.value && same(cuts, initial)) {
        recoveryStorage.removeItem(key);
        return;
      }
      recoveryStorage.setItem(
        key,
        JSON.stringify({
          source: text,
          snapshot: state.source_tokens?.token_snapshot_id ?? null,
          preference: state.source_token_preference_version,
          cuts,
          reason: reason.value
        })
      );
    } catch {
      status.textContent = 'These word boundaries could not be saved to local recovery.';
    }
  };
  try {
    const pending = JSON.parse(recoveryStorage.getItem(key) ?? 'null');
    if (pending) {
      const valid =
        pending.source === text &&
        Array.isArray(pending.cuts) &&
        pending.cuts.every(
          (n: unknown) => typeof n === 'number' && Number.isInteger(n) && n > 0 && n < chars.length
        ) &&
        typeof pending.reason === 'string';
      if (valid) {
        recovered = {cuts: [...new Set<number>(pending.cuts)].sort((a, b) => a - b), reason: pending.reason};
        if (
          pending.snapshot === (state.source_tokens?.token_snapshot_id ?? null) &&
          pending.preference === state.source_token_preference_version
        ) {
          cuts = recovered.cuts;
          reason.value = recovered.reason;
          status.textContent = 'Recovered unsaved word boundaries.';
        } else {
          conflict = true;
          status.textContent =
            'Saved grouping changed. Compare recovered boundaries with the current source before saving.';
        }
      } else {
        conflict = true;
        status.textContent = 'The local word-boundary recovery copy does not match this source.';
      }
    }
  } catch {
    conflict = true;
    status.textContent = 'The local word-boundary recovery copy could not be read.';
  }
  // Finishing saves the changes (H2): Done, Esc, or leaving for another passage. Nothing to save is fine;
  // recovered boundaries that no longer match wait in local recovery until they are reviewed or discarded.
  let flight: Promise<boolean> | null = null;
  const finish = (): Promise<boolean> =>
    (flight ??= (async () => {
      if (conflict) return false;
      if (same(cuts, initial)) {
        if (!reason.value) recoveryStorage.removeItem(key);
        return true;
      }
      const splits = cuts.filter(n => !initial.includes(n)).length,
        joins = initial.filter(n => !cuts.includes(n)).length;
      const why =
        reason.value.trim() ||
        `Corrected Tibetan word boundaries of passage ${state.segment.segment_id} in the editor: ${splits} ${splits === 1 ? 'split' : 'splits'}, ${joins} ${joins === 1 ? 'join' : 'joins'}.`;
      done.disabled = true;
      store();
      const sent = recoveryStorage.getItem(key);
      try {
        await save([...cuts], why);
        if (recoveryStorage.getItem(key) === sent) recoveryStorage.removeItem(key);
        return true;
      } finally {
        done.disabled = false;
        flight = null;
      }
    })());
  const done = button(
    'Done',
    async () => {
      if (conflict) throw new Error('Review the recovered boundaries or discard them first.');
      if (await finish()) closed();
    },
    'primary'
  );
  done.setAttribute('aria-label', 'Done with word boundaries');
  const discard = button(
    'Discard changes',
    () => {
      recoveryStorage.removeItem(key);
      cuts = [...initial];
      closed();
    },
    'quiet'
  );
  discard.setAttribute('aria-label', 'Discard word boundary changes');
  const sync = () => {
    done.disabled = conflict;
  };
  // The words are spans of the unchanged source; readText() and scalar offsets are unaffected.
  const render = () => {
    const selected = document.activeElement === source ? capture(source) : null,
      offsets = [0, ...cuts, chars.length];
    source.replaceChildren(
      ...offsets.slice(1).map((end, i) => {
        const word = el('span', 'source-word');
        renderSourceText(word, chars, joins, offsets[i], end);
        return word;
      })
    );
    if (selected) restoreSelection(source, selected);
    sync();
  };
  const change = (next: number[]) => {
    if (conflict) {
      status.textContent = 'Review the recovered boundaries or discard them before changing more.';
      return;
    }
    const sorted = [...new Set(next)].sort((a, b) => a - b);
    if (same(sorted, cuts)) return;
    undo.push(cuts);
    redo.length = 0;
    cuts = sorted;
    render();
    store();
  };
  const step = (from: number[][], to: number[][]) => {
    const previous = from.pop();
    if (!previous) return;
    to.push(cuts);
    cuts = previous;
    render();
    store();
  };
  const join = (backward: boolean) => {
    const selected = capture(source);
    if (!selected) return;
    const offsets = [0, ...cuts, chars.length];
    if (selected.start !== selected.end) {
      const start = [...offsets].reverse().find(n => n <= selected.start) ?? 0,
        end = offsets.find(n => n >= selected.end) ?? chars.length;
      change(cuts.filter(n => n <= start || n >= end));
      return;
    }
    const at = selected.start,
      edge = cuts.includes(at)
        ? at
        : backward
          ? [...cuts].reverse().find(n => n < at)
          : cuts.find(n => n > at);
    if (edge !== undefined) change(cuts.filter(n => n !== edge));
  };
  const controller = new AbortController(),
    on = {signal: controller.signal};
  source.addEventListener(
    'beforeinput',
    event => {
      if (event.inputType === 'insertCompositionText') return;
      event.preventDefault();
      const selected = capture(source);
      if (event.inputType === 'insertText' && /^\s+$/.test(event.data ?? '')) {
        if (
          selected &&
          selected.start === selected.end &&
          selected.start > 0 &&
          selected.start < chars.length
        )
          change([...cuts, selected.start]);
      } else if (event.inputType.startsWith('delete')) join(event.inputType.includes('Backward'));
      else if (event.inputType === 'historyUndo') step(undo, redo);
      else if (event.inputType === 'historyRedo') step(redo, undo);
    },
    on
  );
  // Composition cannot be cancelled; restore the unchanged source once it ends.
  source.addEventListener(
    'input',
    () => {
      if (readText(source) !== text) render();
    },
    on
  );
  source.addEventListener('compositionend', () => render(), on);
  for (const type of ['paste', 'drop', 'cut'])
    source.addEventListener(type, event => event.preventDefault(), on);
  source.addEventListener(
    'keydown',
    event => {
      if (event.isComposing) return;
      const key = event.key.toLowerCase(),
        command = (event.metaKey || event.ctrlKey) && !event.altKey;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        store();
        void finish()
          .then(saved => {
            if (saved || conflict) closed();
          })
          .catch(error => {
            status.textContent =
              error instanceof Error
                ? error.message
                : 'These word boundaries could not be saved; they are kept in local recovery.';
          });
      } else if (event.key === 'Enter') {
        event.preventDefault();
        if (command && !done.disabled) done.click();
      }
      // The browser keeps no undo history for refused input, so ⌘Z is handled here.
      else if ((command && key === 'z') || (event.ctrlKey && !event.altKey && key === 'y')) {
        event.preventDefault();
        if (event.shiftKey || key === 'y') step(redo, undo);
        else step(undo, redo);
      }
    },
    on
  );
  if (conflict && recovered)
    panel.prepend(
      button(
        'Review recovered boundaries',
        () => {
          if (!recovered) return;
          cuts = [...recovered.cuts];
          reason.value = recovered.reason;
          conflict = false;
          status.textContent = 'Recovered boundaries · Done or Esc saves a new correction.';
          render();
          store();
        },
        'primary'
      )
    );
  reason.oninput = store;
  const hint = el('span', 'muted boundary-hint', 'Space splits · Backspace joins');
  hint.setAttribute('aria-hidden', 'true');
  panel.append(hint, about, reason, el('span', 'spacer'), discard, done, help, status);
  source.contentEditable = 'true';
  source.spellcheck = false;
  source.dataset.boundaries = 'editing';
  source.setAttribute('aria-describedby', help.id);
  source.setAttribute('aria-label', 'Tibetan word boundaries · Space splits a word, Backspace joins');
  render();
  return {
    node: panel,
    persist: store,
    finish,
    focus: () => {
      source.focus({preventScroll: true});
    },
    // Return the line to plain, read-only source text.
    restore: () => {
      controller.abort();
      source.removeAttribute('contenteditable');
      source.removeAttribute('aria-describedby');
      source.removeAttribute('aria-label');
      delete source.dataset.boundaries;
      renderSourceText(source, chars, joins);
    }
  };
}
