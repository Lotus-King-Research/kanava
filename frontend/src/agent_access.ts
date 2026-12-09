import {ApiError, button, el, sessionEnded} from './client';
import {exactly, timestamp} from './dates';

/** Settings › Agent access, hosted only (#412): who this browser is signed in as, and the agent access the account
 * holds, each with Revoke. An operator issues agent access (docs/AGENT-ACCESS.md); revoking it here ends it for every
 * agent that holds it, as `kanava agent agent-credential-revoke` does. The rules are the server's. */
interface Session {
  id: string;
  username: string;
  library: string;
}
/** A named grant (persistent), or a legacy 30-day agent token, which has only its ID and expiry. */
interface Grant {
  id: string;
  persistent: boolean;
  expires_at: number | null;
  label?: string;
  library?: string;
  created_at?: number;
  last_used_at?: number | null;
  revoked_at?: number | null;
}

/** The account's routes sit beside /api and answer the same way, a refused sign-in included. */
async function account<T>(path: string, method = 'GET'): Promise<T> {
  const response = await fetch(path, {method});
  if (!response.ok) {
    const data = await response
      .json()
      .catch(() => ({code: 'CONNECTION_ERROR', message: 'The account could not be reached.'}));
    if (response.status === 401) sessionEnded();
    throw new ApiError(data.code, data.message, response.status);
  }
  return response.json() as Promise<T>;
}

/** The account keeps its times in seconds. */
const at = (seconds: number) => timestamp(new Date(seconds * 1000).toISOString());

export async function agentAccessPanel(panel: HTMLElement) {
  const grants = el('div'),
    status = el('p', 'muted');
  status.setAttribute('role', 'status');
  const [session, listed] = await Promise.all([
    account<Session>('/auth/session'),
    account<{credentials: Grant[]}>('/auth/agents')
  ]);
  const draw = (items: Grant[]) => {
    grants.replaceChildren();
    for (const grant of items) {
      const row = el('div', 'settings-item settings-actions'),
        about = el('span');
      row.dataset.credential = grant.id;
      about.append(el('strong', '', grant.label ?? 'Agent token'));
      if (!grant.persistent) about.append(' · expires ', at(grant.expires_at ?? 0));
      else {
        about.append(` · library ${grant.library} · added `, at(grant.created_at ?? 0));
        if (grant.revoked_at) about.append(' · revoked ', at(grant.revoked_at));
        else
          about.append(
            ...(grant.last_used_at ? [' · last used ', at(grant.last_used_at)] : [' · not used yet'])
          );
      }
      row.append(about);
      if (!grant.revoked_at) {
        const revoke = button(
          'Revoke',
          async () => {
            revoke.disabled = true;
            try {
              await account(`/auth/agents/${encodeURIComponent(grant.id)}`, 'DELETE');
              draw((await account<{credentials: Grant[]}>('/auth/agents')).credentials);
              status.textContent = `Revoked ${grant.label ?? 'the agent token'}. Agents holding it can no longer reach this account.`;
            } finally {
              revoke.disabled = false;
            }
          },
          'quiet'
        );
        revoke.setAttribute(
          'aria-label',
          grant.label
            ? `Revoke ${grant.label}`
            : `Revoke the agent token that expires ${exactly((grant.expires_at ?? 0) * 1000)}`
        );
        row.append(revoke);
      }
      grants.append(row);
    }
    if (!items.length)
      grants.append(el('p', 'muted', 'No agent access yet. An operator issues it for this account.'));
  };
  panel.append(
    el('p', 'settings-lead', `Signed in as ${session.username}, in the library ${session.library}.`),
    el(
      'p',
      'muted',
      'Agents reach this account with the access listed here. Revoking ends it for every agent that holds it.'
    ),
    grants,
    status
  );
  draw(listed.credentials);
}
