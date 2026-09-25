import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect} from '@playwright/test';

test('processing history pages every run and lazily pages exact stage records', async ({page}) => {
  const project = await (await page.request.post('/__test/history/project', {headers: {'X-Kanava-Client': 'history-fixture'}})).json();
  const legacy: string[] = []; let stageRequests = 0;
  page.on('request', request => {
    const url = new URL(request.url());
    if (/\/jobs$/.test(url.pathname) || /\/jobs\/[^/]+$/.test(url.pathname)) legacy.push(url.pathname);
    if (url.pathname.endsWith('/steps-page')) stageRequests++;
  });
  await page.goto('/'); await chooseProject(page, new RegExp(project.project.title));
  await menuCommand(page, 'Processing history');
  await expect(page.locator('.run-card')).toHaveCount(20); expect(stageRequests).toBe(0);
  // One line per run; a run's steps open under it on demand, forty at a time.
  const first = page.locator('.run-card').first();
  await first.getByRole('button', {name: 'Steps', exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(40);
  await first.getByRole('button', {name: 'Earlier steps', exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(80);
  await first.getByRole('button', {name: 'Earlier steps', exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(85);
  await expect(first.getByRole('button', {name: 'Earlier steps', exact: true})).toHaveCount(0);
  for (const count of [40, 60, 66]) {
    await page.getByRole('button', {name: 'Show earlier', exact: true}).click();
    await expect(page.locator('.run-card')).toHaveCount(count);
  }
  expect(new Set(await page.locator('.run-card').evaluateAll(nodes => nodes.map(n => (n as HTMLElement).dataset.job))).size).toBe(66);
  // When the bar's status changes, the history reads its runs again in place, and the pages you opened stay.
  const refreshed = page.waitForRequest(request => request.url().includes('/jobs-page?limit='));
  await page.locator('.processing-workbench').dispatchEvent('kanava:processing-updated'); await refreshed;
  await expect(page.locator('.run-card')).toHaveCount(66); await expect(first.locator('.step-status')).toHaveCount(85);
  // It stays current on its own: there is no Refresh button.
  await expect(page.getByRole('dialog', {name: 'Processing history', exact: true}).getByRole('button', {name: /Refresh/})).toHaveCount(0);
  expect(legacy).toEqual([]);
});
