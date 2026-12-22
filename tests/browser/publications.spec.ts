import {chooseProject, menuCommand} from './navigation_helpers';
import {openPublish, restoreHouse, selectView} from './view_helpers';
import {test, expect} from '@playwright/test';
import {writeFile} from 'node:fs/promises';

test.afterEach(async ({page}) => {
  await restoreHouse(page);
});

test('returning from Publish through another text mode restores the inspector', async ({page}) => {
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
  await page.keyboard.press('ControlOrMeta+Alt+r');
  const inspector = page.locator('#passage-inspector');
  await expect(inspector).toBeVisible();
  await openPublish(page);
  await expect(inspector).toBeHidden();
  await selectView(page, 'reader');
  await expect(inspector).toBeVisible();
});

test('changing edition while Publish is hidden starts the live preview again at the beginning', async ({
  page
}) => {
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const starts: number[] = [];
  // Two pages of tall passages: the second comes only as the reader nears the end of the first.
  await page.route('**/publication-preview?*', async route => {
    const url = new URL(route.request().url()),
      start = Number(url.searchParams.get('start'));
    if (url.searchParams.get('limit') === '30') starts.push(start);
    const units = Array.from(
      {length: 30},
      (_, index) =>
        `<section class="unit" id="unit-${start + index + 1}">Passage ${start + index + 1}</section>`
    ).join('');
    await route.fulfill({
      json: {
        html: `<html><head><style>.unit{height:400px}</style></head><body><article>${units}<details class="provenance"></details></article></body></html>`,
        total_units: 60,
        shown_units: 30,
        next_start: start ? null : 30,
        diagnostics: []
      }
    });
  });
  const view = await openPublish(page);
  await expect(view.getByText('Unsaved · passages 1–30 of 60', {exact: true})).toBeVisible();
  const preview = page.frameLocator('iframe.publication-preview');
  await preview.locator('#unit-30').scrollIntoViewIfNeeded();
  await expect(view.getByText('Unsaved · passages 1–60 of 60', {exact: true})).toBeVisible();
  await expect(preview.locator('#unit-60')).toBeAttached();
  expect(starts).toEqual([0, 30]);
  await selectView(page, 'editor');
  const edition = page
    .getByRole('banner', {name: 'Application bar'})
    .getByLabel('Translation edition', {exact: true});
  const current = await edition.inputValue();
  const other = await edition
    .locator('option')
    .evaluateAll(
      (options, value) => (options as HTMLOptionElement[]).find(option => option.value !== value)!.value,
      current
    );
  await edition.selectOption(other);
  await openPublish(page);
  await expect(view.getByText('Unsaved · passages 1–30 of 60', {exact: true})).toBeVisible();
  expect(starts).toEqual([0, 30, 0]);
  await expect(preview.locator('#unit-31')).not.toBeAttached();
  expect(
    await preview.locator('article').evaluate(article => article.ownerDocument.defaultView!.scrollY)
  ).toBe(0);
});

test('the live preview runs on to the end of a long text', async ({page}) => {
  test.setTimeout(90000);
  const fixture = await (
    await page.request.post('/__test/long/project', {headers: {'X-Kanava-Client': 'long-fixture'}})
  ).json();
  const lines: string[] = fixture.lines,
    title: string = fixture.project.title;
  const starts: number[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith('/publication-preview') && url.searchParams.get('limit') === '30')
      starts.push(Number(url.searchParams.get('start')));
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(title));
  const counted = page.waitForResponse(response => response.url().endsWith('/publication-problems'));
  const view = await openPublish(page);
  const whole = ((await (await counted).json()).diagnostics as unknown[]).length;
  const preview = page.frameLocator('iframe.publication-preview');
  await expect(preview.locator('article > .unit').first()).toContainText(lines[0]);
  // The reader scrolls on and the preview adds the next passages before they come into view, to the last.
  await expect(async () => {
    await preview.locator('article > .unit').last().scrollIntoViewIfNeeded();
    await expect(view.getByText('Unsaved · passages 1–75 of 75', {exact: true})).toBeVisible({timeout: 1000});
  }).toPass({timeout: 30000});
  await expect(preview.locator('article > .unit')).toHaveCount(75);
  // The pages join without a seam: each page's first passage meets the passage before it, as in the whole text.
  for (const index of [30, 60])
    await expect(preview.locator('article > .unit').nth(index)).not.toHaveAttribute('data-join', 'first');
  await expect(preview.locator('article > .unit').last()).toContainText(lines[74]);
  await expect(preview.locator('article > .provenance')).toBeAttached();
  // The draft line counts the problems of every passage the preview holds, as Publish counts the whole text.
  await expect(preview.locator('article > .draft-status')).toHaveText(
    `Draft publication · ${whole} problems for a final publication in passages 1–75.`
  );
  expect(starts).toEqual([0, 30, 60]);
});

