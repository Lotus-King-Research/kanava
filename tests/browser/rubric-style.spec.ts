import {chooseProject, openSettings} from './navigation_helpers';
import {openPublish, selectView} from './view_helpers';
import {test, expect, type Locator, type Page} from '@playwright/test';

// A rubric is an instruction among the recited lines (yig chung, the small letters). In the rhythm
// fixture the stanza is passages 2–5: passage 4 becomes the rubric, passage 3 stays a recited line.
const headers = {'X-Kanava-Client': 'rubric-style-fixture'};
type Fixture = {
  project: {title: string; project_id: string};
  source_edition: {active_text_version_id: string};
};
const create = async (page: Page) =>
  (await (await page.request.post('/__test/rhythm/project', {headers})).json()) as Fixture;
async function open(page: Page, fixture: Fixture) {
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/');
  await chooseProject(page, new RegExp(fixture.project.title));
  await selectView(page, 'editor');
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}
const mark = async (page: Page, fixture: Fixture) =>
  expect(
    (
      await page.request.put(
        `/api/sources/${fixture.source_edition.active_text_version_id}/segments/4/formatting`,
        {
          headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
          data: {
            operation_id: crypto.randomUUID(),
            expected_revision: 0,
            old_formatting: 'body',
            new_formatting: 'rubric',
            reason: 'An instruction, not a recited line'
          }
        }
      )
    ).ok()
  ).toBeTruthy();
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const type = (node: Locator) =>
  node.evaluate(element => {
    const style = getComputedStyle(element);
    return {
      size: parseFloat(style.fontSize),
      slant: style.fontStyle,
      face: style.fontFamily,
      ink: style.color
    };
  });
const group = (scope: Locator, name: string) => scope.locator(`details.control-group[data-group="${name}"]`);

test('a passage styled Rubric is set apart in the editor and the Reader, and stays so', async ({page}) => {
  await open(page, await create(page));
  const recited = await type(row(page, 3).locator('.target-text')),
    recitedSource = await type(row(page, 3).locator('.source-text'));
  await row(page, 4).locator('.target-text').click();
  await row(page, 4).getByRole('button', {name: 'Passage style', exact: true}).click();
  const menu = page.getByRole('menu', {name: 'Passage style', exact: true});
  // Rubric follows Paragraph: the two styles a liturgy alternates between.
  await expect(menu.getByRole('menuitemradio')).toHaveText([
    'Paragraph',
    'Rubric',
    'Heading 1',
    'Heading 2',
    'Heading 3',
    'Heading 4',
    'Heading 5',
    'Citation',
    'Colophon'
  ]);
  await menu.getByRole('menuitemradio', {name: 'Rubric', exact: true}).click();
  await expect(row(page, 4)).toHaveAttribute('data-format', 'rubric');
  await expect(row(page, 4).locator('.style-tag')).toHaveText('Rub');
  const apart = async (unit: Locator, line: typeof recited, source: typeof recitedSource) => {
    const english = await type(unit.locator('.target-text')),
      tibetan = await type(unit.locator('.source-text'));
    // The translation takes the rubric's own face and slant; both scripts are small letters in a quieter ink.
    expect(english.slant).toBe('italic');
    expect(english.size).toBe(Math.round(line.size * 0.9));
    expect(english.ink).not.toBe(line.ink);
    expect(tibetan.slant).toBe('normal');
    expect(tibetan.size).toBe(Math.round(source.size * 0.9));
    expect(tibetan.ink).toBe(english.ink);
  };
  await apart(row(page, 4), recited, recitedSource);
  // The recited lines on either side are untouched.
  expect(await type(row(page, 3).locator('.target-text'))).toEqual(recited);
  expect(await type(row(page, 5).locator('.target-text'))).toEqual(recited);
  await page.reload();
  await expect(row(page, 4)).toHaveAttribute('data-format', 'rubric');
  await expect(row(page, 4).locator('.style-tag')).toHaveText('Rub');
  await page.evaluate(() => document.fonts.ready);
  await apart(row(page, 4), recited, recitedSource);
  await selectView(page, 'reader');
  const unit = (id: number) => page.locator(`.reading-unit[data-segment="${id}"]`);
  await expect(unit(4)).toHaveAttribute('data-format', 'rubric');
  await expect(unit(3)).toHaveAttribute('data-format', 'body');
  await apart(
    unit(4),
    await type(unit(3).locator('.target-text')),
    await type(unit(3).locator('.source-text'))
  );
});

