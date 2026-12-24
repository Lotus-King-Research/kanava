import {expect, test, type Page} from '@playwright/test';
import {openSettings, settingsSection} from './navigation_helpers';

// The server's side, with the providers' own command-line tools, is tests/test_providers.py. Here it is played, so the
// steps a person sees are the same on every computer.
type Run = {state: string; method: 'enter' | 'paste'; url?: string; code?: string; message?: string};
const statuses = {
  claude: {name: 'Claude', scope: 'server', signed_in: false, detail: null as string | null},
  codex: {name: 'Codex', scope: 'server', signed_in: true, detail: 'ChatGPT' as string | null},
  gemini: {
    name: 'Gemini',
    scope: 'account',
    signed_in: true,
    detail: 'Google, through Antigravity' as string | null
  }
};

async function play(page: Page) {
  const providers = structuredClone(statuses),
    runs: Record<string, Run | null> = {},
    codes: string[] = [];
  const view = (provider: string) =>
    runs[provider] && {
      sign_in_id: 'sign_in_1',
      provider,
      url: null,
      code: null,
      message: null,
      warnings: [],
      expires_at: '2026-12-24T12:00:00Z',
      ...runs[provider]
    };
  await page.route('**/api/settings/providers/**', async route => {
    const [provider, , code] = new URL(route.request().url()).pathname.split('/').slice(4),
      signIn = route.request().url().includes('/sign-in'),
      method = route.request().method();
    const known = providers[provider as keyof typeof providers];
    if (code) {
      codes.push((route.request().postDataJSON() as {code: string}).code);
      runs[provider] = {...runs[provider]!, state: 'confirming'};
    } else if (signIn && method === 'POST')
      runs[provider] =
        provider === 'codex'
          ? {
              state: 'waiting',
              method: 'enter',
              url: 'https://auth.openai.com/codex/device',
              code: 'ABCD-EFGHJ'
            }
          : {state: 'waiting', method: 'paste', url: 'https://claude.ai/oauth/authorize?x=1'};
    else if (signIn && method === 'DELETE') runs[provider] = {...runs[provider]!, state: 'cancelled'};
    else if (method === 'DELETE') Object.assign(known, {scope: 'server', signed_in: false, detail: null});
    const status = {
      provider,
      installed: true,
      version: '1.2.3',
      identity: provider === 'claude' && known.signed_in ? 'reader@example.com' : null,
      ...known,
      sign_in: ['waiting', 'confirming'].includes(runs[provider]?.state ?? '') ? view(provider) : null
    };
    await route.fulfill({json: signIn ? view(provider) : status});
  });
  const finish = (provider: keyof typeof providers, state: string, message?: string) => {
    runs[provider] = {...runs[provider]!, state, message};
    if (state === 'connected')
      Object.assign(providers[provider], {
        scope: 'account',
        signed_in: true,
        detail: 'Claude Max subscription'
      });
  };
  return {finish, codes};
}

test('AI models is its own group in Settings, with the sign-ins its models run on', async ({page}) => {
  await play(page);
  await page.goto('/');
  const settings = await openSettings(page, 'Models');
  await expect(
    settings.getByRole('group', {name: 'AI models', exact: true}).locator('.settings-link')
  ).toHaveText(['Models', 'Connections']);
  await expect(settings.locator('.settings-link', {hasText: 'AI review'})).toHaveCount(0);
  // A slot whose provider is not connected says so where it is chosen, and leads to where it is connected.
  await expect(settings.getByText(/^Not connected: Claude\./)).toBeVisible();
  await settings.getByRole('button', {name: 'Open Connections'}).click();
  await expect(settings.getByRole('region', {name: 'Claude', exact: true})).toContainText('Not connected');
});

test('Claude is connected from Settings with the code its page gives', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const server = await play(page);
  await page.goto('/');
  let settings = await openSettings(page, 'Connections');
  let claude = settings.getByRole('region', {name: 'Claude', exact: true});
  await claude.getByRole('button', {name: 'Connect Claude', exact: true}).click();
  const link = claude.getByRole('link', {name: 'Open the Claude sign-in page'});
  await expect(link).toHaveAttribute('href', 'https://claude.ai/oauth/authorize?x=1');
  await expect(link).toHaveAttribute('target', '_blank');
  // Another section and back: the sign-in is still under way.
  await settingsSection(settings, 'Models');
  await settingsSection(settings, 'Connections');
  settings = page.locator('.settings-content');
  claude = settings.getByRole('region', {name: 'Claude', exact: true});
  await claude.getByLabel('Code from the sign-in page').fill('  private-code#state ');
  await claude.getByRole('button', {name: 'Finish connecting'}).click();
  await expect(claude.getByRole('status')).toHaveText('Confirming with Claude…');
  expect(server.codes).toEqual(['private-code#state']);
  server.finish('claude', 'connected');
  await expect(claude.getByRole('status')).toHaveText('Claude is connected.');
  await expect(claude).toContainText('Connected · reader@example.com');
  await expect(claude).toContainText('Claude Max subscription. Your own sign-in.');
  await expect(claude.getByRole('button', {name: 'Reconnect Claude'})).toBeFocused();

  // A refused code says so, and the sign-in in use stays.
  await claude.getByRole('button', {name: 'Reconnect Claude'}).click();
  await expect(claude.getByRole('link')).toBeVisible();
  server.finish('claude', 'failed', 'Claude did not accept the code. Connect it again for a new one.');
  await expect(claude.getByRole('status')).toHaveText(/did not accept the code/);
  await expect(claude).toContainText('Connected · reader@example.com');
  await claude.getByRole('button', {name: 'Disconnect Claude'}).click();
  await expect(claude.getByRole('status')).toHaveText('Your Claude sign-in was removed.');
  await expect(claude.getByRole('button', {name: 'Disconnect Claude'})).toBeHidden();
  expect(errors).toEqual([]);
});

test('Codex gives a code to enter on its page, and can be cancelled', async ({page}) => {
  await play(page);
  await page.goto('/');
  const settings = await openSettings(page, 'Connections');
  const codex = settings.getByRole('region', {name: 'Codex', exact: true});
  await expect(codex).toContainText('This server’s shared sign-in.');
  await codex.getByRole('button', {name: 'Connect your own Codex'}).click();
  await expect(codex.locator('.connection-code')).toHaveText('ABCD-EFGHJ');
  await expect(codex.getByRole('link', {name: 'Open the ChatGPT sign-in page'})).toBeVisible();
  await codex.getByRole('button', {name: 'Cancel connecting Codex'}).click();
  await expect(codex.locator('.connection-code')).toHaveCount(0);
  await expect(codex.getByRole('button', {name: 'Connect your own Codex'})).toBeVisible();
});
