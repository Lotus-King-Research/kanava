import {hostedAccount} from './account';
import {iconButton} from './navigation_icons';
import {saveState} from './save_state';
export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
    public diagnostics: unknown[] = []
  ) {
    super(message);
  }
}
/** Where a window was when its hosted sign-in ended, for the first page after signing in again (#401): the server opens
 * Kanava at its start, and this window goes back to its place, unless someone else has signed in on it. */
const returnKey = 'kanava-return';
const rememberPlace = () => {
  try {
    sessionStorage.setItem(
      returnKey,
      JSON.stringify({account: hostedAccount, place: location.pathname + location.search + location.hash})
    );
  } catch {
    /* The window then opens at the start. */
  }
};
export const forgetPlace = () => {
  try {
    sessionStorage.removeItem(returnKey);
  } catch {
    /* Nothing was kept. */
  }
};
if (hostedAccount)
  try {
    const kept = JSON.parse(sessionStorage.getItem(returnKey) ?? 'null') as {
      account?: unknown;
      place?: unknown;
    } | null;
    forgetPlace();
    if (
      kept?.account === hostedAccount &&
      typeof kept.place === 'string' &&
      kept.place.startsWith('/') &&
      !kept.place.startsWith('//') &&
      location.pathname === '/' &&
      !location.search
    )
      history.replaceState(history.state, '', kept.place);
  } catch {
    /* An unreadable place is passed over. */
  }
/** This window's client identity, which names its journals and drafts. Each open window holds its own for as long as it is
 * open: a reload keeps it, and a window duplicated or opened from another, which copies its session, takes a different one,
 * so two windows never write one journal. A window opened later, after a restart for one, takes an identity no open window
 * holds, the most recently used first, so the journals and drafts it left are found again (#120). */
const sessionKey = 'kanava-client',
  seenPrefix = `kanava-client-seen:${hostedAccount}:`,
  movedPrefix = `kanava-client-moved:${hostedAccount}:`;
const stored = (() => {
  try {
    return sessionStorage.getItem(sessionKey);
  } catch {
    return null;
  }
})();
export let clientId = stored ?? crypto.randomUUID();
/** Every identity a window here has held, the most recently used first. Each window writes only its own entry, and
 * identities are taken up again rather than added, so the list stays as long as the most windows ever open at once (#221). */
const known = async (): Promise<[string, number][]> => {
  const seen = new Map<string, number>(),
    note = (id: string, time: number) => seen.set(id, Math.max(seen.get(id) ?? 0, time));
  // The single list #216 kept becomes one entry each, under names only this move writes: the window holding an identity
  // may record a newer time under its own name meanwhile, which an older time from the list must never replace. A window
  // still running that version writes the list again on reload, so each identity keeps its newest time; one that cannot be
  // written for a full store is still counted from the list. Windows move it one at a time, each reading the list and the
  // times already moved afresh, so two copies of the list never write out of order (#285).
  const legacy = 'kanava-clients' + (hostedAccount ? ':' + hostedAccount : '');
  const move = () => {
    try {
      const old: unknown = JSON.parse(localStorage.getItem(legacy) ?? 'null');
      if (!old || typeof old !== 'object') return;
      let moved = true;
      for (const [id, at] of Object.entries(old)) {
        const time = Number(at) || 0;
        note(id, time);
        try {
          if (time > (Number(localStorage.getItem(movedPrefix + id)) || 0))
            localStorage.setItem(movedPrefix + id, String(time));
        } catch {
          moved = false;
        }
      }
      if (moved) localStorage.removeItem(legacy);
    } catch {
      /* An unreadable list is passed over. */
    }
  };
  try {
    if (localStorage.getItem(legacy) !== null)
      await navigator.locks.request(`kanava-clients-move:${hostedAccount}`, move);
  } catch {
    move();
  }
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i),
        prefix = key?.startsWith(seenPrefix) ? seenPrefix : key?.startsWith(movedPrefix) ? movedPrefix : null;
      if (key && prefix) note(key.slice(prefix.length), Number(localStorage.getItem(key)) || 0);
    }
  } catch {
    /* Without storage a window starts a new identity. */
  }
  return [...seen].sort((a, b) => b[1] - a[1]);
};
const used = () => {
  try {
    localStorage.setItem(seenPrefix + clientId, String(Date.now()));
  } catch {
    /* A later window then starts a new identity. */
  }
};
/** Holds an identity until this window closes; false while another open window holds it. */
const hold = (id: string, wait = 0) =>
  new Promise<boolean>(resolve => {
    navigator.locks
      .request(
        'kanava-client:' + id,
        wait ? {signal: AbortSignal.timeout(wait)} : {ifAvailable: true},
        lock => {
          resolve(!!lock);
          return lock ? new Promise<never>(() => {}) : undefined;
        }
      )
      .catch(() => resolve(false));
  });