// Independent file rendering and the publication workbench exercise the same retained document.
test('all five HTML, DOCX and PDF layouts render from frozen text with offline Tibetan fonts', async ({
  page,
  browser
}) => {
  test.setTimeout(90000);
  const headers = {'X-Kanava-Client': 'local'};
  const projects = await (await page.request.get('/api/projects')).json();
  const project = projects.find((p: {title: string}) => p.title === 'Typography and editing fixture');
  const detail = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  const source = detail.source_editions.find((s: {is_original: boolean}) => s.is_original);
  const edition = detail.editions.find(
    (e: {source_edition_id: string; name: string}) =>
      e.source_edition_id === source.source_edition_id && e.name === 'Translation B'
  );
  for (let segment = 1; segment <= 4; segment++) {
    const response = await page.request.post(
      `/api/source-editions/${source.source_edition_id}/phonetics/${segment}/generate`,
      {headers}
    );
    expect(response.ok()).toBeTruthy();
  }
  const standalone = await browser.newContext({offline: true, viewport: {width: 1100, height: 1000}});
  const preview = await standalone.newPage();
  try {
    for (const layout of [
      'target',
      'target_phonetics',
      'target_phonetics_source',
      'source',
      'target_source'
    ]) {
      const response = await page.request.post(`/api/projects/${project.project_id}/publication-documents`, {
        headers: {...headers, 'X-Operation-ID': `browser-publication-${layout}`},
        data: {
          source_edition_id: source.source_edition_id,
          translation_edition_id: layout === 'source' ? null : edition.translation_edition_id,
          layout,
          mode: 'draft'
        }
      });
      expect(response.ok(), await response.text()).toBeTruthy();
      const document = await response.json();
      const rendered = await page.request.post(`/api/projects/${project.project_id}/publications`, {
        headers: {...headers, 'X-Operation-ID': `browser-render-${layout}`},
        data: {document_id: document.document_id, formats: ['html', 'text', 'markdown', 'docx', 'pdf']}
      });
      expect(rendered.ok(), await rendered.text()).toBeTruthy();
      const publication = await rendered.json();
      const word = await page.request.get(`/api/publications/${publication.publication_id}/outputs/docx`);
      expect(word.ok()).toBeTruthy();
      expect(word.headers()['content-type']).toContain('wordprocessingml');
      await writeFile(`test-results/publication-${layout}.docx`, await word.body());
      const pdf = await page.request.get(`/api/publications/${publication.publication_id}/outputs/pdf`);
      expect(pdf.ok()).toBeTruthy();
      await writeFile(`test-results/publication-${layout}.pdf`, await pdf.body());
      const output = await page.request.get(`/api/publications/${publication.publication_id}/outputs/html`);
      expect(output.headers()['content-disposition']).toContain('attachment');
      const html = await output.text();
      await writeFile(`test-results/publication-${layout}.html`, html);
      await preview.goto('about:blank');
      await preview.setContent(html);
      await preview.evaluate(() => document.fonts.ready);
      await expect(preview.locator('.unit')).toHaveCount(4);
      for (let index = 0; index < 4; index++) {
        const unit = preview.locator('.unit').nth(index);
        const original = document.units[index];
        if (layout !== 'source')
          expect(await unit.locator('.target').textContent()).toBe(original.target_text);
        if (layout.includes('phonetics'))
          expect(await unit.locator('.phonetic').textContent()).toBe(original.phonetic_text);
        if (layout === 'source' || layout.endsWith('_source')) {
          expect(await unit.locator('.source').textContent()).toBe(original.source_text);
          expect(
            await preview.evaluate(() => document.fonts.check('24px "Noto Serif Tibetan"', 'བོད་ ཡིག།'))
          ).toBeTruthy();
        }
      }
      expect(await preview.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
      await expect(preview.getByText(/Draft publication/)).toBeVisible();
      await expect(preview.locator('.unit-state')).toHaveCount(0);
      if (layout === 'target_phonetics_source')
        await preview.screenshot({path: 'test-results/publication-three-lines.png'});
    }
  } finally {
    await standalone.close();
  }
});

test('publication GUI saves current text, keeps old previews, gates final, and exposes print typography', async ({
  page
}) => {
  test.setTimeout(90000);
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  await selectView(page, 'editor');
  const editor = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await editor.fill('The exact draft at publication time.');
  const view = await openPublish(page);
  const status = view.locator('.publish-actions').getByRole('status'),
    preview = view.frameLocator('iframe');
  const files = view.getByRole('group', {name: 'Files', exact: true});
  await expect(files.getByRole('checkbox', {checked: true})).toHaveCount(1);
  await expect(files.getByLabel('PDF', {exact: true})).toBeChecked();
  await expect(view.getByLabel('Print-friendly PDF')).toBeChecked();
  await expect(view.getByLabel('Include project title and edition details')).not.toBeChecked();
  await expect(preview.locator('.title,.meta')).toHaveCount(0);
  await files.getByLabel('Text', {exact: true}).check();
  await files.getByLabel('PDF', {exact: true}).uncheck();
  // Publication typography is a section of Publish, on the person's own publication layer, and the preview follows it.
  await expect(preview.locator('.unit .target').first()).toHaveText('The exact draft at publication time.');
  await view.getByText('Typography', {exact: true}).click();
  const typography = view.locator('.publish-typography');
  await expect(typography.getByLabel('Edit appearance for')).toHaveCount(0);
  await expect(typography.locator('[data-parameter="target-size"] .parameter-origin')).toContainText(
    /Set for all my publications|Inherited/
  );
  await typography.locator('[data-parameter="target-size"] input[type="number"]').fill('22');
  await typography.locator('[data-parameter="target-size"] input[type="number"]').press('Tab');
  await expect(preview.locator('.unit .target').first()).toHaveCSS('font-size', '22px');
  await view.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(status).toHaveText('Publication saved.', {timeout: 45000});
  await expect(preview.locator('.unit .target').first()).toHaveText('The exact draft at publication time.');
  await expect(preview.locator('.unit .target').first()).toHaveCSS('font-size', '22px');
  await expect(preview.locator('.unit .source')).toHaveCount(4);
  await expect(view.getByRole('link', {name: 'HTML', exact: true})).toHaveCount(0);
  const firstText = view.getByRole('link', {name: 'Text', exact: true});
  const firstURL = await firstText.getAttribute('href');
  const downloadPromise = page.waitForEvent('download');
  await firstText.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.txt$/);
  await view.getByLabel('Publication status').selectOption('final');
  await expect(view.locator('.publication-result h3')).toHaveText('Final preview · Translation + Tibetan');
  await expect(preview.locator('.draft-status,.unit-state')).toHaveCount(0);
  await expect(
    view.locator('.publication-result').getByText(/problems? in .+ for a final publication/)
  ).toBeVisible();
  await expect(view.getByRole('link', {name: 'Text', exact: true})).toHaveCount(0);
  await view.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(status).toContainText('Final');
  await expect(view.getByRole('alert').getByText(/problems? in .+ for a final publication/)).toBeVisible();
  await view.locator('.publication-history-item').filter({hasText: 'Draft'}).first().click();
  await expect(view.getByRole('link', {name: 'Text', exact: true})).toHaveAttribute('href', firstURL!);
  await expect(preview.locator('.draft-status')).toBeVisible();
  await view.getByLabel('Layout', {exact: true}).selectOption('source');
  await expect(view.getByLabel('Translation edition', {exact: true})).toBeDisabled();
  await view.getByRole('button', {name: 'Create publication', exact: true}).click();
  await expect(status).toHaveText('Publication saved.', {timeout: 45000});
  await expect(preview.locator('.unit .source')).toHaveCount(4);
  await expect(preview.locator('.unit .target')).toHaveCount(0);
  await expect(view.locator('.publication-result h3')).toHaveText('Final · Tibetan');
  await page.screenshot({path: 'test-results/publication-workspace.png'});
  await selectView(page, 'editor');
  await expect(view).toBeHidden();
  await editor.fill('A later draft does not change that publication.');
  await openPublish(page);
  await view.locator('.publication-history-item').filter({hasText: 'Draft'}).first().click();
  await expect(preview.locator('.unit .target').first()).toHaveText('The exact draft at publication time.');
  const saved = view
    .locator('.publication-history-card')
    .filter({has: page.locator('.publication-history-item.selected')});
  const remove = saved.getByRole('button', {name: 'Delete saved publication', exact: true});
  await expect(remove.locator('svg')).toBeVisible();
  const card = (await saved.locator('.publication-history-item').boundingBox())!;
  const icon = (await remove.boundingBox())!;
  expect(icon.x).toBeGreaterThan(card.x + card.width / 2);
  expect(icon.x + icon.width).toBeLessThan(card.x + card.width);
  expect(icon.y).toBeGreaterThan(card.y);
  expect(icon.y + icon.height).toBeLessThan(card.y + card.height);
  await remove.click();
  await page
    .getByRole('dialog', {name: 'Delete this saved publication?'})
    .getByRole('button', {name: 'Delete publication'})
    .click();
  await expect(status).toHaveText('Publication deleted.');
  expect((await page.request.get(firstURL!)).status()).toBe(404);
  // Restore the shared editing fixture and its typography; subsequent tests inspect its latest draft.
  await view.getByRole('button', {name: 'Inherit Translation text size', exact: true}).click();
  await view.getByLabel('Layout', {exact: true}).selectOption('target_source');
  await view.getByLabel('Publication status').selectOption('draft');
  await selectView(page, 'editor');
  await editor.fill('Tibetan text.');
  await expect(page.locator('.segment-row').first().locator('.save-status')).toHaveAttribute(
    'data-activity',
    'saved'
  );
});

