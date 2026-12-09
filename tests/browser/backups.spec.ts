import {chooseProject, menuCommand, openSettings} from './navigation_helpers';
import {test, expect} from '@playwright/test';

test('GUI backup and portable restore retain an unsent editing session after flush', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  await page.locator('.target-text[contenteditable]').first().fill('A draft retained in a portable backup.');
  await openSettings(page, 'Backups');
  await expect(page.getByText('No successful backup yet.', {exact: true})).toBeVisible();
  const backupResponse = page.waitForResponse(
    r => r.url().endsWith('/api/backups') && r.request().method() === 'POST'
  );
  await page.getByRole('button', {name: 'Back up now', exact: true}).click();
  const backup = await (await backupResponse).json();
  expect(
    (await page.request.post('/__test/backups/run', {headers: {'X-Kanava-Client': 'browser'}})).ok()
  ).toBeTruthy();
  const task = page.locator(`[data-task="${backup.task_id}"]`);
  await expect(task).toContainText('Manual backup · completed');
  const downloaded = page.waitForEvent('download');
  await task.getByRole('link', {name: 'Download portable archive'}).click();
  const download = await downloaded;
  const path = await download.path();
  expect(path).toBeTruthy();
  await page.getByText('Restore a portable archive', {exact: true}).click();
  await page.getByLabel('Archive file', {exact: true}).setInputFiles(path!);
  const restoreResponse = page.waitForResponse(
    r => r.url().endsWith('/api/backups/restore') && r.request().method() === 'POST'
  );
  await page.getByRole('button', {name: 'Restore as a new library', exact: true}).click();
  const restore = await (await restoreResponse).json();
  expect(
    (await page.request.post('/__test/backups/run', {headers: {'X-Kanava-Client': 'browser'}})).ok()
  ).toBeTruthy();
  await expect(page.locator(`[data-task="${restore.task_id}"]`)).toContainText('Restore · completed');
  const restored = await (
    await page.request.post('/__test/restored/' + restore.task_id, {headers: {'X-Kanava-Client': 'browser'}})
  ).json();
  expect(restored.projects.map((p: {title: string}) => p.title)).toContain('Typography and editing fixture');
  expect(restored.drafts.map((d: {data: string}) => JSON.parse(d.data).text)).toContain(
    'A draft retained in a portable backup.'
  );
  expect(restored.jobs.some((j: {state: string}) => j.state === 'paused')).toBeTruthy();
  expect(restored.jobs.every((j: {state: string}) => !['queued', 'running'].includes(j.state))).toBeTruthy();
  await page.screenshot({path: 'test-results/backup-restore.png', fullPage: true});
  await page.reload();
  await openSettings(page, 'Backups');
  await expect(page.locator(`[data-task="${restore.task_id}"]`)).toContainText('Restore · completed');
  expect(errors).toEqual([]);
  // Restore the editable fixture used by the independent research tests.
  await page.getByRole('button', {name: 'Close Settings', exact: true}).click();
  await page.locator('.target-text[contenteditable]').first().fill('Tibetan text.');
  await page.keyboard.press('ControlOrMeta+s');
});

test('background status polling cannot override another window’s backup settings', async ({page}) => {
  await page.goto('/');
  await openSettings(page, 'Backups');
  const original = await (await page.request.get('/api/backups')).json();
  // Another window changes the interval first; this window's edit then saves itself against the older version.
  const changed = await page.request.put('/api/backups/preferences', {
    headers: {'X-Kanava-Client': 'second-window'},
    data: {expected_version: original.version, data: {...original.preferences, interval_minutes: 240}}
  });
  expect(changed.ok()).toBeTruthy();
  const rejected = page.waitForResponse(
    r => r.url().endsWith('/api/backups/preferences') && r.request().method() === 'PUT'
  );
  await page.getByLabel('Interval (minutes)', {exact: true}).fill('120');
  expect((await rejected).status()).toBe(409);
  await expect(page.getByText('Settings changed in another window.', {exact: true})).toBeVisible();
  await expect(page.locator('.bar-save')).toHaveAttribute('data-state', 'failed');
  const current = await (await page.request.get('/api/backups')).json();
  expect(current.preferences.interval_minutes).toBe(240);
});
