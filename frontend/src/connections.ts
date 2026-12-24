import {actionBar, api, button, el, field, input, notify} from './client';

/** Settings › Connections: the sign-in Kanava uses with each model provider, connected here. The provider's own
 * command-line tool signs in; Kanava passes on the link and code it gives, and keeps neither. The rules are the server's. */
export interface Connection {
  provider: string;
  name: string;
  /** Whose sign-in it is: this account's own, the server's, or the one this computer's tools hold. */
  scope: 'account' | 'server' | 'computer';
  installed: boolean;
  version: string | null;
  signed_in: boolean | null;
  identity: string | null;
  detail: string | null;
  sign_in: SignIn | null;
}
interface SignIn {
  sign_in_id: string;
  state: 'starting' | 'waiting' | 'confirming' | 'connected' | 'failed' | 'cancelled';
  /** enter: type the code on the provider's page. paste: bring back the code that page gives. */
  method: 'enter' | 'paste';
  url: string | null;
  code: string | null;
  message: string | null;
  warnings: string[];
}
const providers = [
  ['claude', 'Claude', 'Claude'],
  ['codex', 'Codex', 'ChatGPT'],
  ['gemini', 'Gemini', 'Google']
] as const;
const POLL_MS = 1000;
const running = (run: SignIn | null) => !!run && ['starting', 'waiting', 'confirming'].includes(run.state);
export const connection = (provider: string) => api<Connection>(`/settings/providers/${provider}`);

/** Where a provider stands, in a word or two. */
function standing(status: Connection) {
  if (!status.installed) return 'Not installed';
  if (status.signed_in === null) return 'Could not check';
  return status.signed_in ? 'Connected' : 'Not connected';
}
/** Whose sign-in is in use, and what connecting changes. */
function explained(status: Connection) {
  const whose = !status.signed_in
    ? status.scope === 'account' && status.signed_in === false
      ? 'Your own sign-in has ended. Work that needs it waits until you reconnect.'
      : ''
    : status.scope === 'account'
      ? 'Your own sign-in.'
      : status.scope === 'server'
        ? 'This server’s shared sign-in. Connect your own to use your subscription instead.'
        : 'The sign-in this computer’s command-line tool holds.';
  return [
    status.detail?.replace(/\.?$/, '.'),
    whose,
    status.version ? `Command-line tool ${status.version}.` : ''
  ]
    .filter(Boolean)
    .join(' ');
}

