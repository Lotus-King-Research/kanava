import {expect, test} from '@playwright/test';
import {chooseProject, textReady} from './navigation_helpers';

test('hosted startup retries transient reads and opens before uploading recovery', async ({page}) => {
  let recoveryReads = 0,
    registryReads = 0,
    recoveryUploads = 0;
  let finishUpload!: () => void;
  const pendingUpload = new Promise<void>(resolve => {
    finishUpload = resolve;
  });
  let startAppearance!: () => void;
  const appearanceRequested = new Promise<void>(resolve => {
    startAppearance = resolve;
  });
  await page.route('http://127.0.0.1:8754/', async route => {
    const response = await route.fetch();
    const html = (await response.text()).replace(
      '<head>',
      '<head><meta name="kanava-account" content="startup-test">'
    );
    await route.fulfill({response, body: html});
  });
  await page.route('**/api/account/recovery', async route => {
    if (route.request().method() === 'GET') {
      if (++recoveryReads === 1) return route.abort();
      await appearanceRequested;
      return route.fulfill({json: {entries: []}});
    }
    recoveryUploads++;
    await pendingUpload;
    await route.fulfill({json: {saved: true}});
  });
  await page.route('**/api/appearance/registry', route => {
    startAppearance();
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

test('opens the Library, resumes work, and follows a bookmark while the inventory is unavailable', async ({
  page,
  context
}) => {
  const response = await page.request.post('/__test/alignment/project', {
    headers: {'X-Kanava-Client': 'completed-ui-tests'}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const {project, editions} = await response.json();
  const projectId = project.project_id;
  const editionId = editions[0].translation_edition_id;
  let projectReads = 0;
  await context.route(
    url => url.pathname === '/api/projects',
    route => route.fulfill({status: 503})
  );
  await page.route(
    url => url.pathname === `/api/projects/${projectId}`,
    route => {
      if (++projectReads === 1) return route.abort();
      return route.continue();
    }
  );

  await page.goto('/');
  await chooseProject(page, new RegExp(project.title));
  await textReady(page);
  expect(projectReads).toBeGreaterThanOrEqual(2);
  await expect(page.locator('#app')).toHaveAttribute('data-project', projectId);

  await page.goto('/');
  await textReady(page);
  await expect(page.locator('#app')).toHaveAttribute('data-project', projectId);

  const otherTab = await context.newPage();
  const link = new URLSearchParams({project: projectId, edition: editionId, view: 'reader'});
  await otherTab.goto(`/?${link}`);
  await textReady(otherTab);
  await expect(otherTab.locator('#app')).toHaveAttribute('data-project', projectId);
  await expect(otherTab.locator('#app')).toHaveAttribute('data-view', 'reader');
  await expect(otherTab.getByRole('combobox', {name: 'Translation edition'})).toHaveValue(editionId);
});