/** Settles once this window has its identity; nothing reads or writes a journal before. */
export const identity: Promise<void> = (async () => {
  try {
    if (typeof navigator.locks?.request === 'function') {
      // A reload waits for its own previous page to let go; a copied session finds its first window still holding it.
      let id = stored && (await hold(stored, 1500)) ? stored : null;
      if (!id) {
        const {held = [], pending = []} = await navigator.locks.query(),
          taken = new Set([...held, ...pending].map(lock => lock.name));
        for (const [other, seen] of await known()) {
          if (other === stored || taken.has('kanava-client:' + other)) continue;
          // An identity let go a moment ago may belong to a window that is reloading: it gets the first chance to take it back (#221).
          const recent = seen + 1000 - Date.now();
          if (recent > 0) await new Promise(resolve => setTimeout(resolve, Math.min(recent, 1000)));
          if (await hold(other)) {
            id = other;
            break;
          }
        }
      }
      if (!id) {
        id = crypto.randomUUID();
        await hold(id);
      }
      clientId = id;
    }
  } catch {
    /* Without locks the window keeps its session's identity. */
  }
  try {
    sessionStorage.setItem(sessionKey, clientId);
  } catch {
    /* The identity then lasts for this page. */
  }
  used();
  addEventListener('pagehide', used);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) used();
  });
})().catch(() => {});
export const operation = () => crypto.randomUUID();
/** Measure the wait for confirmation separately from moving on. Keep the latest of each in the
 * browser. Only slow timings reach the hosted access log, without any text or project identifiers. */
export function editorTiming(action: 'ready' | 'reading') {
  let start = performance.now();
  return (phase: 'save' | 'advance') => {
    const end = performance.now(),
      ms = Math.round(end - start),
      name = 'kanava.' + action + '.' + phase;
    try {
      performance.clearMeasures(name);
      performance.measure(name, {start, end});
      if (hostedAccount && ms >= 1000)
        void fetch(`/api/account/editor-timing?action=${action}&phase=${phase}&ms=${ms}`, {
          method: 'POST',
          referrerPolicy: 'origin',
          keepalive: true
        }).catch(() => {});
    } catch {
      // Diagnostics must never interrupt a save.
    }
    start = end;
  };
}
export async function api<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  op: string = operation(),
  signal?: AbortSignal
): Promise<T> {
  let response: Response;
  await identity;
  // A request the library never answers means it can't be reached; the bar then says Offline.
  try {
    response = await fetch('/api' + path, {
      method,
      headers: {'Content-Type': 'application/json', 'X-Kanava-Client': clientId, 'X-Operation-Id': op},
      body: body === undefined ? undefined : JSON.stringify(body),
      signal
    });
  } catch (error) {
    // A request this window cancelled says nothing about whether the library can be reached.
    if (!signal?.aborted) saveState.reach(false);
    throw error;
  }
  saveState.reach(true);
  if (!response.ok) {
    const data = await response.json().catch(() => ({
      code: 'CONNECTION_ERROR',
      message: 'The local service could not complete this operation.'
    }));
    if (response.status === 401) sessionEnded();
    throw new ApiError(data.code, data.message, response.status, data.diagnostics);
  }
  return response.json() as Promise<T>;
}
let signedOut: 'no' | 'asking' | 'told' = 'no';
/** A hosted request was refused because the sign-in ended (30 days unused; signing out elsewhere ends it too). Asks
 * once to sign in again, then keeps a notice with the same action. Text not saved yet stays in this browser's recovery
 * store, which offers it back after signing in, at the same place (#401). */
