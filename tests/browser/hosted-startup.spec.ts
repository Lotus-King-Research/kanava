import {expect, test} from '@playwright/test';

test('hosted startup retries transient reads and opens before uploading recovery', async ({page}) => {
  let recoveryReads = 0, registryReads = 0, recoveryUploads = 0;
  let finishUpload!: () => void;
  const pendingUpload = new Promise<void>(resolve => {finishUpload = resolve;});
  await page.route('http://127.0.0.1:8754/', async route => {
    const response = await route.fetch();
    const html = (await response.text()).replace('<head>', '<head><meta name="kanava-account" content="startup-test">');
    await route.fulfill({response, body: html});
  });
  await page.route('**/api/account/recovery', async route => {
    if (route.request().method() === 'GET') {
      if (++recoveryReads === 1) return route.abort();
      return route.fulfill({json: {entries: []}});
    }
    recoveryUploads++;
    await pendingUpload;
    await route.fulfill({json: {saved: true}});
  });
  await page.route('**/api/appearance/registry', route => {
    if (++registryReads === 1) return route.fulfill({status: 502, body: 'Bad gateway'});
    return route.continue();
  });

  try {
    await page.goto('/');
    await expect(page.getByRole('searchbox', {name: 'Search projects'})).toBeVisible();
    expect(recoveryReads).toBe(2);
    expect(registryReads).toBe(2);
    await expect.poll(() => recoveryUploads).toBe(1);
  } finally {
    finishUpload();
  }
});
