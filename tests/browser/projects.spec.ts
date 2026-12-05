import {test, expect, type Locator, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'projects-test'};
test.describe.configure({timeout: 60000});
async function loaded(view: Locator) {
  await expect(view.locator('.projects-view')).not.toHaveAttribute('aria-busy', 'true', {timeout: 30000});
}
async function projectRow(view: Locator, id: string) {
  await loaded(view);
  const row = view.locator(`tr[data-project="${id}"]`);
  const pages = Math.ceil(await view.locator('tr[data-project]').count() / 40);
  for (let page = 0; page < pages && !await row.isVisible(); page++) await view.getByRole('button', {name: 'Next projects', exact: true}).click();
  await expect(row).toBeVisible(); return row;
}
/** The Library place, in its table layout. */
async function projectsTable(page: Page, projectIds: string[]) {
  // Keep the table's inventory independent of projects left by other specs.
  await page.route(url => url.pathname === '/api/projects', async route => {
    const response = await route.fetch();
    expect(response.ok(), await response.text()).toBeTruthy();
    const projects: {project_id: string}[] = await response.json();
    await route.fulfill({response, json: projects.filter(project => projectIds.includes(project.project_id))});
  });
  await menuCommand(page, 'Library'); const view = page.getByRole('region', {name: 'Library', exact: true}); await expect(view).toBeVisible();
  await view.getByRole('group', {name: 'Library layout', exact: true}).getByRole('button', {name: 'Table', exact: true}).click();
  await loaded(view);
  return view;
}
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title)); return p;
}

test('Projects is separate from settings and returns to the exact working draft', async ({page}) => {
  const p = await open(page), target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('A preserved working draft.');
  await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await target.evaluate(node => {getSelection()!.setBaseAndExtent(node.firstChild!, 2, node.firstChild!, 11); document.dispatchEvent(new Event('selectionchange'));});
  const posted = await page.request.post(`/api/projects/${p.project.project_id}/threads`, {headers, data: {
    operation_id: crypto.randomUUID(), note_id: crypto.randomUUID(), edition_id: p.editions[0].translation_edition_id,
    body: 'A reviewer question.', assigned_to: 'reviewer', segment_id: 1,
  }});
  expect(posted.ok()).toBeTruthy(); const note = await posted.json();
  const reply = await page.request.post(`/api/projects/${p.project.project_id}/threads`, {headers, data: {
    operation_id: crypto.randomUUID(), note_id: crypto.randomUUID(), edition_id: p.editions[0].translation_edition_id,
    body: 'A reply.', assigned_to: 'reviewer', parent_id: note.annotation_id,
  }}); expect(reply.ok()).toBeTruthy();
  const view = await projectsTable(page, [p.project.project_id]); await expect(view).toBeVisible();
  const row = await projectRow(view, p.project.project_id);
  await expect(row.locator('td').nth(0)).toHaveText('8 / 8');
  await expect(row.locator('td').nth(1)).toHaveText('8');
  await expect(row.locator('td').nth(2)).toHaveText('0');
  await expect(row.locator('td').nth(3)).toHaveText('1');
  const toggle = row.getByRole('button', {name: p.project.title, exact: true}); await toggle.click();
  const detail = view.locator('#project-detail-' + p.project.project_id);
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await expect(detail).toContainText('No usage recorded');
  await page.screenshot({path: 'test-results/projects-wide.png'});
  // Settings opened from the Library is its child: Close returns to the Library, and the Library's Close to the text.
  await detail.getByRole('button', {name: 'Project settings', exact: true}).click();
  const settings = page.getByRole('region', {name: 'Settings', exact: true});
  await expect(settings).toBeVisible(); await expect(view).toHaveCount(0);
  await expect(settings.getByRole('button', {name: 'Back to Library', exact: true})).toBeVisible();
  await settings.getByRole('button', {name: 'Close Settings', exact: true}).click();
  await expect(settings).toHaveCount(0); await expect(view).toBeVisible();
  await view.getByRole('button', {name: 'Close Library', exact: true}).click();
  await expect(view).toHaveCount(0); await expect(target).toHaveText('A preserved working draft.');
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('preserved');
  await menuCommand(page, 'Project settings');
  await expect(settings).toBeVisible();
});

