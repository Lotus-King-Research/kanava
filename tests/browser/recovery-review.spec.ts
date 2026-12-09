import {test, expect, type Locator, type Page} from '@playwright/test';
import {chooseProject, openProjectSettings, openSettings} from './navigation_helpers';
import {
  headers,
  save,
  fixture,
  project,
  openText,
  restart,
  loseAnswer,
  inspectorWidth,
  editLayer,
  restoreGlobal,
  globalWidth,
  translationParameter,
  appearanceContext,
  numberParameters
} from './recovery_helpers';

/** Later review follow-ups of the recovery and autosave work (#247, #285): inherited appearance, settings forms, identities.
 * Kept apart from recovery-qc.spec.ts so each file fits one CI shard. */
// Review follow-up for #245 (#247).
test('QC #247 a copy kept by the previous version that clears an override stays for its layer, which then clears it', async ({
  page
}) => {
  const p = await project(page),
    pid = p.project.project_id,
    {parameter, value} = await translationParameter(page);
  let context = await appearanceContext(page, pid),
    layer = context.layers.project;
  expect(
    (
      await page.request.put('/api/appearance/preferences', {
        headers,
        data: {
          project_id: pid,
          layer: 'project',
          expected_version: layer.version,
          data: {...layer.data, values: {...layer.data.values, [parameter.key]: value}}
        }
      })
    ).ok()
  ).toBeTruthy();
  context = await appearanceContext(page, pid);
  layer = context.layers.project;
  const key = `kanava-appearance:${context.library_id}:${layer.scope}`,
    values = {...layer.data.values};
  delete values[parameter.key];
  // The version before #221 kept a draft of the project layer that resets the override to the inherited value.
  await editLayer(page, 'editor');
  await page.evaluate(
    ([key, kept]) => localStorage.setItem(key, kept),
    [key, JSON.stringify({version: layer.version, data: {...layer.data, values}, touched: [parameter.key]})]
  );
  await page.reload();
  await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
  // This window's changes to an inherited layer cannot clear an override, so the copy, its only recovery, stays.
  expect(await page.evaluate(key => localStorage.getItem(key), key)).not.toBeNull();
  expect((await appearanceContext(page, pid)).layers.project.data.values[parameter.key]).toBe(value);
  // Editing the layer itself recovers the draft, which clears the override.
  await editLayer(page, 'project');
  await expect
    .poll(async () => (await appearanceContext(page, pid)).layers.project.data.values[parameter.key], {
      timeout: 8000
    })
    .toBeUndefined();
});

test("QC #247 another window switching layers leaves this window's unsaved layer edit to this window", async ({
  page,
  context
}) => {
  const p = await project(page),
    pid = p.project.project_id,
    {parameter, value} = await translationParameter(page);
  const start = await appearanceContext(page, pid),
    key = `kanava-appearance:${start.library_id}:${start.layers.project.scope}`;
  // The second window edits the Editor layer, so the project layer is inherited there.
  const other = await context.newPage();
  await openText(other, p);
  await editLayer(other, 'editor');
  // This window edits the project layer itself, which cannot be saved: the edit waits in the layer's copy.
  await page.route('**/api/appearance/preferences', route =>
    route.request().method() === 'PUT' ? route.abort() : route.continue()
  );
  const settings = await openSettings(page, 'Appearance');
  await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  const failed = page.waitForEvent('requestfailed', request =>
    request.url().endsWith('/api/appearance/preferences')
  );
  const numeric = settings.locator(`[data-parameter="${parameter.key}"] input[type="number"]`);
  await numeric.fill(String(value));
  await numeric.blur();
  await failed;
  // The draft is this window's own copy (#285).
  const own = `${key}:${await page.evaluate(() => sessionStorage.getItem('kanava-client'))}`;
  expect(await page.evaluate(own => localStorage.getItem(own), own)).not.toBeNull();
  // The second window, which cannot save either, edits another layer: the copy is not its to take up.
  await other.route('**/api/appearance/preferences', route =>
    route.request().method() === 'PUT' ? route.abort() : route.continue()
  );
  await editLayer(other, 'global');
  expect(await page.evaluate(own => localStorage.getItem(own), own)).not.toBeNull();
  // Reopened once the library can be reached, this window recovers its edit and saves it.
  await page.unroute('**/api/appearance/preferences');
  page.on('dialog', dialog => dialog.accept());
  await page.reload();
  await expect
    .poll(async () => (await appearanceContext(page, pid)).layers.project.data.values[parameter.key], {
      timeout: 8000
    })
    .toBe(value);
});

