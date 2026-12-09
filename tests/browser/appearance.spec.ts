import {chooseProject, goToPassage, menuCommand, openSettings} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';

async function open(page: Page) {
  const response = await page.request.post('/__test/appearance/project?unique=true', {
    headers: {'X-Kanava-Client': 'browser-fixture'}
  });
  expect(response.ok()).toBeTruthy();
  const fixture = await response.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(fixture.project.title));
  await openSettings(page, 'Appearance');
  return fixture.project.project_id as string;
}
async function change(page: Page, key: string, value: string) {
  const result = page.waitForResponse(
    r => r.url().endsWith('/api/appearance/preferences') && r.request().method() === 'PUT'
  );
  const numeric = page.locator(`[data-parameter="${key}"] input[type="number"]`);
  await numeric.fill(value);
  await numeric.press('Tab');
  return result;
}

test('project, reader and publication appearance inherit independently and named presets survive reload', async ({
  page
}) => {
  const project = await open(page);
  const layer = page.getByLabel('Edit appearance for', {exact: true});
  if ((await page.locator('[data-parameter="bo-size"] input[type="number"]').inputValue()) === '28')
    await change(page, 'bo-size', '27');
  expect((await change(page, 'bo-size', '28')).ok()).toBeTruthy();
  await layer.selectOption('project');
  expect((await change(page, 'bo-size', '30')).ok()).toBeTruthy();
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '30px');
  await expect(page.locator('[data-parameter="target-size"] .parameter-origin')).toContainText('Inherited');
  // Appearance is in Settings, over the text: close it to switch views, then reopen it on the new view.
  const reopen = async (view: 'Reader' | 'Editor') => {
    await page.keyboard.press('Escape');
    await expect(page.locator('dialog[open]')).toHaveCount(0);
    await page.getByRole('button', {name: view === 'Reader' ? 'Read' : 'Translate', exact: true}).click();
    await openSettings(page, 'Appearance');
  };
  // The scopes are named for the modes; Editor is the AI role's name alone (#425).
  const scopes = await layer.locator('option').allTextContents();
  expect(scopes).toEqual(expect.arrayContaining(['Translate', 'Read']));
  expect(scopes).not.toContain('Editor');
  expect(scopes).not.toContain('Reader');
  await reopen('Reader');
  await layer.selectOption('reader');
  await change(page, 'bo-size', '32');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '32px');
  // Publication typography has one home, in Publish beside the publication's preview; Settings links to it.
  await reopen('Editor');
  await expect(layer.locator('option[value="publication"]')).toHaveCount(0);
  await page.getByRole('button', {name: 'Open publication typography', exact: true}).click();
  const publish = page.getByRole('region', {name: 'Publish', exact: true});
  await expect(publish).toBeVisible();
  await expect(publish.getByLabel('Edit appearance for', {exact: true})).toHaveCount(0);
  await change(page, 'bo-size', '18');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '30px');
  await expect(publish.frameLocator('iframe').locator('.unit .source').first()).toHaveCSS(
    'font-size',
    '18px'
  );
  await page.getByText('Named presets', {exact: true}).click();
  await page.getByRole('button', {name: 'Create preset', exact: true}).click();
  await page.getByLabel('Preset name', {exact: true}).fill('Pocket edition');
  await page
    .getByRole('dialog', {name: 'New appearance preset', exact: true})
    .getByRole('button', {name: 'Create preset', exact: true})
    .click();
  await page.getByText('Named presets', {exact: true}).click();
  await page.getByRole('button', {name: 'Rename preset', exact: true}).click();
  await page.getByLabel('Preset name', {exact: true}).fill('Pocket reading');
  await page
    .getByRole('dialog', {name: 'Rename appearance preset', exact: true})
    .getByRole('button', {name: 'Rename preset', exact: true})
    .click();
  await page.getByText('Named presets', {exact: true}).click();
  await page.getByRole('button', {name: 'Duplicate preset', exact: true}).click();
  await page
    .getByRole('dialog', {name: 'Duplicate appearance preset', exact: true})
    .getByRole('button', {name: 'Create copy', exact: true})
    .click();
  await expect(page.getByRole('dialog', {name: 'Duplicate appearance preset', exact: true})).toHaveCount(0);
  const context = await (await page.request.get('/api/appearance/context?project_id=' + project)).json();
  expect(context.presets.map((p: {name: string}) => p.name)).toEqual(
    expect.arrayContaining(['Pocket reading', 'Pocket reading copy'])
  );
  // The link reopens Publish, whose typography kept its value; Settings is back on the layer it edited last.
  await page.reload();
  await expect(publish).toBeVisible();
  await publish.getByText('Typography', {exact: true}).click();
  await expect(publish.locator('[data-parameter="bo-size"] input[type="number"]')).toHaveValue('18');
  await openSettings(page, 'Appearance');
  await expect(layer).toHaveValue('reader');
  await layer.selectOption('project');
  await page.getByRole('button', {name: 'Inherit Tibetan Text size', exact: true}).click();
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '28px');
  await page.screenshot({path: 'test-results/appearance-inheritance.png', fullPage: true});
});

