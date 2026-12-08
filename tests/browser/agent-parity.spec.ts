import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, openSettings} from './navigation_helpers';

// #412: what an agent can do through `kanava agent`, a person can do in the app. These are the app's newer ways;
// Download the imported package is tested in imported-acceptance.spec.ts: an import adds a shared collection that
// every later project shows, so it stays with the other imports.

/** The app as hosted Kanava serves it: an account page whose `/auth` routes answer from `account`. */
async function hosted(page: Page, account: {grants: {id: string; label: string; library: string; created_at: number; last_used_at: number | null; revoked_at: number | null}[]; revoked: string[]}) {
  await page.route(url => url.pathname === '/', async route => {
    const response = await route.fetch();
    await route.fulfill({response, body: (await response.text()).replace('<head>', '<head><meta name="kanava-account" content="agent-access-test">')});
  });
  await page.route('**/api/account/recovery', route => route.fulfill({json: route.request().method() === 'GET' ? {entries: []} : {saved: true}}));
  await page.route(url => url.pathname === '/auth/session', route => route.fulfill({json: {id: 'account_first', username: 'first', library: 'translations'}}));
  await page.route(url => url.pathname === '/auth/agents' || url.pathname.startsWith('/auth/agents/'), async route => {
    const request = route.request();
    if (request.method() === 'DELETE') {
      const id = decodeURIComponent(new URL(request.url()).pathname.split('/').pop()!);
      account.revoked.push(id);
      account.grants = account.grants.map(grant => grant.id === id ? {...grant, revoked_at: 1765200000} : grant);
      return route.fulfill({json: {revoked: true}});
    }
    return route.fulfill({json: {credentials: account.grants}});
  });
}

test('Settings › Agent access says who is signed in and revokes an agent\'s access, in hosted Kanava only', async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  // A local library has no accounts, so no Agent access.
  await page.goto('/'); await menuCommand(page, 'Settings');
  const local = page.getByRole('region', {name: 'Settings', exact: true}).getByRole('navigation', {name: 'Settings sections', exact: true});
  await expect(local.getByRole('button', {name: 'Appearance', exact: true})).toBeVisible();
  await expect(local.getByRole('button', {name: 'Agent access', exact: true})).toHaveCount(0);

  const account = {revoked: [] as string[], grants: [
    {id: 'credential_laptop', label: 'Translation laptop', library: 'translations', created_at: 1765000000, last_used_at: 1765100000, revoked_at: null},
    {id: 'credential_old', label: 'Old runner', library: 'translations', created_at: 1764000000, last_used_at: null, revoked_at: 1764500000},
  ]};
  await hosted(page, account);
  await page.goto('/');
  const settings = await openSettings(page, 'Agent access');
  const panel = settings.getByRole('region', {name: 'Agent access', exact: true});
  await expect(panel).toContainText('Signed in as first, in the library translations.');
  const laptop = panel.locator('[data-credential="credential_laptop"]'), old = panel.locator('[data-credential="credential_old"]');
  await expect(laptop).toContainText('Translation laptop · library translations · added');
  await expect(laptop).toContainText('last used');
  // Revoked access stays listed, with no second Revoke.
  await expect(old).toContainText('revoked');
  await expect(old.getByRole('button')).toHaveCount(0);

  await laptop.getByRole('button', {name: 'Revoke Translation laptop', exact: true}).click();
  await expect(panel.getByRole('status')).toHaveText('Revoked Translation laptop. Agents holding it can no longer reach this account.');
  expect(account.revoked).toEqual(['credential_laptop']);
  await expect(laptop).toContainText('revoked');
  await expect(laptop.getByRole('button')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('Settings › Models shows the tokens used across the library', async ({page}) => {
  const usage = await (await page.request.get('/api/library/token-usage?limit=1')).json();
  await page.goto('/');
  const settings = await openSettings(page, 'Models');
  const library = settings.getByRole('region', {name: 'Usage across the library', exact: true});
  await expect(library.locator('summary')).toHaveText(usage.totals.items ? /^Tokens · / : 'Tokens · none used yet');
  if (usage.totals.items) {
    await library.locator('summary').click();
    await expect(library).toContainText(`From ${new Intl.NumberFormat().format(usage.totals.items)} model attempt`);
  }
});

test('Research › Tibetan concordance keeps earlier searches, an agent\'s too, with the answers they got', async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  await page.goto('/'); await chooseProject(page, /Typography and editing fixture/);
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  await page.locator('.pair-row[data-segment="1"] .source-text').evaluate(node => {
    const range = document.createRange(); range.setStart(node.firstChild!, 0); range.setEnd(node.firstChild!, 4);
    const selection = getSelection()!; selection.removeAllRanges(); selection.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
  });
  await page.keyboard.press('ControlOrMeta+Alt+r');
  await page.getByLabel('Research mode').selectOption('concordance');
  // The test library has no corpus index, so the search is refused; the refusal is kept as the search's answer.
  await page.getByRole('button', {name: 'Find parallels', exact: true}).click();
  const refusal = 'Install a Tibetan corpus index for this library.';
  await expect(page.locator('.reference-results')).toHaveText(refusal);

  // An agent's earlier search, with the parallel it found, added to the history the server answers.
  const hit = {tibetan: 'བོད་ཀྱི་སྐད།', context_start: 0, match_span: [0, 4], changes: [],
    locator: {path: 'works/example.md', first_line: 12, last_line: 12, file_url: null, first_source_page: '7a', last_source_page: '7a',
      metadata: {title_en: 'An example witness', edition: 'Derge'}}};
  const agent = {sequence: 1, event_id: 'event_agent', schema_version: 1, actor: 'agent', created_at: '2026-12-01T09:00:00Z',
    project_id: null, format: 'full', status: 200, elapsed_ms: 40, request: {segment: {segment_id: 2}, focus: 'བོད་'},
    response: {tests: [{id: 'focus', truncated: false, hits: [hit]}]}};
  await page.route(url => url.pathname === '/api/concordance/history', async route => {
    const response = await route.fetch(), page = await response.json();
    await route.fulfill({response, json: {...page, items: [...page.items, agent]}});
  });
  const earlier = page.locator('details.concordance-history');
  await earlier.locator('summary').click();
  const searches = earlier.locator('.reference-entry');
  await expect(searches.first()).toContainText('Passage 1');
  await expect(searches.first()).toContainText('did not complete');
  await expect(searches.last()).toContainText('Passage 2');
  await expect(searches.last()).toContainText('Agent · 1 parallel');

  await searches.last().getByRole('button', {name: 'Show results', exact: true}).click();
  const results = page.locator('.reference-results');
  await expect(results.locator('.reference-entry')).toHaveCount(1);
  await expect(results.locator('.reference-entry')).toContainText('An example witness');
  await expect(results.locator('.reference-entry')).toContainText('Derge · Page 7a');
  await searches.first().getByRole('button', {name: 'Show results', exact: true}).click();
  await expect(results).toHaveText(refusal);
  expect(errors).toEqual([]);
});
