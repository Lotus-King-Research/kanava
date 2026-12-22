import {chooseProject} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';

async function openOriginal(page: Page) {
  await page.goto('/');
  await chooseProject(page, /Typography and editing fixture/);
  const projects = await (await page.request.get('/api/projects')).json();
  const project = projects.find((p: {title: string}) => p.title === 'Typography and editing fixture');
  const detail = await (await page.request.get(`/api/projects/${project.project_id}`)).json();
  const original = detail.source_editions.find((s: {is_original: boolean}) => s.is_original);
  const edition = detail.editions.find(
    (e: {source_edition_id: string; name: string}) =>
      e.source_edition_id === original.source_edition_id && e.name === 'Translation B'
  );
  await page
    .getByRole('combobox', {name: 'Translation edition'})
    .selectOption(edition.translation_edition_id);
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return {project, edition};
}
async function selectSource(page: Page, index = 0) {
  await page
    .locator('.source-text')
    .nth(index)
    .evaluate(node => {
      const range = document.createRange();
      range.setStart(node.firstChild!, 0);
      range.setEnd(node.firstChild!, 4);
      const selection = getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
    });
  await page.keyboard.press('ControlOrMeta+Alt+r');
}

test('local examples retain origins, pin notes, and search all translation versions', async ({page}) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const {project} = await openOriginal(page);
  await selectSource(page);
  await page.getByRole('button', {name: 'Find examples', exact: true}).click();
  await expect(page.getByText('LIBRARY EXAMPLES', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Pin as research note', exact: true}).click();
  await expect
    .poll(async () => {
      const annotations = await (
        await page.request.get(`/api/projects/${project.project_id}/annotations`)
      ).json();
      return annotations.find((n: {research_result_id?: string}) => n.research_result_id)?.anchor_text;
    })
    .toBe('བོད་');
  await page.getByLabel('Research mode').selectOption('memory');
  await page.getByLabel('Edition filter', {exact: true}).selectOption({label: 'Current edition'});
  await page.getByRole('button', {name: 'Search translation memory', exact: true}).click();
  await expect(
    page.locator('.reference-entry').filter({hasText: 'Typography and editing fixture'}).first()
  ).toContainText('Tibetan text.');
  await page.getByLabel('Query', {exact: true}).fill('[.*]');
  await page.getByRole('button', {name: 'Search translation memory', exact: true}).click();
  await expect(page.getByText('No matches in the library.', {exact: true})).toBeVisible();
  await page.getByLabel('Research mode').selectOption('corpus');
  const occurrences = new Set<string>();
  // Earlier tests add source texts: follow actual pagination, not a fixed page ceiling.
  while (occurrences.size < 4) {
    await expect(page.locator('.reference-entry').first()).toBeVisible();
    for (const text of await page
      .locator('.reference-entry')
      .filter({hasText: 'Typography and editing fixture'})
      .allTextContents())
      occurrences.add(text);
    const more = page.getByRole('button', {name: 'More results', exact: true});
    if (!(await more.isVisible())) break;
    const before = await page.locator('.reference-entry').first().textContent();
    await more.click();
    await expect(page.locator('.reference-entry').first()).not.toHaveText(before!);
  }
  expect(occurrences.size).toBe(4);
  await page.screenshot({path: 'test-results/research-corpus.png', fullPage: true});
  expect(errors).toEqual([]);
});

test('research suggestions show exact before and after, accept once, and survive reload', async ({page}) => {
  const {project, edition} = await openOriginal(page);
  await selectSource(page, 1);
  const submitted = page.waitForResponse(
    r => r.request().method() === 'POST' && r.url().endsWith(`/projects/${project.project_id}/research`)
  );
  await page.getByRole('button', {name: 'Suggest translation', exact: true}).click();
  const request = await (await submitted).json();
  // Waiting with processing off, the request names its state and its controls as Processing does (#422).
  const waiting = page.locator('.research-history');
  await expect(waiting.locator('.research-status').first()).toHaveText('Waiting');
  for (const name of ['Pause', 'Cancel'])
    await expect(waiting.getByRole('button', {name, exact: true})).toBeVisible();
  const completed = await page.request.post(`/__test/research/complete/${request.request_id}`, {
    headers: {'X-Kanava-Client': 'browser-test'}
  });
  expect(completed.ok()).toBeTruthy();
  await expect(page.getByText('Browser research fixture', {exact: true})).toBeVisible();
  await expect(page.locator('.research-history del')).toHaveText('Tibetan text.');
  await expect(page.locator('.research-history ins')).toHaveText('Tibetan writing.');
  await page.screenshot({path: 'test-results/research-suggestion.png', fullPage: true});
  await page.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 2', exact: true})).toHaveText(
    'Tibetan writing.'
  );
  await expect(page.locator('.research-history .suggestion')).toContainText('accepted');
  const state = await (
    await page.request.get(`/api/editions/${edition.translation_edition_id}/segments/2`)
  ).json();
  expect(state.draft.origin).toBe('accepted_suggestion');
  expect(state.ready).toBeFalsy();
  const passage = page.getByRole('textbox', {name: 'Translation passage 2', exact: true});
  await passage.press(process.platform === 'darwin' ? 'Meta+z' : 'Control+z');
  await expect(passage).toHaveText('Tibetan text.');
  await passage.press(process.platform === 'darwin' ? 'Meta+Shift+z' : 'Control+Shift+z');
  await expect(passage).toHaveText('Tibetan writing.');
  await expect(page.locator('[data-segment="2"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await page.reload();
  await page
    .getByRole('combobox', {name: 'Translation edition'})
    .selectOption(edition.translation_edition_id);
  await expect(page.getByRole('textbox', {name: 'Translation passage 2', exact: true})).toHaveText(
    'Tibetan writing.'
  );
});

test('typing during suggestion acceptance is preserved and can be merged with saved text', async ({page}) => {
  const {project} = await openOriginal(page);
  await selectSource(page, 2);
  const submitted = page.waitForResponse(
    r => r.request().method() === 'POST' && r.url().endsWith(`/projects/${project.project_id}/research`)
  );
  await page.getByRole('button', {name: 'Suggest translation', exact: true}).click();
  const request = await (await submitted).json();
  await page.request.post(`/__test/research/complete/${request.request_id}`, {
    headers: {'X-Kanava-Client': 'browser-test'}
  });
  await expect(page.getByText('Browser research fixture', {exact: true})).toBeVisible();
  let release!: () => void;
  let accepted!: () => void;
  const gate = new Promise<void>(resolve => {
    release = resolve;
  });
  const committed = new Promise<void>(resolve => {
    accepted = resolve;
  });
  await page.route('**/api/proposals/decide', async route => {
    const response = await route.fetch();
    accepted();
    await gate;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await committed;
  const target = page.getByRole('textbox', {name: 'Translation passage 3', exact: true});
  await target.fill('My concurrent revision.');
  release();
  await expect(target).toHaveText('My concurrent revision.');
  const conflict = page.locator('[data-segment="3"]').getByRole('button', {name: 'Resolve save conflict'});
  await expect(conflict).toBeVisible();
  await conflict.click();
  await expect(page.getByRole('dialog')).toContainText('Tibetan writing.');
  await page.getByRole('textbox', {name: 'Text to keep', exact: true}).fill('Merged human revision.');
  await page.getByRole('button', {name: 'Keep this text as a new draft', exact: true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(target).toHaveText('Merged human revision.');
  await expect(conflict).toBeHidden();
});