test('appearance conflict merges only changed controls and preserves concurrent values', async ({page}) => {
  const project = await open(page);
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  const context = await (await page.request.get('/api/appearance/context?project_id=' + project)).json();
  const remote = await page.request.put('/api/appearance/preferences', {
    headers: {'X-Kanava-Client': 'second-window'},
    data: {
      project_id: project,
      layer: 'project',
      expected_version: context.layers.project.version,
      data: {values: {'bo-size': 33, 'target-size': 23}}
    }
  });
  expect(remote.ok()).toBeTruthy();
  const response = await change(page, 'bo-size', '31');
  expect(response.status()).toBe(409);
  await page.getByRole('button', {name: 'Compare local and saved settings', exact: true}).click();
  await expect(page.locator('.appearance-comparison')).toContainText('33');
  // Keeping local changes saves them again; the saved values are read once that save has answered.
  const kept = page.waitForResponse(
    r => r.url().endsWith('/api/appearance/preferences') && r.request().method() === 'PUT'
  );
  await page.getByRole('button', {name: 'Keep local changes', exact: true}).click();
  expect((await kept).ok()).toBeTruthy();
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '31px');
  await expect(page.locator('.target-text').first()).toHaveCSS('font-size', '23px');
  const saved = await (await page.request.get('/api/appearance/context?project_id=' + project)).json();
  expect(saved.layers.project.data.values).toEqual({'bo-size': 31, 'target-size': 23});
});

test('unsaved appearance recovers after network failure and reload', async ({page}) => {
  const project = await open(page);
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await page.route('**/api/appearance/preferences', route => route.abort());
  const numeric = page.locator('[data-parameter="bo-size"] input[type="number"]');
  await numeric.fill('34');
  await numeric.press('Tab');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '34px');
  await expect(page.locator('#notifications')).toContainText('Failed to fetch');
  await page.reload();
  await openSettings(page, 'Appearance');
  await expect(page.getByLabel('Edit appearance for', {exact: true})).toHaveValue('project');
  await expect(numeric).toHaveValue('34');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '34px');
  await page.unroute('**/api/appearance/preferences');
  const response = await change(page, 'bo-size', '35');
  expect(response.ok()).toBeTruthy();
  const saved = await (await page.request.get('/api/appearance/context?project_id=' + project)).json();
  expect(saved.layers.project.data.values['bo-size']).toBe(35);
});

test('live typography retains the logical scroll anchor and restores the editing caret', async ({page}) => {
  await open(page);
  await page.getByRole('button', {name: 'Close Settings', exact: true}).click();
  await goToPassage(page, 12);
  const editor = page.getByRole('textbox', {name: 'Translation passage 12', exact: true});
  await editor.fill('A precise caret position.');
  await editor.evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 9);
    range.collapse(true);
    const selection = getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
  });
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await page.evaluate(async () => {
    await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})));
  });
  // Compact pairs keep more passages visible: scroll a full screen past the retained caret.
  await page.locator('.text-scroll').evaluate(node => {
    node.scrollTop += node.clientHeight;
  });
  // Settings covers the text, so the passage is found by its label rather than its role.
  await expect
    .poll(() =>
      page
        .locator('[aria-label="Translation passage 12"]')
        .evaluate(
          node =>
            node.getBoundingClientRect().bottom -
            Math.max(
              document.querySelector('.text-scroll')!.getBoundingClientRect().top,
              document.querySelector('.text-scroll .reading-toolbar')?.getBoundingClientRect().bottom ?? 0
            )
        )
    )
    .toBeLessThan(0);
  // Scrolling hydrates virtual rows asynchronously; measure the first visible text once mounted.
  await page.waitForFunction(() => {
    const node = document.querySelector('.text-scroll')!;
    const top = Math.max(
      node.getBoundingClientRect().top,
      node.querySelector('.reading-toolbar')?.getBoundingClientRect().bottom ??
        node.getBoundingClientRect().top
    );
    return [...node.querySelectorAll<HTMLElement>('.segment-row')]
      .find(r => r.getBoundingClientRect().bottom > top + 2)
      ?.querySelector('.source-text')?.firstChild;
  });
  // Retain the text anchor; changing glyph metrics can move its surrounding row box.
  const before = await page.locator('.text-scroll').evaluate(node => {
    const top = Math.max(
      node.getBoundingClientRect().top,
      node.querySelector('.reading-toolbar')?.getBoundingClientRect().bottom ??
        node.getBoundingClientRect().top
    );
    const row = [...node.querySelectorAll<HTMLElement>('.segment-row')].find(
      r => r.getBoundingClientRect().bottom > top + 2
    )!;
    const source = row.querySelector('.source-text')!;
    const range = document.createRange();
    range.setStart(source.firstChild!, 0);
    range.collapse(true);
    return {id: row.dataset.segment, top: range.getBoundingClientRect().top};
  });
  await change(page, 'bo-size', '37');
  const after = await page.locator(`[data-segment="${before.id}"] .source-text`).evaluate(node => {
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.collapse(true);
    return range.getBoundingClientRect().top;
  });
  expect(Math.abs(after - before.top)).toBeLessThan(2);
  await page.keyboard.press('Escape');
  await expect(editor).toBeFocused();
  const caret = await editor.evaluate(node => {
    const s = getSelection()!;
    return {inside: node.contains(s.anchorNode), offset: s.anchorOffset};
  });
  expect(caret).toEqual({inside: true, offset: 9});
});

