import {chooseProject, openProjectSettings, settingsSection} from './navigation_helpers';
import {test, expect} from '@playwright/test';

/** A project's settings are the Project group of the one Settings place: one section at a time, the editions' glossary
 * and guidelines opened as Settings' child, and both ways of adding editions. */
test('Project settings holds the project, its processing, sources, editions and archive', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})
  ).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const settings = await openProjectSettings(page);
  await expect(
    settings.getByRole('group', {name: 'Project', exact: true}).locator('.settings-link')
  ).toHaveText(['General', 'Processing', 'Sources', 'Editions']);
  await expect(
    settings.getByRole('group', {name: 'Library', exact: true}).locator('.settings-link')
  ).toHaveText(['Dictionaries', 'Backups']);
  await expect(
    settings.getByRole('group', {name: 'AI models', exact: true}).locator('.settings-link')
  ).toHaveText(['Models', 'Connections']);
  await expect(
    settings.getByRole('group', {name: 'Personal', exact: true}).locator('.settings-link')
  ).toHaveText(['Appearance', 'Workspace', 'Keyboard shortcuts']);
  await expect(settings.locator('.settings-heading:visible')).toHaveText(['General', 'Archive']);
  await settingsSection(settings, 'Processing');
  const processing = settings.getByRole('region', {name: 'Processing', exact: true});
  await expect(processing.getByLabel('Processing mode', {exact: true})).toBeVisible();
  // How closely every automatic step keeps the English to the Tibetan's words, saved with the project.
  const approach = processing.getByLabel('Translation approach', {exact: true});
  await expect(approach).toHaveValue('balanced');
  const chosen = page.waitForResponse(
    response => response.url().endsWith('/management') && response.request().method() === 'PATCH'
  );
  await approach.selectOption('word');
  expect((await (await chosen).json()).approach).toBe('word');
  await expect(processing.getByRole('switch')).toHaveText([
    'Auto-translate',
    'Auto-review',
    'Auto-fix',
    'Final edit',
    'Prepare for sign-off'
  ]);
  await expect(processing.getByText('Reference dictionaries for agents', {exact: true})).toBeVisible();
  await settingsSection(settings, 'Sources');
  await expect(
    settings.getByRole('region', {name: 'Sources', exact: true}).locator('.source-edition-entry')
  ).toHaveCount(1);

  // Each edition shows its glossary and guidelines and opens them for that edition, as Settings' child.
  await settingsSection(settings, 'Editions');
  const editions = settings.getByRole('region', {name: 'Editions', exact: true}),
    items = editions.locator('.settings-item');
  await expect(items.first()).toContainText('Glossary & guidelines');
  const open = await page.evaluate(
    () => (document.querySelector('[aria-label="Translation edition"]') as HTMLSelectElement | null)?.value
  );
  const other = editions
    .locator(`.settings-item:not([data-edition="${open}"])`)
    .filter({has: page.getByRole('button', {name: 'Edit glossary', exact: true})})
    .first();
  const id = await other.getAttribute('data-edition');
  expect(id).not.toBe(open);
  await other.getByRole('button', {name: 'Edit glossary', exact: true}).click();
  const glossary = page.getByRole('region', {name: 'Glossary', exact: true});
  await expect(glossary).toBeVisible();
  await expect(glossary.getByRole('button', {name: 'Back to Settings', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(glossary).toHaveCount(0);
  await expect(editions).toBeVisible();
  await expect(page.getByLabel('Translation edition', {exact: true})).toHaveValue(id!);

  // Add edition adds one edition under its own name; Add language adds a language's one translation.
  const count = await items.count();
  await editions.getByRole('button', {name: 'Add edition…', exact: true}).click();
  const edition = page.getByRole('dialog', {name: 'Add edition', exact: true});
  await edition.getByLabel('Name', {exact: true}).fill('Study edition');
  const added = page.waitForResponse(
    r => r.url().endsWith(`/projects/${p.project.project_id}/editions`) && r.request().method() === 'POST'
  );
  await edition.getByRole('button', {name: 'Create edition', exact: true}).click();
  expect((await added).ok()).toBeTruthy();
  await expect(editions.getByRole('heading', {name: 'Study edition', exact: true})).toBeVisible();
  await expect(items).toHaveCount(count + 1);
  await editions.getByRole('button', {name: 'Add language…', exact: true}).click();
  const language = page.getByRole('dialog', {name: 'Add language', exact: true});
  await language.getByLabel('Language tag', {exact: true}).fill('fr');
  const languages = page.waitForResponse(
    r => r.url().endsWith(`/projects/${p.project.project_id}/languages`) && r.request().method() === 'POST'
  );
  await language.getByRole('button', {name: 'Add language', exact: true}).click();
  const result = await (await languages).json();
  expect(
    result.editions.map((e: {name: string; target_language: string}) => [e.name, e.target_language])
  ).toEqual([['Translation', 'fr']]);
  await expect(items).toHaveCount(count + 2);
  // The new language's translation is listed with its language.
  await expect(
    items.filter({has: page.getByRole('heading', {name: 'Translation', exact: true})}).locator('p.muted')
  ).toHaveText(['en', 'fr']);
  expect(errors).toEqual([]);
});

/** Two pipeline switches pressed before the first write returns save in order, so the project's next save sends the
 * newest version and does not conflict (#146). */
test('pipeline switches pressed quickly save in order, and the project then saves without a conflict', async ({
  page
}) => {
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})
  ).json();
  // The first pipeline write's answer is held back, so a second press would be answered first.
  let writes = 0;
  const conflicts: string[] = [];
  await page.route('**/api/projects/*/pipeline', async route => {
    const response = await route.fetch();
    if (writes++ === 0) await new Promise(resolve => setTimeout(resolve, 700));
    await route.fulfill({response});
  });
  page.on('response', response => {
    if (response.status() === 409) conflicts.push(response.url());
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const settings = await openProjectSettings(page, 'Processing'),
    processing = settings.getByRole('region', {name: 'Processing', exact: true});
  const final = processing.getByRole('switch', {name: 'Final edit', exact: true}),
    fix = processing.getByRole('switch', {name: 'Auto-fix', exact: true});
  await final.click();
  await fix.click();
  await expect(final).toHaveAttribute('aria-checked', 'true');
  await expect(fix).toHaveAttribute('aria-checked', 'true');
  const saved = page.waitForResponse(
    response => response.url().endsWith('/management') && response.request().method() === 'PATCH'
  );
  await settingsSection(settings, 'General');
  await settings.getByLabel('Title', {exact: true}).first().fill(`${p.project.title} renamed`);
  expect((await saved).ok()).toBe(true);
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  expect(detail.pipeline.final_edit).toBe(true);
  expect(detail.pipeline.auto_fix).toBe(true);
  expect(detail.project.title).toBe(`${p.project.title} renamed`);
  expect(conflicts).toEqual([]);
});

