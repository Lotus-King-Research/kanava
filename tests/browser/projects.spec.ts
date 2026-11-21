import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'projects-test'};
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
  await menuCommand(page, 'Projects');
  const view = page.getByRole('region', {name: 'Projects', exact: true}); await expect(view).toBeVisible();
  await expect(page.getByRole('dialog', {name: 'Projects and editions', exact: true})).toHaveCount(0);
  const row = view.locator(`tr[data-project="${p.project.project_id}"]`);
  await expect(row.locator('td').nth(0)).toHaveText('8 / 8');
  await expect(row.locator('td').nth(1)).toHaveText('8');
  await expect(row.locator('td').nth(2)).toHaveText('0');
  await expect(row.locator('td').nth(3)).toHaveText('1');
  const toggle = row.getByRole('button', {name: p.project.title, exact: true}); await toggle.click();
  const detail = view.locator('#project-detail-' + p.project.project_id);
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await expect(detail).toContainText('No usage recorded');
  await page.screenshot({path: 'test-results/projects-wide.png'});
  await detail.getByRole('button', {name: 'Project and edition settings', exact: true}).click();
  await expect(page.getByRole('dialog', {name: 'Projects and editions', exact: true})).toBeVisible();
  await page.keyboard.press('Escape'); await expect(view).toBeVisible();
  await view.getByRole('button', {name: 'Close projects', exact: true}).click();
  await expect(view).toHaveCount(0); await expect(target).toHaveText('A preserved working draft.');
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('preserved');
  await menuCommand(page, 'Projects and editions');
  await expect(page.getByRole('dialog', {name: 'Projects and editions', exact: true})).toBeVisible();
});

test('the Library button opens Projects from home and from an open text', async ({page}) => {
  await page.goto('/');
  await page.locator('.library-browser').getByRole('button', {name: 'Projects', exact: true}).evaluate(node => {node.click(); node.click();});
  const view = page.getByRole('region', {name: 'Projects', exact: true}); await expect(view).toBeVisible();
  await expect(view.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await page.keyboard.press('Escape'); await expect(view).toHaveCount(0);
  const p = await open(page); await page.locator('.bar-title').click();
  const library = page.getByRole('dialog', {name: 'Library', exact: true});
  await library.getByRole('button', {name: 'Projects', exact: true}).click();
  await expect(library).toHaveCount(0); await expect(view).toBeVisible();
  await view.locator(`tr[data-project="${p.project.project_id}"] button`).click();
  await view.locator('#project-detail-' + p.project.project_id).getByRole('button', {name: 'Open project', exact: true}).click();
  await expect(view).toHaveCount(0); await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
});

test('refresh retains expanded rows, exposes failures, and narrow tables stay inside the work area', async ({page}) => {
  const p = await open(page); await menuCommand(page, 'Projects');
  const view = page.getByRole('region', {name: 'Projects', exact: true});
  const toggle = view.locator(`tr[data-project="${p.project.project_id}"] button`); await toggle.click();
  const details = view.locator('#project-detail-' + p.project.project_id);
  await expect(details.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect(view.locator('.projects-view')).not.toHaveAttribute('aria-busy', 'true');
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(details.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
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
  await view.getByRole('button', {name: 'Close projects', exact: true}).click(); await expect(view).toHaveCount(0);
});