test('passage heading styles render from retained formatting and bind heading spacing', async ({page}) => {
  await open(page);
  await page.getByRole('button', {name: 'Close Settings', exact: true}).click();
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('The expanse of reality.');
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.hover();
  await row.getByRole('button', {name: 'Passage style', exact: true}).click();
  await page
    .getByRole('menu', {name: 'Passage style', exact: true})
    .getByRole('menuitemradio', {name: 'Heading 2', exact: true})
    .click();
  await expect(row).toHaveAttribute('data-format', 'h2');
  await expect(row.locator('.source-text')).toHaveAttribute('aria-level', '2');
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await page
    .locator('.control-group > summary')
    .filter({hasText: /^Headings$/})
    .click();
  await change(page, 'heading-before', '48');
  await expect(row).toHaveCSS('padding-top', '48px');
  const text = await row.locator('.source-text').textContent();
  expect(text).toBe('ཆོས་ཀྱི་དབྱིངས།');
  await page.reload();
  await expect(page.locator('[data-segment="1"]')).toHaveAttribute('data-format', 'h2');
});

test('portable named preset import, apply and export use the same versioned values', async ({page}) => {
  const project = await open(page);
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await page.getByText('Named presets', {exact: true}).click();
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', {name: 'Import preset', exact: true}).click();
  await (await chooser).setFiles({
    name: 'portable-preset.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({
        schema_version: 1,
        kind: 'kanava-appearance-preset',
        name: 'Portable serif',
        purpose: 'all',
        preferences: {
          schema_version: 1,
          values: {'bo-size': 27, 'target-family': 'EB Garamond'},
          retired_values: {'retained-control': 12}
        }
      })
    )
  });
  await expect(page.getByText('Appearance preset imported.', {exact: true})).toBeVisible();
  await page.getByText('Named presets', {exact: true}).click();
  await page.getByRole('button', {name: 'Apply preset', exact: true}).click();
  await expect(page.locator('.source-text').nth(1)).toHaveCSS('font-size', '27px');
  await expect(page.locator('.target-text').nth(1)).toHaveCSS('font-family', /EB Garamond/);
  await page.getByText('Named presets', {exact: true}).click();
  const downloaded = page.waitForEvent('download');
  await page.getByRole('button', {name: 'Export preset', exact: true}).click();
  const download = await downloaded;
  expect(download.suggestedFilename()).toBe('kanava-preset.json');
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
  const portable = JSON.parse(Buffer.concat(chunks).toString());
  expect(portable.name).toBe('Portable serif');
  expect(portable.preferences.retired_values['retained-control']).toBe(12);
  const context = await (await page.request.get('/api/appearance/context?project_id=' + project)).json();
  expect(context.layers.project.data.values).toEqual({'bo-size': 27, 'target-family': 'EB Garamond'});
});

test('appearance preserves a backwards Tibetan selection when the panel closes', async ({page}) => {
  await open(page);
  await page.getByRole('button', {name: 'Close Settings', exact: true}).click();
  const source = page.locator('.source-text').nth(1);
  await source.evaluate(node => {
    getSelection()!.setBaseAndExtent(node.firstChild!, 10, node.firstChild!, 4);
    document.dispatchEvent(new Event('selectionchange'));
  });
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  await change(page, 'bo-size', '29');
  await page.keyboard.press('Escape');
  const selection = await source.evaluate(node => {
    const s = getSelection()!;
    return {
      anchor: s.anchorOffset,
      focus: s.focusOffset,
      inside: node.contains(s.anchorNode) && node.contains(s.focusNode)
    };
  });
  expect(selection).toEqual({anchor: 10, focus: 4, inside: true});
  await expect(source).toBeFocused();
});