test('the rubric controls sit with their kind in Settings › Appearance and in Publish › Typography, each on its own layer', async ({
  page
}) => {
  const fixture = await create(page);
  await mark(page, fixture);
  await open(page, fixture);
  const text = row(page, 4).locator('.target-text'),
    recited = await type(row(page, 3).locator('.target-text'));
  await expect(row(page, 4)).toHaveAttribute('data-format', 'rubric');
  expect((await type(text)).size).toBe(Math.round(recited.size * 0.9));
  const settings = await openSettings(page, 'Appearance');
  await settings.getByLabel('Edit appearance for', {exact: true}).selectOption('project');
  // Each control goes with the others of its kind, so one pass sets every size, then every face.
  const kinds = (scope: Locator) =>
    scope
      .locator('[data-parameter^="rubric-"]')
      .evaluateAll(rows =>
        rows.map(node => [
          (node as HTMLElement).dataset.parameter,
          node.closest<HTMLElement>('details.control-group')!.dataset.group
        ])
      );
  const placed = [
    ['rubric-scale', 'Text size'],
    ['rubric-family', 'Typefaces'],
    ['rubric-style', 'Typefaces'],
    ['rubric-weight', 'Typefaces'],
    ['rubric-emphasis', 'Emphasis']
  ];
  await expect(settings.locator('[data-parameter^="rubric-"]')).toHaveCount(placed.length);
  expect(await kinds(settings)).toEqual(placed);
  await expect(settings.locator('.appearance-preview .sample-rubric')).toHaveCSS('font-style', 'italic');
  const saved = () =>
    page.waitForResponse(
      response =>
        response.url().endsWith('/api/appearance/preferences') && response.request().method() === 'PUT'
    );
  // Size: the project's rubrics shrink, the recited lines do not.
  let done = saved();
  const scale = settings.locator('[data-parameter="rubric-scale"] input[type="number"]');
  await scale.fill('0.7');
  await scale.press('Tab');
  expect((await done).ok()).toBeTruthy();
  await expect.poll(async () => (await type(text)).size).toBe(Math.round(recited.size * 0.7));
  expect(await type(row(page, 3).locator('.target-text'))).toEqual(recited);
  // Face: the rubric takes another family than the translation around it.
  await group(settings, 'Typefaces').locator('summary').click();
  done = saved();
  await settings.locator('[data-parameter="rubric-family"] select').selectOption('EB Garamond');
  expect((await done).ok()).toBeTruthy();
  await expect.poll(async () => (await type(text)).face).toMatch(/^"?EB Garamond/);
  expect((await type(row(page, 3).locator('.target-text'))).face).toBe(recited.face);
  await expect(settings.locator('[data-parameter="rubric-family"] .parameter-origin')).toHaveText(
    'This project override'
  );
  await page.keyboard.press('Escape');
  await expect(page.locator('dialog[open]')).toHaveCount(0);
  // Publish › Typography has the same controls in the same places. Set for this project only, the preview follows in
  // place; the editor does not.
  const view = await openPublish(page),
    preview = view.frameLocator('iframe[title="Publication preview"]'),
    printed = preview.locator('.unit[data-format="rubric"] .target');
  await expect(printed).toHaveCount(1);
  await expect(printed).toHaveCSS('font-style', 'italic');
  await expect(printed).toHaveCSS('font-family', /^"?EB Garamond/);
  await view.getByText('Typography', {exact: true}).click();
  const typography = view.locator('.publish-typography');
  // The panel draws its controls once it opens: wait for them before reading where they sit.
  await expect(typography.locator('[data-parameter^="rubric-"]')).toHaveCount(placed.length);
  expect(await kinds(typography)).toEqual(placed);
  await typography.getByRole('button', {name: 'This project only', exact: true}).click();
  await group(typography, 'Typefaces').locator('summary').click();
  done = saved();
  await typography.locator('[data-parameter="rubric-style"] select').selectOption('normal');
  expect((await done).ok()).toBeTruthy();
  await expect(printed).toHaveCSS('font-style', 'normal');
  await expect(preview.locator('.unit[data-format="body"] .target').first()).toHaveCSS(
    'font-style',
    'normal'
  );
  const layers = (
    await (await page.request.get('/api/appearance/context?project_id=' + fixture.project.project_id)).json()
  ).layers;
  expect(layers.publication.data.values).toEqual({'rubric-style': 'normal'});
  expect(layers.house.data.values).not.toHaveProperty('rubric-style');
  await selectView(page, 'editor');
  await expect(text).toHaveCSS('font-style', 'italic');
});

test('⌘K finds the style by what it is for', async ({page}) => {
  await open(page, await create(page));
  await row(page, 4).locator('.target-text').click();
  const dialog = page.getByRole('dialog', {name: 'Search', exact: true});
  for (const words of ['instruction', 'yig chung', 'rubric']) {
    await page.keyboard.press('ControlOrMeta+k');
    await expect(dialog).toBeVisible();
    await page.keyboard.type(words);
    await expect(dialog.getByRole('option').first()).toContainText('Style: Rubric');
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
  }
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('instruction');
  await expect(dialog.getByRole('option').first()).toContainText('Style: Rubric');
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
  await expect(row(page, 4)).toHaveAttribute('data-format', 'rubric');
});
