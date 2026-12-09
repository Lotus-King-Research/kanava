import {test, expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {chooseProject, goToPassage, menuCommand} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'kanava-local-v1'};

test('Processing aligns and accepts imported English unchanged, never offering to translate it', async ({
  page
}) => {
  test.setTimeout(90000);
  // A distinct pinned work from the completed-packages spec, so that spec's drafts stay unaccepted.
  const input = JSON.parse(await readFile('tests/fixtures/completed-work.json', 'utf8'));
  input.manifest.title = 'Imported acceptance fixture';
  input.manifest.source_revision = 'pinned-acceptance-test';
  const response = await page.request.post('/api/completed-packages/import', {
    headers,
    data: {operation_id: 'imported-acceptance-browser', package: input}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const imported = await response.json();
  const drafts = await Promise.all(
    [1, 2].map(
      async sid =>
        (await (await page.request.get(`/api/editions/${imported.edition_id}/segments/${sid}`)).json()).draft
    )
  );
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));

  await page.goto('/');
  await chooseProject(page, 'Imported acceptance fixture');
  await menuCommand(page, 'Processing');
  const region = page.getByRole('region', {name: 'Processing', exact: true});
  const panel = region.getByRole('region', {name: 'Imported English', exact: true});
  await expect(panel).toContainText('0 of 2 passages accepted · 2 waiting');
  await expect(panel).toContainText('source pinned-accep');
  await expect(panel).toContainText(
    'never translates or edits the English, starts AI review, or marks a passage Ready'
  );
  // Imported English is never offered to a translation run.
  await expect(
    region.getByRole('button', {name: 'Translate untranslated passages', exact: true})
  ).toHaveCount(0);

  const started = page.waitForResponse(
    r =>
      r.url().endsWith(`/api/editions/${imported.edition_id}/imported-acceptance`) &&
      r.request().method() === 'POST'
  );
  await panel.getByRole('button', {name: 'Align and accept imported English', exact: true}).click();
  const job = await (await started).json();
  await expect(region.getByRole('region', {name: 'Imported English', exact: true})).toContainText('Waiting');
  const card = region.locator(`[data-job="${job.job_id}"]`);
  await expect(card).toContainText('Alignment');

  // The structural alignment fixture stands in for the model; nothing here is live AI.
  expect(
    (await (await page.request.post('/__test/imported-acceptance/run', {headers})).json()).processed
  ).toBeGreaterThan(0);
  await page.keyboard.press('Escape');
  await menuCommand(page, 'Processing');
  const done = page
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('region', {name: 'Imported English', exact: true});
  await expect(done).toContainText('2 of 2 passages accepted');
  await expect(done.getByRole('button')).toHaveCount(0);
  await expect(page.locator(`[data-job="${job.job_id}"]`)).toContainText('Done');
  await page.keyboard.press('Escape');

  // Not a character changed; the accepted wording says where it came from.
  for (const [index, sid] of [1, 2].entries()) {
    const state = await (
      await page.request.get(`/api/editions/${imported.edition_id}/segments/${sid}`)
    ).json();
    expect(state.head.target_text).toBe(drafts[index].text);
    expect(state.head.origin).toBe('agent');
    expect(state.head.request_id).toBeNull();
    expect(state.ready).toBe(false);
  }
  await page.reload();
  await goToPassage(page, 1);
  const row = page.locator('.pair-row[data-segment="1"]');
  // Accepted, not Ready: the row no longer reads as a draft.
  await expect(row.locator('.passage-state')).toHaveAttribute('aria-label', 'Translated');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  const inspector = page.locator('#passage-inspector');
  // Where the wording came from is part of the passage's story, in History (weak spots Q16).
  await page.getByRole('tab', {name: /^History/}).click();
  await expect(inspector).toContainText(
    'supplied this English unchanged (WORK-1); word links by fixture-aligner'
  );
  // Kanava's own Align and accept saved what it accepted, and History names it so: Kanava, never Agent (#413, #459).
  await expect(inspector.locator('.version-entry').filter({hasText: 'Accepted revision 1'})).toContainText(
    'saved by Kanava'
  );
  await expect(inspector).not.toContainText('Not recorded');
  const jobs = await (await page.request.get(`/api/projects/${imported.project_id}/jobs`)).json();
  expect(jobs.map((item: {kind: string}) => item.kind)).toEqual(['alignment']); // No AI review was started.
  await page.screenshot({path: 'test-results/imported-acceptance.png'});
  expect(errors).toEqual([]);
});