test('QC #247 an inherited change that a direct save completed does not come back over a later edit back', async ({
  page
}) => {
  const p = await project(page),
    pid = p.project.project_id,
    original = (await (await page.request.get('/api/appearance/context')).json()).layers.global;
  try {
    // Global holds an inspector width of its own.
    expect(
      (
        await page.request.put('/api/appearance/preferences', {
          headers,
          data: {
            project_id: null,
            layer: 'global',
            expected_version: original.version,
            data: {...original.data, values: {...original.data.values, 'inspector-width': 420}}
          }
        })
      ).ok()
    ).toBeTruthy();
    await page.reload();
    await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    await editLayer(page, 'editor');
    // The inherited width saves to Global, which cannot be reached: the change waits in this window's copy.
    await page.route('**/api/appearance/preferences', route =>
      route.request().method() === 'PUT' ? route.abort() : route.continue()
    );
    const failed = page.waitForEvent('requestfailed', request =>
      request.url().endsWith('/api/appearance/preferences')
    );
    await inspectorWidth(page, 470);
    await failed;
    await page.keyboard.press('Escape');
    // Reopened editing Global itself, the change is passed over there.
    const {library_id} = await (await page.request.get('/api/appearance/context')).json();
    await page.evaluate(
      key => localStorage.setItem(key, 'global'),
      `kanava-appearance-scope:${library_id}:${pid}`
    );
    page.on('dialog', dialog => dialog.accept());
    await page.reload();
    await expect(page.locator('.text-scroll[data-mounted="true"]')).toBeVisible();
    await page.unroute('**/api/appearance/preferences');
    // Global itself is set to that width, saved, and set back.
    const saved = () =>
      page.waitForResponse(
        response =>
          response.url().endsWith('/api/appearance/preferences') &&
          response.request().method() === 'PUT' &&
          response.ok()
      );
    let done = saved();
    await inspectorWidth(page, 470);
    await done;
    expect(await globalWidth(page)).toBe(470);
    done = saved();
    await page
      .getByRole('region', {name: 'Settings', exact: true})
      .getByLabel('Inspector width', {exact: true})
      .evaluate(node => {
        const range = node as HTMLInputElement;
        range.value = '420';
        range.dispatchEvent(new Event('input', {bubbles: true}));
      });
    await done;
    expect(await globalWidth(page)).toBe(420);
    await page.keyboard.press('Escape');
    // Editing another layer inherits Global again; the change the direct save completed stays done.
    await editLayer(page, 'editor');
    await page.waitForTimeout(1500);
    expect(await globalWidth(page)).toBe(420);
  } finally {
    await page.unroute('**/api/appearance/preferences');
    await restoreGlobal(page, original);
  }
});