export function sessionEnded() {
  if (!hostedAccount || signedOut !== 'no') return;
  signedOut = 'asking';
  rememberPlace();
  const again = (className: string) =>
    button(
      'Sign in again',
      () => {
        rememberPlace();
        location.assign('/login');
      },
      className
    );
  const modal = dialog('Signed out');
  modal.append(
    el(
      'p',
      '',
      'Your sign-in has ended, so Kanava can’t save. Sign in again to carry on here: what is not saved yet stays in this browser, and Kanava offers it back when you return.'
    ),
    dialogActions(again('primary'))
  );
  modal.addEventListener('close', () => {
    signedOut = 'told';
    const box = el('div', 'notice error notice-undo');
    box.append(
      el('span', 'notice-text', 'Signed out: nothing is saved until you sign in again.'),
      again('quiet')
    );
    document.querySelector('#notifications')?.append(box);
  });
}
export async function retryRead<T>(path: string): Promise<T> {
  const read = () => api<T>(path, 'GET', undefined, undefined, AbortSignal.timeout(15_000));
  try {
    return await read();
  } catch (error) {
    if (error instanceof ApiError && ![502, 503, 504].includes(error.status)) throw error;
    return read();
  }
}
export function notify(message: string, error = false) {
  const box = document.createElement('div');
  box.className = 'notice' + (error ? ' error' : '');
  box.textContent = message;
  document.querySelector('#notifications')!.append(box);
  setTimeout(() => box.remove(), error ? 14000 : 5000);
  return box;
}
/** A notice with something to press beside it. It returns itself, to take away when it no longer holds. */
export function notifyAction(message: string, label: string, action: () => unknown, stay = 8000) {
  const box = el('div', 'notice notice-undo');
  const press = async () => {
    box.remove();
    await action();
  };
  box.append(el('span', 'notice-text', message), button(label, press, 'quiet'));
  document.querySelector('#notifications')!.append(box);
  setTimeout(() => box.remove(), stay);
  return box;
}
/** A notice for a change that starts or stops work, with Undo beside it (coherence review W3). */
export const notifyUndo = (message: string, undo: () => unknown) => notifyAction(message, 'Undo', undo);
export function report(error: unknown) {
  notify(error instanceof Error ? error.message : 'The operation did not complete.', true);
}
export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  text?: string
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
export function button(label: string, action: (event: MouseEvent) => void | Promise<void>, className = '') {
  const node = el('button', className, label);
  node.type = 'button';
  node.addEventListener('click', event => {
    Promise.resolve()
      .then(() => action(event))
      .catch(report);
  });
  return node;
}
/** Hashes, IDs and other exact identifiers: available, just not at eye level (S5). */
export function details(lines: (string | Node)[], label = 'Details') {
  const box = el('details', 'details'),
    body = el('div', 'details-body');
  box.append(el('summary', '', label), body);
  for (const line of lines) body.append(typeof line === 'string' ? el('p', '', line) : line);
  return box;
}
export function field(label: string, control: HTMLElement, hint?: string) {
  // Editable prose is no labelable control: a label round it would pass every click in it to the first button inside, its
  // formatting toolbar's Bold. Its name labels it all the same, and a click on the name starts writing in it.
  const prose = control.contentEditable === 'true' || control.contentEditable === 'plaintext-only';
  const wrap = el(prose ? 'div' : 'label', 'field');
  const name = el('span', 'field-label', label);
  name.id = 'label-' + crypto.randomUUID();
  control.setAttribute('aria-labelledby', name.id);
  if (prose) name.addEventListener('click', () => control.focus());
  wrap.append(name, control);
  if (control instanceof HTMLInputElement && control.type === 'checkbox') wrap.classList.add('field-switch');
  if (hint) {
    const help = el('small', '', hint);
    help.id = 'hint-' + crypto.randomUUID();
    control.setAttribute('aria-describedby', help.id);
    wrap.append(help);
  }
  return wrap;
}
/** A dialog's actions: they stay in view at the foot of a long form. */
export function dialogActions(...actions: HTMLElement[]) {
  const node = el('div', 'dialog-actions');
  node.append(...actions);
  return node;
}
/** A section's actions, at its end and aligned to the right: the main one last, the others quiet before it. An action
 * marked `apart` (one that discards or removes) stands at the left, away from the rest. One rule for every place. */
