import {
  chooseProject,
  menuCommand,
  openSettings,
  openProjectSettings,
  newProject
} from './navigation_helpers';
import {test, expect} from '@playwright/test';

test('inline draft, local persistence, typography controls and exact source branching', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(target).toHaveText('Tibetan text.');
  await target.fill('Tibetan writing.');
  await expect(page.locator('.segment-row').first().locator('.save-status')).toHaveAttribute(
    'data-activity',
    'saved'
  );
  await page.reload();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Tibetan writing.'
  );
  await openSettings(page, 'Appearance');
  const boSize = page.locator('[data-parameter="bo-size"] input[type="number"]');
  await boSize.fill('29');
  await boSize.press('Tab');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '29px');
  await page.waitForResponse(
    r => r.url().includes('/appearance/preferences') && r.request().method() === 'PUT'
  );
  await page.keyboard.press('Escape');
  await expect(page.locator('.inspector')).toBeHidden();
  await page.reload();
  await expect(page.locator('.source-text').first()).toHaveCSS('font-size', '29px');
  await expect(page.locator('.source-text').first()).toHaveCSS('font-family', /Noto Serif Tibetan/);
  await page.screenshot({path: 'test-results/workbench-dark.png', fullPage: true});
  // Source editions is a command; its palette entry names the source edition in use.
  const sources = async (current: string, open = true) => {
    await page.keyboard.press('ControlOrMeta+k');
    await page.keyboard.type('Source editions');
    await expect(
      page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first()
    ).toContainText(current);
    await page.keyboard.press(open ? 'Enter' : 'Escape');
  };
  await sources('Original source');
  await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  await page.getByRole('textbox', {name: 'Source draft passage 1', exact: true}).fill('བོད་ ཡིག་གསར།');
  await page.getByLabel('Editorial reason', {exact: true}).fill('Correct a transcription error');
  await page.getByRole('button', {name: 'Finish source edit', exact: true}).click();
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  // Edit source closes once the text under it is the new source's.
  await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  await expect(page.locator('.text-scroll.continuous-editor[data-mounted="true"]')).toBeVisible();
  await sources('Edited source', false);
  const projects = await (await page.request.get('/api/projects')).json();
  const project = projects.find((p: {title: string}) => p.title === 'Typography and editing fixture');
  const detail = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  const original = detail.source_editions.find((s: {is_original: boolean}) => s.is_original);
  const source = await (await page.request.get(`/api/sources/${original.active_text_version_id}`)).json();
  expect(source.version.source_text).toBe(['བོད་ ཡིག།', 'བོད་ ཡིག།', 'བོད་ ཡིག།', 'བོད་ ཡིག།'].join('\n\n'));
  expect(errors).toEqual([]);
});

test('raw paste imports exact Unicode and blank style stays blank', async ({page}) => {
  await page.goto('/');
  await newProject(page);
  await page.getByLabel('Title', {exact: true}).fill('Exact Unicode import');
  const text = 'བོད་ e\u0301 😃\nཆོས།';
  await page.getByRole('textbox', {name: 'Tibetan source', exact: true}).fill(text);
  await expect(page.getByRole('checkbox', {name: 'Include Word translation'})).not.toBeChecked();
  const created = page.waitForResponse(
    r => r.url().endsWith('/api/projects') && r.request().method() === 'POST'
  );
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  expect((await (await created).json()).editions.map((e: {purpose: string}) => e.purpose)).toEqual([
    'readable'
  ]);
  await expect(page.locator('.source-preview .tibetan')).toHaveText(text);
  await menuCommand(page, 'Guidelines');
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await expect(style).toBeEmpty();
  await style.fill('Use concise contemporary English.');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Style and voice', exact: true})).toHaveText(
    'Use concise contemporary English.'
  );
  await expect(page.locator('.fullscreen-body .guideline-editor')).toHaveCount(4);
});

test('clipboard import preserves BOM, CRLF, combining marks and trailing blank lines', async ({page}) => {
  await page.goto('/');
  await newProject(page);
  await page.getByLabel('Title', {exact: true}).fill('Exact clipboard bytes');
  const text = '\uFEFFཆོས་ e\u0301 😀\r\n\r\nབོད།\r\n\r\n';
  const source = page.getByRole('textbox', {name: 'Tibetan source', exact: true});
  await source.focus();
  await source.evaluate((node, text) => {
    const clipboard = new DataTransfer();
    clipboard.setData('text/plain', text);
    node.dispatchEvent(
      new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: clipboard})
    );
  }, text);
  await page.getByRole('button', {name: 'Create project', exact: true}).click();
  await expect(page.locator('.source-preview .tibetan')).toBeVisible();
  const projects = await (await page.request.get('/api/projects')).json();
  const project = projects.find((p: {title: string}) => p.title === 'Exact clipboard bytes');
  const detail = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  const stored = await (
    await page.request.get(`/api/sources/${detail.source_editions[0].active_text_version_id}`)
  ).json();
  expect(stored.version.source_text).toBe(text);
});

test('processing mode is selectable at import and editable in project settings', async ({page}) => {
  await page.goto('/');
  const modal = await newProject(page);
  const mode = modal.getByLabel('Processing mode', {exact: true});
  const size = modal.getByRole('slider', {name: 'Batch size', exact: true});
  await modal.getByRole('checkbox', {name: 'Include Word translation'}).check();
  await expect(mode).toHaveValue('segment');
  await expect(size).toBeHidden();
  await mode.selectOption('batch');
  await expect(size).toHaveValue('30');
  await expect(size).toHaveAttribute('min', '1');
  await expect(size).toHaveAttribute('max', '100');
  await expect(size).toHaveAttribute('step', '1');
  await size.press('ArrowRight');
  await expect(size).toHaveValue('31');
  await modal.getByLabel('Title', {exact: true}).fill('Batch settings fixture');
  await modal.getByRole('textbox', {name: 'Tibetan source', exact: true}).fill('བོད།');
  const created = page.waitForResponse(
    r => r.url().endsWith('/api/projects') && r.request().method() === 'POST'
  );
  await modal.getByRole('button', {name: 'Create project', exact: true}).click();
  const {project, editions} = await (await created).json();
  expect(editions.map((e: {purpose: string}) => e.purpose)).toEqual(['close', 'readable']);
  expect(project.processing).toEqual({mode: 'batch', batch_size: 31});
  await expect(modal).toBeHidden();
  await expect(page.locator('.bar-title-text')).toHaveText('Batch settings fixture');

  const card = (await openProjectSettings(page, 'Processing')).locator(
    `[data-project="${project.project_id}"]`
  );
  const saved = page.waitForResponse(
    r => r.url().endsWith(`/projects/${project.project_id}/management`) && r.request().method() === 'PATCH'
  );
  await card.getByLabel('Processing mode', {exact: true}).selectOption('whole');
  expect((await (await saved).json()).processing).toEqual({mode: 'whole', batch_size: 31});
  await expect(card.getByRole('slider', {name: 'Batch size', exact: true})).toBeHidden();
});
