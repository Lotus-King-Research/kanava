import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect} from '@playwright/test';

test('processing history pages every run and lazily pages exact stage records', async ({page}) => {
  const project = await (
    await page.request.post('/__test/history/project', {headers: {'X-Kanava-Client': 'history-fixture'}})
  ).json();
  const legacy: string[] = [];
  let stageRequests = 0;
  page.on('request', request => {
    const url = new URL(request.url());
    if (/\/jobs$/.test(url.pathname) || /\/jobs\/[^/]+$/.test(url.pathname)) legacy.push(url.pathname);
    if (url.pathname.endsWith('/steps-page')) stageRequests++;
  });
  // The tokens the runs used are told here, beside them, as one line that opens (weak spots E5).
  const share = (items: number, input: number, output: number, reported: number) => ({
    items,
    coverage: {reported, partial: 0, unknown: items - reported, not_started: 0},
    tokens: {
      input_tokens: {reported_tokens: input, unknown_items: items - reported},
      output_tokens: {reported_tokens: output, unknown_items: items - reported}
    }
  });
  await page.route(`**/api/projects/${project.project.project_id}/token-usage?*`, route =>
    route.fulfill({
      json: {
        totals: share(2, 100, 20, 1),
        by_operation: {translation: share(2, 100, 20, 1)}
      }
    })
  );
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await menuCommand(page, 'Processing');
  await expect(page.locator('.run-card')).toHaveCount(20);
  expect(stageRequests).toBe(0);
  const usage = page.locator('.processing-usage');
  await expect(usage.locator('summary')).toHaveText('Tokens · at least 120');
  await usage.locator('summary').click();
  await expect(usage).toContainText('100 input · 20 output');
  await expect(usage).toContainText('From 2 model attempts: 1 reported their tokens, 1 did not.');
  await expect(usage.locator('.processing-usage-operations li')).toHaveCount(1);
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
  expect(
    new Set(
      await page.locator('.run-card').evaluateAll(nodes => nodes.map(n => (n as HTMLElement).dataset.job))
    ).size
  ).toBe(66);
  // When the bar's status changes, the history reads its runs again in place, and the pages you opened stay.
  const refreshed = page.waitForRequest(request => request.url().includes('/jobs-page?limit='));
  await page.locator('.processing-workbench').dispatchEvent('kanava:processing-updated');
  await refreshed;
  await expect(page.locator('.run-card')).toHaveCount(66);
  await expect(first.locator('.step-status')).toHaveCount(85);
  // It stays current on its own: there is no Refresh button.
  await expect(
    page.getByRole('region', {name: 'Processing', exact: true}).getByRole('button', {name: /Refresh/})
  ).toHaveCount(0);
  expect(legacy).toEqual([]);
});