function providerRow(provider: string, name: string, account: string) {
  const box = el('section', 'settings-item connection'),
    path = `/settings/providers/${provider}/sign-in`;
  box.dataset.provider = provider;
  box.setAttribute('aria-label', name);
  const about = el('p'),
    state = el('span', 'muted', 'Checking…'),
    more = el('p', 'muted'),
    actions = el('div', 'settings-actions'),
    steps = el('div'),
    said = el('p', 'muted connection-said');
  about.append(el('strong', '', name), ' · ', state);
  said.setAttribute('role', 'status');

  const connect = button('Connect', async () => {
    connect.disabled = true;
    said.textContent = '';
    try {
      await signIn(await api<SignIn>(path, 'POST'));
    } finally {
      connect.disabled = false;
    }
  });
  const disconnect = button(
    'Disconnect',
    async () => {
      disconnect.disabled = true;
      try {
        show(await api<Connection>(`/settings/providers/${provider}`, 'DELETE'));
        said.textContent = `Your ${name} sign-in was removed.`;
      } finally {
        disconnect.disabled = false;
      }
    },
    'quiet'
  );
  disconnect.setAttribute('aria-label', `Disconnect ${name}`);

  function show(status: Connection) {
    state.textContent = [standing(status), status.signed_in ? status.identity : null]
      .filter(Boolean)
      .join(' · ');
    more.textContent = explained(status);
    connect.textContent = !status.signed_in
      ? 'Connect'
      : status.scope === 'server'
        ? 'Connect your own'
        : 'Reconnect';
    connect.setAttribute('aria-label', `${connect.textContent} ${name}`);
    connect.className = status.signed_in === false ? 'primary' : '';
    connect.hidden = !status.installed;
    disconnect.hidden = status.scope !== 'account';
  }

  const cancel = button('Cancel', () => api(path, 'DELETE').then(() => undefined), 'quiet');
  cancel.setAttribute('aria-label', `Cancel connecting ${name}`);
  let drawn = '';
  function draw(run: SignIn) {
    if (drawn === run.state) return;
    drawn = run.state;
    if (run.state === 'starting') said.textContent = 'Getting a sign-in link…';
    if (run.state === 'confirming') said.textContent = `Confirming with ${name}…`;
    if (run.state !== 'waiting' || !run.url) {
      steps.replaceChildren(actionBar(cancel));
      return;
    }
    const list = el('ol', 'connection-list'),
      first = el('li'),
      second = el('li'),
      link = el('a', '', `Open the ${account} sign-in page`);
    link.href = run.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    first.append(link);
    list.append(first, second);
    if (run.method === 'enter') {
      const value = run.code ?? '',
        copy = button(
          'Copy code',
          async () => {
            await navigator.clipboard.writeText(value);
            notify('Code copied.');
          },
          'quiet'
        );
      second.append('Enter this code there: ', el('code', 'connection-code', value));
      said.textContent = 'Waiting for you to finish there. This page follows by itself.';
      steps.replaceChildren(list, actionBar(cancel, copy));
    } else {
      const code = input();
      const send = button(
        'Finish connecting',
        async () => {
          const value = code.value.trim();
          if (!value) {
            code.focus();
            return;
          }
          send.disabled = true;
          try {
            draw(await api<SignIn>(`${path}/code`, 'POST', {code: value}));
          } finally {
            send.disabled = false;
          }
        },
        'primary'
      );
      code.autocomplete = 'off';
      code.spellcheck = false;
      code.onkeydown = event => {
        if (event.key === 'Enter') send.click();
      };
      second.append('Sign in there, then paste the code it gives you below.');
      said.textContent = '';
      steps.replaceChildren(list, field('Code from the sign-in page', code), actionBar(cancel, send));
    }
    link.focus();
  }

  /** The steps of one sign-in, until it ends. Settings opened again takes up one still under way. */
  async function signIn(run: SignIn) {
    actions.hidden = true;
    drawn = '';
    draw(run);
    while (running(run)) {
      await new Promise(resolve => setTimeout(resolve, POLL_MS));
      // Settings moved on: the sign-in goes on without it, and its row finds it again.
      if (!box.isConnected) return;
      const next = await api<SignIn>(path).catch(() => run);
      if (next.sign_in_id !== run.sign_in_id) {
        // Started again in another window.
        drawn = '';
      }
      run = next;
      if (running(run)) draw(run);
    }
    steps.replaceChildren();
    actions.hidden = false;
    said.textContent =
      run.state === 'connected'
        ? [`${name} is connected.`, ...run.warnings].join(' ')
        : run.state === 'failed'
          ? (run.message ?? `${name} was not connected.`)
          : '';
    show(await connection(provider));
    connect.focus();
  }

  actions.append(connect, disconnect);
  connect.hidden = disconnect.hidden = true;
  box.append(about, more, actions, steps, said);
  void connection(provider).then(
    status => {
      show(status);
      if (status.sign_in) return signIn(status.sign_in);
      return undefined;
    },
    error => {
      state.textContent = 'Could not check';
      said.textContent = error instanceof Error ? error.message : String(error);
    }
  );
  return box;
}

export function connectionsPanel(panel: HTMLElement) {
  panel.append(
    el(
      'p',
      'settings-lead',
      'Connect the subscriptions your models run on. You sign in on the provider’s own page; Kanava never sees your password.'
    ),
    ...providers.map(([provider, name, account]) => providerRow(provider, name, account))
  );
}