test('a newer Processing refresh that fails never keeps an older finished answer from drawing', async ({
  page
}) => {
  test.setTimeout(90000);
  const input = JSON.parse(await readFile('tests/fixtures/completed-work.json', 'utf8'));
  input.manifest.title = 'Imported refresh fixture';
  input.manifest.source_revision = 'pinned-refresh-test';
  const response = await page.request.post('/api/completed-packages/import', {
    headers,
    data: {operation_id: 'imported-refresh-browser', package: input}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const imported = await response.json();
  expect(
    (
      await page.request.post(`/api/editions/${imported.edition_id}/imported-acceptance`, {
        headers,
        data: {operation_id: 'imported-refresh-first'}
      })
    ).ok()
  ).toBeTruthy();

  await page.goto('/');
  await chooseProject(page, 'Imported refresh fixture');
  await menuCommand(page, 'Processing');
  const panel = page
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('region', {name: 'Imported English', exact: true});
  await expect(panel).toContainText('Waiting');
  // Status reads are answered here: failing by default, or slowly or failing in the order queued.
  let failures = 0;
  const queued: string[] = [];
  await page.route(`**/api/editions/${imported.edition_id}/imported-acceptance`, async route => {
    if (route.request().method() !== 'GET') return route.continue();
    const mode = queued.shift() ?? 'fail';
    if (mode === 'slow') {
      await new Promise(resolve => setTimeout(resolve, 800));
      return route.continue();
    }
    failures += 1;
    return route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({code: 'UNAVAILABLE', message: 'Refresh failed.'})
    });
  });
  expect(
    (await (await page.request.post('/__test/imported-acceptance/run', {headers})).json()).processed
  ).toBe(1);
  // The status poll sees the run finish and refreshes Processing in place; that read fails.
  await expect.poll(() => failures, {timeout: 10000}).toBeGreaterThan(0);
  await expect(panel).toContainText('Waiting');

  // Two refreshes overlap: the first reads the finished run slowly, the second fails at once.
  const before = failures;
  queued.push('slow', 'fail');
  await page.evaluate(() => {
    const workbench = document.querySelector('.processing-workbench')!;
    workbench.dispatchEvent(new CustomEvent('kanava:processing-updated'));
    workbench.dispatchEvent(new CustomEvent('kanava:processing-updated'));
  });
  await expect.poll(() => queued.length).toBe(0);
  expect(failures).toBe(before + 1);
  await expect(panel).toContainText('2 of 2 passages accepted');
  await expect(panel.getByRole('button')).toHaveCount(0);
});

test('a passage whose alignment cannot validate stays a draft with its reason, and the owner retries it', async ({
  page
}) => {
  test.setTimeout(90000);
  const input = JSON.parse(await readFile('tests/fixtures/completed-work.json', 'utf8'));
  input.manifest.title = 'Imported retry fixture';
  input.manifest.source_revision = 'pinned-retry-test';
  const response = await page.request.post('/api/completed-packages/import', {
    headers,
    data: {operation_id: 'imported-retry-browser', package: input}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const imported = await response.json();
  const draft = (await (await page.request.get(`/api/editions/${imported.edition_id}/segments/2`)).json())
    .draft;
  expect(
    (
      await page.request.post(`/api/editions/${imported.edition_id}/imported-acceptance`, {
        headers,
        data: {operation_id: 'imported-retry-first'}
      })
    ).ok()
  ).toBeTruthy();
  // The structural fixture leaves passage 2's alignment invalid on every attempt.
  expect(
    (
      await (
        await page.request.post(`/__test/imported-acceptance/run?broken=2&edition=${imported.edition_id}`, {
          headers
        })
      ).json()
    ).processed
  ).toBe(1);

  await page.goto('/');
  await chooseProject(page, 'Imported retry fixture');
  await menuCommand(page, 'Processing');
  const panel = () =>
    page
      .getByRole('region', {name: 'Processing', exact: true})
      .getByRole('region', {name: 'Imported English', exact: true});
  await expect(panel()).toContainText('1 of 2 passages accepted · 1 needs attention');
  await panel().getByText('Passages left as drafts', {exact: true}).click();
  await expect(panel()).toContainText('Passage 2 (WORK-2): The candidate failed structural validation.');
  const state = await (await page.request.get(`/api/editions/${imported.edition_id}/segments/2`)).json();
  expect(state.head).toBeNull();
  expect(state.draft.text).toBe(draft.text);

  const retried = page.waitForResponse(
    r =>
      r.url().endsWith(`/api/editions/${imported.edition_id}/imported-acceptance`) &&
      r.request().method() === 'POST'
  );
  await panel().getByRole('button', {name: 'Retry the passages that need attention', exact: true}).click();
  expect((await retried).ok()).toBeTruthy();
  expect(
    (await (await page.request.post('/__test/imported-acceptance/run', {headers})).json()).processed
  ).toBe(1);
  await page.keyboard.press('Escape');
  await menuCommand(page, 'Processing');
  await expect(panel()).toContainText('2 of 2 passages accepted');
  await expect(panel().getByRole('button')).toHaveCount(0);
});

// #412: the agent's completed-export, in the app.
test('Processing › Imported English downloads the package as it was imported', async ({page}) => {
  const input = JSON.parse(await readFile('tests/fixtures/completed-work.json', 'utf8'));
  input.manifest.title = 'Imported package download fixture';
  input.manifest.source_revision = 'pinned-download-test';
  const inspected = await (
    await page.request.post('/api/completed-packages/inspect', {headers, data: input})
  ).json();
  const imported = await page.request.post('/api/completed-packages/import', {
    headers,
    data: {operation_id: 'imported-package-download', package: input}
  });
  expect(imported.ok(), await imported.text()).toBeTruthy();

  await page.goto('/');
  await chooseProject(page, 'Imported package download fixture');
  await menuCommand(page, 'Processing');
  const panel = page
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('region', {name: 'Imported English', exact: true});
  const download = page.waitForEvent('download');
  await panel.getByRole('link', {name: 'Download the imported package', exact: true}).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe('Imported package download fixture.json');
  const saved = JSON.parse(await readFile((await file.path())!, 'utf8'));
  // The same package: it inspects to the same identity, so it imports again here or in another library.
  const again = await page.request.post('/api/completed-packages/inspect', {headers, data: saved});
  expect(again.ok(), await again.text()).toBeTruthy();
  expect((await again.json()).package_sha256).toBe(inspected.package_sha256);
});