test('the Library shows its table at home and over an open project, and keeps the layout', async ({page}) => {
  await page.goto('/');
  const home = page.locator('.library-home'), layout = (root: Locator) => root.getByRole('group', {name: 'Library layout', exact: true});
  await layout(home).getByRole('button', {name: 'Table', exact: true}).evaluate(node => {(node as HTMLButtonElement).click(); (node as HTMLButtonElement).click();});
  await expect(home.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await expect(layout(home).getByRole('button', {name: 'Table', exact: true})).toHaveAttribute('aria-pressed', 'true');
  await layout(home).getByRole('button', {name: 'List', exact: true}).click(); await expect(home.getByRole('searchbox', {name: 'Search projects', exact: true})).toBeVisible();
  const p = await open(page); await page.locator('.bar-title').click();
  const view = page.getByRole('region', {name: 'Library', exact: true}); await expect(view).toBeVisible();
  await layout(view).getByRole('button', {name: 'Table', exact: true}).click();
  await expect(view.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await page.keyboard.press('Escape'); await expect(view).toHaveCount(0);
  await page.locator('.bar-title').click(); await expect(view.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await (await projectRow(view, p.project.project_id)).locator('.projects-name').click();
  await view.locator('#project-detail-' + p.project.project_id).getByRole('button', {name: 'Open project', exact: true}).click();
  await expect(view).toHaveCount(0); await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
});

test('refresh retains expanded rows, exposes failures, and narrow tables stay inside the work area', async ({page}) => {
  const p = await open(page); const view = await projectsTable(page, [p.project.project_id]);
  const toggle = (await projectRow(view, p.project.project_id)).locator('.projects-name'); await toggle.click();
  const details = view.locator('#project-detail-' + p.project.project_id);
  await expect(details.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect(view.locator('.projects-view')).not.toHaveAttribute('aria-busy', 'true');
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(details.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  const current = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const saved = await page.request.patch(`/api/projects/${p.project.project_id}/management`, {headers, data: {
    operation_id: crypto.randomUUID(), expected_version: current.project.entity_version,
    title: current.project.title, author: current.project.author, description: current.project.description,
    archived: false, processing: {mode: 'batch', batch_size: 11},
  }}); expect(saved.ok()).toBeTruthy();
  await page.route(`**/api/projects/${p.project.project_id}/token-usage?*`, route => route.fulfill({json: {
    totals: {items: 1, coverage: {reported: 1, partial: 0, unknown: 0, not_started: 0},
      tokens: {input_tokens: {reported_tokens: 100, unknown_items: 0}, output_tokens: {reported_tokens: 20, unknown_items: 0}}},
    by_operation: {},
  }}));
  await details.locator('p').first().evaluate(node => getSelection()!.selectAllChildren(node));
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect(details).toContainText('Processing: Batch · 11 passages');
  await expect(details).toContainText('120 reported tokens');
  await page.route('**/api/library/desk?*overview=true*', route => route.fulfill({status: 503, json: {code: 'OFFLINE', message: 'Temporary outage'}}));
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect(view.getByRole('alert')).toContainText('Could not refresh projects');
  await expect(toggle).toBeVisible();
  await page.unroute('**/api/library/desk?*overview=true*');
  await view.getByRole('button', {name: 'Retry', exact: true}).click();
  await expect(view.getByRole('alert')).toBeEmpty();
  await page.setViewportSize({width: 740, height: 950});
  const size = await page.evaluate(() => ({width: innerWidth, page: document.documentElement.scrollWidth}));
  expect(size.page).toBeLessThanOrEqual(size.width);
  await page.screenshot({path: 'test-results/projects-narrow.png'});
  await view.getByRole('button', {name: 'Close Library', exact: true}).click(); await expect(view).toHaveCount(0);
});

test('a pending expanded row finishes loading while paged out', async ({page}) => {
  const p = await open(page);
  const projectIds = [p.project.project_id];
  for (let i = 0; i < 41; i++) {
    const created = await page.request.post('/api/projects', {headers: {...headers, 'X-Operation-Id': crypto.randomUUID()}, data: {
      title: 'Pagination fixture ' + crypto.randomUUID(), text: 'བོད།', auto_process: false,
    }}); expect(created.ok()).toBeTruthy();
    projectIds.push((await created.json()).project.project_id);
  }
  const view = await projectsTable(page, projectIds);
  await expect(view.getByRole('button', {name: 'Next projects', exact: true})).toBeVisible();
  const row = view.locator('tr[data-project]:visible').first(), id = await row.getAttribute('data-project');
  let entered!: () => void, release!: () => void, fulfilled!: () => void;
  const sent = new Promise<void>(resolve => entered = resolve), held = new Promise<void>(resolve => release = resolve);
  const finished = new Promise<void>(resolve => fulfilled = resolve);
  await page.route('**/api/projects/' + id, async route => {const response = await route.fetch(); entered(); await held; await route.fulfill({response}); fulfilled();});
  await row.locator('.projects-name').click(); await sent;
  await view.getByRole('button', {name: 'Next projects', exact: true}).click();
  release(); await finished;
  const detail = view.locator('#project-detail-' + id);
  await expect(detail).toBeHidden();
  await expect(detail).toContainText('Project settings');
  await view.getByRole('button', {name: 'Previous projects', exact: true}).click();
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
});

test('background refresh preserves a focused details retry until focus moves away', async ({page}) => {
  const p = await open(page); await page.clock.install(); const view = await projectsTable(page, [p.project.project_id]);
  const row = await projectRow(view, p.project.project_id);
  let reads = 0;
  await page.route('**/api/projects/' + p.project.project_id, route => {
    reads++;
    return reads === 1 ? route.fulfill({status: 503, json: {code: 'OFFLINE', message: 'Temporary outage'}}) : route.continue();
  });
  await row.locator('.projects-name').click();
  const detail = view.locator('#project-detail-' + p.project.project_id), retry = detail.getByRole('button', {name: 'Retry details', exact: true});
  await retry.focus();
  const refreshed = page.waitForResponse(response => response.url().includes('/library/desk?') && response.url().includes('overview=true'));
  await page.clock.fastForward(15000); await refreshed; await loaded(view);
  await expect(retry).toBeFocused(); expect(reads).toBe(1);
  await view.getByRole('button', {name: 'Refresh', exact: true}).focus();
  await page.clock.fastForward(15000);
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  expect(reads).toBe(2);
});

test('background refresh preserves a selection spanning two project details', async ({page}) => {
  const another = await page.request.post('/__test/alignment/project', {headers}); expect(another.ok()).toBeTruthy();
  const p = await open(page);
  const projectIds = [p.project.project_id, (await another.json()).project.project_id];
  await page.clock.install(); const view = await projectsTable(page, projectIds);
  const rows = view.locator('tr[data-project]:visible'), ids: string[] = [];
  for (let index = 0; index < 2; index++) ids.push((await rows.nth(index).getAttribute('data-project'))!);
  async function describe(id: string, description: string) {
    const current = await (await page.request.get('/api/projects/' + id)).json();
    const saved = await page.request.patch(`/api/projects/${id}/management`, {headers, data: {
      operation_id: crypto.randomUUID(), expected_version: current.project.entity_version,
      title: current.project.title, author: current.project.author, description, archived: current.project.archived,
    }}); expect(saved.ok()).toBeTruthy();
  }
  for (let index = 0; index < ids.length; index++) {
    await describe(ids[index], `Selected project description ${index}`);
    await view.locator(`tr[data-project="${ids[index]}"]`).locator('.projects-name').click();
    await expect(view.locator('#project-detail-' + ids[index])).toContainText(`Selected project description ${index}`);
  }
  await view.getByRole('button', {name: 'Refresh', exact: true}).focus();
  const selected = await page.evaluate(() => {
    const paragraphs = [...document.querySelectorAll('.projects-details p')];
    const first = paragraphs.find(p => p.textContent === 'Selected project description 0')!.firstChild!;
    const last = paragraphs.find(p => p.textContent === 'Selected project description 1')!.firstChild!;
    const range = document.createRange(); range.setStart(first, 0); range.setEnd(last, last.textContent!.length);
    const selection = getSelection()!; selection.removeAllRanges(); selection.addRange(range); return selection.toString();
  });
  for (let index = 0; index < ids.length; index++) await describe(ids[index], `Updated project description ${index}`);
  const refreshed = page.waitForResponse(response => response.url().includes('/library/desk?') && response.url().includes('overview=true'));
  await page.clock.fastForward(15000); await refreshed; await loaded(view);
  await expect(view.locator('.projects-detail [aria-busy="true"]')).toHaveCount(0);
  expect(await page.evaluate(() => getSelection()!.toString())).toBe(selected);
  for (let index = 0; index < ids.length; index++) await expect(view.locator('#project-detail-' + ids[index])).toContainText(`Selected project description ${index}`);
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  for (let index = 0; index < ids.length; index++) await expect(view.locator('#project-detail-' + ids[index])).toContainText(`Updated project description ${index}`);
});

test('refresh replaces the empty state when projects become available', async ({page}) => {
  const p = await open(page);
  const projectIds: string[] = [];
  const view = await projectsTable(page, projectIds);
  await expect(view).toContainText('No projects yet.');
  projectIds.push(p.project.project_id);
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await loaded(view);
  await expect(view.locator('tr[data-project]').first()).toBeVisible();
  await expect(view.locator('.projects-empty')).toHaveCount(0);
});
