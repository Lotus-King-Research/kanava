import {chooseProject} from './navigation_helpers';
import {test, expect} from '@playwright/test';

test('processing history pages every run and lazily pages exact stage records', async ({page}) => {
  const project = await (await page.request.post('/__test/history/project', {headers: {'X-Kanava-Client': 'history-fixture'}})).json();
  const legacy: string[] = []; let stageRequests = 0, summaries = 0;
  page.on('response',response=>{if(response.url().endsWith('/summary'))summaries++;});
  page.on('request', request => {
    const url = new URL(request.url());
    if (/\/jobs$/.test(url.pathname) || /\/jobs\/[^/]+$/.test(url.pathname)) legacy.push(url.pathname);
    if (url.pathname.endsWith('/steps-page')) stageRequests++;
  });
  await page.goto('/'); await chooseProject(page, new RegExp(project.project.title));
  await page.getByRole('button', {name: 'Processing', exact: true}).click();
  await expect(page.locator('.run-card')).toHaveCount(20); expect(stageRequests).toBe(0);
  const first = page.locator('.run-card').first();
  await first.getByText('Stage details', {exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(40);
  await first.getByRole('button', {name: 'Older stage records', exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(80);
  await first.getByRole('button', {name: 'Older stage records', exact: true}).click();
  await expect(first.locator('.step-status')).toHaveCount(85);
  await expect(first.getByRole('button', {name: 'Older stage records', exact: true})).toHaveCount(0);
  for (const count of [40, 60, 66]) {
    await page.getByRole('button', {name: 'Older processing runs', exact: true}).click();
    await expect(page.locator('.run-card')).toHaveCount(count);
  }
  expect(new Set(await page.locator('.run-card').evaluateAll(nodes => nodes.map(n => (n as HTMLElement).dataset.job))).size).toBe(66);
  const baseline=summaries;await expect.poll(()=>summaries).toBeGreaterThan(baseline+1);
  await expect(page.locator('.run-card')).toHaveCount(66);await expect(first.locator('.step-status')).toHaveCount(85);
  await expect(page.locator('.processing-refresh')).toBeVisible();
  expect(legacy).toEqual([]);
});