test('QC #247 a name the library trimmed keeps the newer unsaved name when reopening sends its request without an answer', async ({
  page,
  context
}) => {
  const p = await project(page, 'source'),
    sid = p.source_edition.source_edition_id,
    settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Source name', {exact: true});
  // The rename applies, trimmed, but its answer is lost; then the library cannot be reached for the newer name.
  const lost = await loseAnswer(page, `**/api/source-editions/${sid}`, 'PATCH');
  await name.fill('  Spaced source name  ');
  await name.blur();
  await expect(save(page)).toHaveText('Not saved');
  expect(lost()).toBe(200);
  await page.route(`**/api/source-editions/${sid}`, route =>
    route.request().method() === 'PATCH' ? route.abort() : route.fallback()
  );
  await name.fill('Newer source name');
  await name.blur();
  await expect(save(page)).toHaveText('Not saved');
  // Reopened, the rename sent again goes unanswered once, and is answered when sent again.
  const fresh = await restart(context);
  let calls = 0;
  await fresh.route(`**/api/source-editions/${sid}`, route =>
    route.request().method() === 'PATCH' && ++calls === 1 ? route.abort() : route.continue()
  );
  await openText(fresh, p);
  const reopened = await openProjectSettings(fresh, 'Sources');
  await expect(reopened.getByLabel('Source name', {exact: true})).toHaveValue('Newer source name');
  await expect
    .poll(
      async () =>
        (await (await fresh.request.get(`/api/projects/${p.project.project_id}`)).json()).source_editions[0]
          .name
    )
    .toBe('Newer source name');
  await expect(save(fresh)).toHaveText('Saved');
});

test('QC #247 an older answer sent again never puts its edition name back for Archive edition to send', async ({
  page,
  context
}) => {
  const p = await project(page),
    pid = p.project.project_id;
  const current = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const editions = (await (await page.request.get(`/api/projects/${pid}`)).json()).editions as {
    translation_edition_id: string;
  }[];
  const eid = editions.find(edition => edition.translation_edition_id !== current)!.translation_edition_id;
  const item = (settings: Locator) => settings.locator(`[data-edition="${eid}"]`);
  let settings = await openProjectSettings(page, 'Editions');
  const lost = await loseAnswer(page, `**/api/editions/${eid}`, 'PATCH');
  const first = item(settings).getByLabel('Edition name', {exact: true});
  await first.fill('First window name');
  await first.blur();
  await expect(save(page)).toHaveText('Not saved');
  expect(lost()).toBe(200);
  // Another window, opened after that rename applied, renames the edition again.
  const other = await context.newPage();
  await openText(other, p);
  const second = item(await openProjectSettings(other, 'Editions')).getByLabel('Edition name', {exact: true});
  await second.fill('Second window name');
  await second.blur();
  await expect(save(other)).toHaveText('Saved');
  await other.close();
  const fresh = await restart(context);
  await openText(fresh, p);
  settings = await openProjectSettings(fresh, 'Editions');
  await expect(item(settings).getByLabel('Edition name', {exact: true})).toHaveValue('Second window name');
  await expect(save(fresh)).toHaveText('Saved');
  await expect(item(settings).locator('h4')).toHaveText('Second window name');
  // Archiving sends the name the edition has now.
  await item(settings).getByRole('button', {name: 'Archive edition', exact: true}).click();
  await fresh
    .getByRole('dialog', {name: 'Archive this edition?', exact: true})
    .getByRole('button', {name: 'Archive edition', exact: true})
    .click();
  await expect
    .poll(
      async () =>
        (await (await fresh.request.get(`/api/projects/${pid}`)).json()).editions.find(
          (edition: {translation_edition_id: string}) => edition.translation_edition_id === eid
        )?.archived
    )
    .toBe(true);
  expect(
    (await (await fresh.request.get(`/api/projects/${pid}`)).json()).editions.find(
      (edition: {translation_edition_id: string}) => edition.translation_edition_id === eid
    ).name
  ).toBe('Second window name');
});