export function actionBar(...actions: (HTMLElement | null | undefined | false)[]) {
  const node = el('div', 'action-bar');
  for (const action of actions) if (action) node.append(action);
  return node;
}
/** Marks an action that discards or removes, so an action bar sets it apart from the others. */
export function apart<T extends HTMLElement>(action: T): T {
  action.dataset.apart = 'true';
  return action;
}
/** Where a place's own work stands, for its header's save line: Unsaved changes, Draft · not applied, Unsaved preview. */
export interface PlaceSave {
  text: string;
  state: 'saved' | 'saving' | 'draft' | 'failed' | 'conflict' | 'unsaved';
}
/** Tells the place a node is in where its own work stands; an empty text clears the save line. */
/** Says where a place's own work stands, in its header's save line; nothing when there is nothing to say. */
export function placeSave(save: HTMLElement | undefined, text: string, state: PlaceSave['state'] = 'saved') {
  if (!save) return;
  save.textContent = text;
  save.dataset.state = state;
  save.hidden = !text;
}
export function announceSave(node: Element, text: string, state: PlaceSave['state'] = 'saved') {
  node.dispatchEvent(new CustomEvent<PlaceSave>('kanava:place-save', {bubbles: true, detail: {text, state}}));
}
/** What an empty list or section says: what will appear here, and the one action that starts it. */
export function emptyState(line: string, action?: HTMLElement | null) {
  const node = el('div', 'empty-state');
  node.append(el('p', 'muted', line));
  if (action) node.append(action);
  return node;
}
export function input(value = '', placeholder = '') {
  const node = el('input');
  node.value = value;
  node.placeholder = placeholder;
  return node;
}
export function select(options: {label: string; value: string}[], value: string) {
  const node = el('select');
  for (const option of options) {
    const child = el('option', '', option.label);
    child.value = option.value;
    node.append(child);
  }
  node.value = value;
  return node;
}
const fields =
  'input:not([type=hidden]):not([type=file]):not([disabled]), select:not([disabled]), textarea:not([disabled]), [contenteditable="true"]';
const shown = (node: Element) => node.checkVisibility();
export function dialog(title: string, wide = false) {
  const node = el('dialog', wide ? 'modal wide' : 'modal');
  const origin = document.activeElement as HTMLElement | null;
  const top = el('header', 'modal-header');
  const heading = el('h2', '', title);
  heading.id = 'dialog-' + crypto.randomUUID();
  heading.tabIndex = -1;
  node.setAttribute('aria-labelledby', heading.id);
  const close = iconButton('close', 'Close', () => node.close());
  close.classList.add('modal-close');
  top.append(heading);
  node.append(top, close);
  node.addEventListener('click', event => {
    if (event.target === node) {
      const r = node.getBoundingClientRect();
      if (
        event.clientX < r.left ||
        event.clientX > r.right ||
        event.clientY < r.top ||
        event.clientY > r.bottom
      )
        node.close();
    }
  });
  // The caller adds the dialog's content after this returns (#3). Once it has, and as more arrives in the first
  // moments, [autofocus] or the first field takes focus (the heading when there is none), and Close stays last.
  const last = () => {
    if (node.lastElementChild !== close && document.activeElement !== close) node.append(close);
  };
  const settle = () => {
    if (!node.open) return;
    last();
    const active = document.activeElement;
    if (active && active !== close && active !== heading && active !== node && node.contains(active)) {
      focusing.disconnect();
      return;
    }
    const target =
      [...node.querySelectorAll<HTMLElement>('[autofocus]')].find(shown) ??
      [...node.querySelectorAll<HTMLElement>(fields)].find(shown) ??
      heading;
    if (target !== active) target.focus({preventScroll: true});
    if (target !== heading) focusing.disconnect();
  };
  const order = new MutationObserver(last),
    focusing = new MutationObserver(settle);
  order.observe(node, {childList: true});
  focusing.observe(node, {childList: true, subtree: true});
  window.setTimeout(() => focusing.disconnect(), 1500);
  for (const type of ['keydown', 'pointerdown'])
    node.addEventListener(type, () => focusing.disconnect(), {once: true});
  node.addEventListener('close', () => {
    order.disconnect();
    focusing.disconnect();
    node.remove();
    origin?.focus();
  });
  document.body.append(node);
  node.showModal();
  queueMicrotask(settle);
  return node;
}