/** A setting that saves while Auto-fix's switch is still being written sends the switch's new value, so the project's
 * save never turns Auto-fix back (#152). */
test('a setting saved while Auto-fix is being switched keeps Auto-fix as switched', async ({page}) => {
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})
  ).json();
  // Auto-fix's answer is held back long enough for the title's autosave to start meanwhile.
  await page.route('**/api/projects/*/pipeline', async route => {
    const response = await route.fetch();
    await new Promise(resolve => setTimeout(resolve, 1500));
    await route.fulfill({response});
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const settings = await openProjectSettings(page, 'Processing');
  const fix = settings
    .getByRole('region', {name: 'Processing', exact: true})
    .getByRole('switch', {name: 'Auto-fix', exact: true});
  await expect(fix).toHaveAttribute('aria-checked', 'false');
  const saved = page.waitForResponse(
    response => response.url().endsWith('/management') && response.request().method() === 'PATCH'
  );
  await fix.click();
  await settingsSection(settings, 'General');
  await settings.getByLabel('Title', {exact: true}).first().fill(`${p.project.title} while switching`);
  const request = (await saved).request();
  expect(request.postDataJSON().auto_fix.enabled).toBe(true);
  await settingsSection(settings, 'Processing');
  await expect(fix).toHaveAttribute('aria-checked', 'true');
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  expect(detail.pipeline.auto_fix).toBe(true);
  expect(detail.project.auto_fix.enabled).toBe(true);
  expect(detail.project.title).toBe(`${p.project.title} while switching`);
});

test('source selection waits for a pending pipeline change and project autosave', async ({page}) => {
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})
  ).json();
  const project = p.project.project_id,
    conflicts: string[] = [];
  let release!: () => void, started!: () => void, completed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/api/projects/${project}/pipeline`, async route => {
    const response = await route.fetch();
    started();
    await held;
    try {
      await route.fulfill({response});
    } finally {
      completed();
    }
  });
  page.on('response', response => {
    if (response.status() === 409) conflicts.push(response.url());
  });
  try {
    await page.goto('/');
    await chooseProject(page, new RegExp(p.project.title));
    const settings = await openProjectSettings(page, 'Processing');
    await settings
      .getByRole('region', {name: 'Processing', exact: true})
      .getByRole('switch', {name: 'Auto-fix', exact: true})
      .click();
    await requested;
    await settingsSection(settings, 'General');
    await settings.getByLabel('Title', {exact: true}).first().fill(`${p.project.title} edited`);
    const selected = page.waitForResponse(
      response => response.url().endsWith(`/projects/${project}`) && response.request().method() === 'PATCH'
    );
    await settingsSection(settings, 'Sources');
    await settings.getByRole('button', {name: 'Show this source', exact: true}).click();
    release();
    await done;
    expect((await selected).ok()).toBeTruthy();
    await expect
      .poll(async () => (await (await page.request.get(`/api/projects/${project}`)).json()).project.title)
      .toBe(`${p.project.title} edited`);
    expect(conflicts).toEqual([]);
  } finally {
    release();
    await done;
    await page.unroute(`**/api/projects/${project}/pipeline`);
  }
});

test('edits made while source selection is in flight use the updated version', async ({page}) => {
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'settings-tests'}})
  ).json();
  const project = p.project.project_id,
    conflicts: string[] = [];
  let release!: () => void, started!: () => void, completed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/api/projects/${project}`, async route => {
    if (route.request().method() !== 'PATCH') {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    started();
    await held;
    try {
      await route.fulfill({response});
    } finally {
      completed();
    }
  });
  page.on('response', response => {
    if (response.status() === 409) conflicts.push(response.url());
  });
  try {
    await page.goto('/');
    await chooseProject(page, new RegExp(p.project.title));
    const settings = await openProjectSettings(page, 'Sources');
    await settings.getByRole('button', {name: 'Show this source', exact: true}).click();
    await requested;
    const saved = page.waitForResponse(
      response => response.url().endsWith('/management') && response.request().method() === 'PATCH'
    );
    await settingsSection(settings, 'General');
    await settings.getByLabel('Title', {exact: true}).first().fill(`${p.project.title} after selection`);
    await page.waitForTimeout(800);
    release();
    await done;
    expect((await saved).ok()).toBeTruthy();
    await expect
      .poll(async () => (await (await page.request.get(`/api/projects/${project}`)).json()).project.title)
      .toBe(`${p.project.title} after selection`);
    expect(conflicts).toEqual([]);
  } finally {
    release();
    await done;
    await page.unroute(`**/api/projects/${project}`);
  }
});