test('QC #247 a request sent again after reopening timed out never holds up later backup-preference saves', async ({
  page
}) => {
  test.setTimeout(60000);
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const status = await (await page.request.get('/api/backups')).json(),
    values = {
      ...status.preferences,
      interval_minutes: status.preferences.interval_minutes === 120 ? 180 : 120
    };
  await page.evaluate(
    ([key, value]) => localStorage.setItem(key, value),
    [
      `kanava-settings:backups:${status.library}`,
      JSON.stringify({
        base: status.preferences,
        version: status.version,
        values,
        attempt: {
          values,
          version: status.version,
          request: {data: {schema_version: 1, ...values}, expected_version: status.version},
          operation: crypto.randomUUID()
        }
      })
    ]
  );
  // The library answers neither the request sent again on reopening nor the one right after.
  let stalled = 0;
  await page.route('**/api/backups/preferences', route => {
    if (++stalled > 2) return route.continue();
  });
  try {
    const settings = await openSettings(page, 'Backups'),
      interval = settings.getByLabel('Interval (minutes)', {exact: true});
    await expect(interval).toBeEnabled({timeout: 15000});
    // That one gives up in time too, so the save after it is not held up behind it.
    await expect(save(page)).toHaveText('Not saved', {timeout: 15000});
    await interval.fill('240');
    await interval.blur();
    await expect(save(page)).toHaveText('Saved');
    await expect
      .poll(async () => (await (await page.request.get('/api/backups')).json()).preferences.interval_minutes)
      .toBe(240);
  } finally {
    // Requests held unanswered may still arrive once released, so the preferences are put back until that holds.
    await page.unroute('**/api/backups/preferences');
    for (let attempt = 0; attempt < 5; attempt++) {
      const now = await (await page.request.get('/api/backups')).json();
      if (
        (
          await page.request.put('/api/backups/preferences', {
            headers,
            data: {data: status.preferences, expected_version: now.version}
          })
        ).ok()
      )
        break;
      await page.waitForTimeout(300);
    }
  }
});

test('QC #247 moving the identities the previous version listed never lowers a newer time recorded meanwhile', async ({
  page,
  context
}) => {
  await page.goto('/');
  await page.waitForFunction(() => sessionStorage.getItem('kanava-client'));
  // Two identities no window holds; the previous version's list has the first at an older time than the second.
  const newest = crypto.randomUUID(),
    older = crypto.randomUUID(),
    now = Date.now();
  await page.evaluate(
    ([newest, older, now]) => {
      localStorage.setItem('kanava-clients', JSON.stringify({[newest]: Number(now) - 60000}));
      localStorage.setItem('kanava-client-seen::' + older, String(Number(now) - 30000));
    },
    [newest, older, String(now)]
  );
  // While the next window moves that list and looks the first identity up, the window holding it records a newer time.
  await context.addInitScript(
    ([newest, at]) => {
      const getItem = Storage.prototype.getItem;
      let raced = false;
      Storage.prototype.getItem = function (name: string) {
        const value = getItem.call(this, name);
        if (!raced && name.startsWith('kanava-client-') && name.endsWith(':' + newest)) {
          raced = true;
          localStorage.setItem('kanava-client-seen::' + newest, at);
        }
        return value;
      };
    },
    [newest, String(now - 10000)]
  );
  const fresh = await context.newPage();
  await fresh.goto('/');
  await fresh.waitForFunction(() => sessionStorage.getItem('kanava-client'));
  // The newer time stands, so the new window takes up that identity, the most recently used.
  expect(await fresh.evaluate(() => sessionStorage.getItem('kanava-client'))).toBe(newest);
});