test('Publish is a mode: its URL, its place and its exports survive switching modes, and it stacks when narrow', async ({
  page
}) => {
  test.setTimeout(90000);
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  await selectView(page, 'reader');
  const view = await openPublish(page),
    status = view.locator('.publish-actions').getByRole('status');
  await expect(page).toHaveURL(/[?&]view=publish\b/);
  // Setup on the left with Create publication in view; the live preview on the right, drawn on its own.
  const setup = view.getByRole('region', {name: 'Publication setup', exact: true}),
    output = view.getByRole('region', {name: 'Preview', exact: true});
  const create = view.getByRole('button', {name: 'Create publication', exact: true});
  const [left, right] = [await setup.boundingBox(), await output.boundingBox()];
  expect(left!.x + left!.width).toBeLessThanOrEqual(right!.x + 1);
  expect(Math.abs(left!.y - right!.y)).toBeLessThan(2);
  await expect(create).toBeInViewport();
  await expect(view.getByText(/^Unsaved · passages 1–4 of 4/)).toBeVisible({timeout: 25000});
  await expect(view.frameLocator('iframe').locator('.unit')).toHaveCount(4);
  // Esc stays in the mode; a place opens over it and closes back to it.
  await page.keyboard.press('Escape');
  await expect(view).toBeVisible();
  await menuCommand(page, 'Glossary');
  const glossary = page.getByRole('region', {name: 'Glossary', exact: true});
  await expect(glossary).toBeVisible();
  await expect(view).toBeHidden();
  await page.keyboard.press('Escape');
  await expect(glossary).toHaveCount(0);
  await expect(view).toBeVisible();
  await expect(
    page.locator('.bar-modes').getByRole('button', {name: 'Publish', exact: true})
  ).toHaveAttribute('aria-current', 'page');
  // An export started here keeps going while you read; on return its task and its publication are in Publish.
  const before = await view.locator('.publication-history-item').count();
  await view.getByLabel('Layout', {exact: true}).selectOption('target');
  let release!: () => void,
    started!: () => void,
    completed!: () => void,
    observed = false;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route('**/publication-documents', async route => {
    observed = true;
    started();
    await held;
    try {
      await route.continue();
    } finally {
      completed();
    }
  });
  try {
    await create.click();
    await requested;
    await expect(status).toHaveText('Capturing the complete text…');
    await selectView(page, 'reader');
    await expect(view).toBeHidden();
    await expect(page).toHaveURL(/[?&]view=reader\b/);
  } finally {
    release();
    if (observed) await done;
    await page.unroute('**/publication-documents');
  }
  await openPublish(page);
  await expect(status).toHaveText('Publication saved.', {timeout: 45000});
  await expect(view.locator('.publication-history-item')).toHaveCount(before + 1);
  const tasks = view.locator('.publish-export-tasks');
  await expect(tasks).not.toHaveAttribute('open', '');
  await tasks.getByText('Export tasks', {exact: true}).click();
  await expect(view.locator('.publication-tasks .completion-card').first()).toContainText('completed');
  await expect(view.getByLabel('Layout', {exact: true})).toHaveValue('target');
  // The mode is in the URL: a reload comes back to Publish over the text's own mode.
  await page.reload();
  await expect(view).toBeVisible();
  await expect(
    page.locator('.bar-modes').getByRole('button', {name: 'Publish', exact: true})
  ).toHaveAttribute('aria-current', 'page');
  await page.locator('.bar-modes').getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.text-scroll.continuous-reader[data-mounted="true"]')).toBeVisible();
  await expect(view).toBeHidden();
  // At 390 px the columns stack, setup above the preview, and nothing scrolls sideways.
  await page.setViewportSize({width: 390, height: 844});
  try {
    await openPublish(page);
    const [top, bottom] = [await setup.boundingBox(), await output.boundingBox()];
    expect(top!.y + top!.height).toBeLessThanOrEqual(bottom!.y + 1);
    expect(top!.width).toBeGreaterThan(300);
    expect(await view.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
    await expect(create).toBeInViewport();
    await page.screenshot({path: 'test-results/publication-narrow.png'});
  } finally {
    await page.setViewportSize({width: 1920, height: 1000});
  }
  await selectView(page, 'editor');
});