// Review follow-up for #265 (#285).
test("QC #285 this window's draft of a layer it edited outranks its older unsaved change to that layer", async ({
  page
}) => {
  const p = await project(page),
    pid = p.project.project_id,
    start = await (await page.request.get('/api/appearance/context')).json(),
    original = start.layers.global;
  const scope = `kanava-appearance-scope:${start.library_id}:${pid}`,
    text = page.locator('.text-scroll[data-mounted="true"]');
  const unreachable = () =>
    page.route('**/api/appearance/preferences', route =>
      route.request().method() === 'PUT' ? route.abort() : route.continue()
    );
  const failure = () =>
    page.waitForEvent('requestfailed', request => request.url().endsWith('/api/appearance/preferences'));
  try {
    // Global holds an inspector width of its own.
    expect(
      (
        await page.request.put('/api/appearance/preferences', {
          headers,
          data: {
            project_id: null,
            layer: 'global',
            expected_version: original.version,
            data: {...original.data, values: {...original.data.values, 'inspector-width': 420}}
          }
        })
      ).ok()
    ).toBeTruthy();
    await page.reload();
    await expect(text).toBeVisible();
    await editLayer(page, 'editor');
    // The library cannot be reached: an inherited change of the width waits in this window's copy.
    await unreachable();
    let failed = failure();
    await inspectorWidth(page, 470);
    await failed;
    await page.keyboard.press('Escape');
    // Reopened editing Global itself, the width is changed again there, and that draft cannot be saved either.
    page.on('dialog', dialog => dialog.accept());
    await page.evaluate(scope => localStorage.setItem(scope, 'global'), scope);
    await page.reload();
    await expect(text).toBeVisible();
    failed = failure();
    await inspectorWidth(page, 480);
    await failed;
    await page.keyboard.press('Escape');
    // Reopened editing Editor, Global is inherited again: the newer draft is what this window keeps and, once the library
    // can be reached, saves.
    await page.evaluate(scope => localStorage.setItem(scope, 'editor'), scope);
    await page.reload();
    await expect(text).toBeVisible();
    await page.unroute('**/api/appearance/preferences');
    await page.reload();
    await expect(text).toBeVisible();
    await expect.poll(() => globalWidth(page), {timeout: 8000}).toBe(480);
  } finally {
    await page.unroute('**/api/appearance/preferences');
    await restoreGlobal(page, original);
  }
});

test("QC #285 a second window editing the same layer neither takes up nor removes this window's unsaved draft", async ({
  page,
  context
}) => {
  const p = await project(page),
    [mine, theirs] = await numberParameters(page);
  const control = (settings: Locator, key: string) =>
    settings.locator(`[data-parameter="${key}"] input[type="number"]`);
  // This window edits the project layer itself; the library cannot be reached, so the edit waits in its draft.
  await page.route('**/api/appearance/preferences', route =>
    route.request().method() === 'PUT' ? route.abort() : route.continue()
  );
  const settings = await openSettings(page, 'Appearance');
  await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  const shown = await control(settings, mine.key).inputValue(),
    failed = page.waitForEvent('requestfailed', request =>
      request.url().endsWith('/api/appearance/preferences')
    );
  await control(settings, mine.key).fill(String(mine.value));
  await control(settings, mine.key).blur();
  await failed;
  // A second window edits the same layer: it shows the saved value, not this window's draft, and saves a change of its own.
  const other = await context.newPage();
  await openText(other, p);
  const second = await openSettings(other, 'Appearance');
  await second.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await expect(control(second, mine.key)).toHaveValue(shown);
  const saved = other.waitForResponse(
    response =>
      response.url().endsWith('/api/appearance/preferences') &&
      response.request().method() === 'PUT' &&
      response.ok()
  );
  await control(second, theirs.key).fill(String(theirs.value));
  await control(second, theirs.key).blur();
  await saved;
  await other.close();
  // Reopened, this window still has its draft, now to compare with what the second window saved.
  await page.unroute('**/api/appearance/preferences');
  page.on('dialog', dialog => dialog.accept());
  await page.reload();
  const reopened = await openSettings(page, 'Appearance');
  await expect(control(reopened, mine.key)).toHaveValue(String(mine.value));
  await expect(
    reopened.getByText('Recovered local changes conflict with saved settings. Compare before applying.', {
      exact: true
    })
  ).toBeVisible();
});

test('QC #285 an edit made while a request sent again goes unanswered is sent once the library answers', async ({
  page
}) => {
  test.setTimeout(60000);
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const status = await (await page.request.get('/api/backups')).json(),
    values = {
      ...status.preferences,
      interval_minutes: status.preferences.interval_minutes === 120 ? 180 : 120
    };
  await page.evaluate(
    ([key, value]) => localStorage.setItem(key, value),
    [
      `kanava-settings:backups:${status.library}`,
      JSON.stringify({
        base: status.preferences,
        version: status.version,
        values,
        attempt: {
          values,
          version: status.version,
          request: {data: {schema_version: 1, ...values}, expected_version: status.version},
          operation: crypto.randomUUID()
        }
      })
    ]
  );
  // The library answers neither the request sent again on reopening nor the one right after, then answers again.
  let stalled = 0;
  await page.route('**/api/backups/preferences', route => {
    if (++stalled > 2) return route.continue();
  });
  try {
    const settings = await openSettings(page, 'Backups'),
      interval = settings.getByLabel('Interval (minutes)', {exact: true});
    await expect(interval).toBeEnabled({timeout: 15000});
    // An edit made while the second goes unanswered waits for it, and is sent once that one gives up.
    await interval.fill('300');
    await interval.blur();
    await expect
      .poll(
        async () => (await (await page.request.get('/api/backups')).json()).preferences.interval_minutes,
        {timeout: 25000}
      )
      .toBe(300);
    await expect(save(page)).toHaveText('Saved');
  } finally {
    await page.unroute('**/api/backups/preferences');
    for (let attempt = 0; attempt < 5; attempt++) {
      const now = await (await page.request.get('/api/backups')).json();
      if (
        (
          await page.request.put('/api/backups/preferences', {
            headers,
            data: {data: status.preferences, expected_version: now.version}
          })
        ).ok()
      )
        break;
      await page.waitForTimeout(300);
    }
  }
});

test("QC #285 a rename the library kept with a byte order mark is not mistaken for another window's rename without it", async ({
  page,
  context
}) => {
  const p = await project(page, 'source'),
    pid = p.project.project_id,
    sid = p.source_edition.source_edition_id,
    settings = await openProjectSettings(page, 'Sources');
  const name = settings.getByLabel('Source name', {exact: true}),
    source = async () => (await (await page.request.get(`/api/projects/${pid}`)).json()).source_editions[0];
  // The rename applies, the library keeping its leading U+FEFF, but the answer is lost.
  const lost = await loseAnswer(page, `**/api/source-editions/${sid}`, 'PATCH');
  await name.fill('\uFEFFFirst source name');
  await name.blur();
  await expect(save(page)).toHaveText('Not saved');
  expect(lost()).toBe(200);
  expect((await source()).name).toBe('\uFEFFFirst source name');
  // Another window renames it without the mark; then this window, which cannot reach the library, renames it again.
  expect(
    (
      await page.request.patch(`/api/source-editions/${sid}`, {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          expected_revision: (await source()).entity_version,
          name: 'First source name'
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.route(`**/api/source-editions/${sid}`, route =>
    route.request().method() === 'PATCH' ? route.abort() : route.fallback()
  );
  await name.fill('Newer source name');
  await name.blur();
  await expect(save(page)).toHaveText('Not saved');
  // Reopened, the rename sent again goes unanswered once: the name shown is the other window's, which stands.
  const fresh = await restart(context);
  let calls = 0;
  await fresh.route(`**/api/source-editions/${sid}`, route =>
    route.request().method() === 'PATCH' && ++calls === 1 ? route.abort() : route.continue()
  );
  await openText(fresh, p);
  const reopened = await openProjectSettings(fresh, 'Sources');
  await expect(reopened.getByLabel('Source name', {exact: true})).toHaveValue('First source name');
  await expect(fresh.locator('#notifications')).toContainText(
    'Changed in another window, so unsaved changes here were not recovered: Source name.'
  );
  await expect(save(fresh)).toHaveText('Saved');
  expect((await source()).name).toBe('First source name');
});
