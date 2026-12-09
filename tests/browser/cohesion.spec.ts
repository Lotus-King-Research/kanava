import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, openGuidelines} from './navigation_helpers';

// The cohesion pass of 7 December 2026 (docs/history/COHESION-20261207.md): each test names the IDs it keeps.
const headers = {'X-Kanava-Client': 'cohesion-fixture'};
async function aligned(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}

test('C8, C9, C10, C30: Guidelines offers the draft actions that apply, and a click in a field writes there', async ({
  page
}) => {
  await aligned(page);
  await openGuidelines(page);
  const style = page.getByRole('textbox', {name: 'Style and voice', exact: true});
  await expect(style).toBeVisible();
  // A collection nobody has changed: nothing to discard, retry, keep apart or compare; Apply creates it.
  for (const name of [
    'Discard changes',
    'Retry draft save',
    'Keep as a separate draft',
    'Compare with saved version'
  ])
    await expect(page.getByRole('button', {name, exact: true})).toHaveCount(0);
  await expect(page.getByRole('button', {name: 'Apply changes', exact: true})).toBeEnabled();
  // The section names the menu; Undo says nothing until there is something to undo.
  await expect(page.getByLabel('Collection', {exact: true})).toBeVisible();
  await expect(page.locator('.policy-collection .field-label')).toHaveCount(0);
  await expect(page.locator('.policy-undo-status')).toHaveText('');
  // A click in the prose writes there; it never presses the formatting toolbar's Bold.
  const box = (await style.boundingBox())!;
  await page.mouse.click(box.x + 24, box.y + 16);
  await expect(style).toBeFocused();
  await page.keyboard.type('Plain words.');
  await expect(style).toHaveText('Plain words.');
  await expect(page.getByText('Select the prose to format.', {exact: true})).toHaveCount(0);
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
  await expect(page.getByRole('button', {name: 'Discard changes', exact: true})).toBeVisible();
  await expect(page.locator('.policy-undo-status')).toHaveText('Undo: Style and voice');
  // The field's toolbar shares its label's line, so the toolbars not in view keep no gap between the fields.
  const label = (await page.locator('.field', {has: style}).locator('.field-label').boundingBox())!;
  const toolbar = (await page
    .getByRole('toolbar', {name: 'Format Style and voice', exact: true})
    .boundingBox())!;
  expect(Math.abs(label.y + label.height / 2 - (toolbar.y + toolbar.height / 2))).toBeLessThan(8);
  expect(toolbar.y + toolbar.height).toBeLessThanOrEqual((await style.boundingBox())!.y);
  // Its name starts writing in it too.
  await page.locator('.field-label', {hasText: 'Project context'}).click();
  await expect(page.getByRole('textbox', {name: 'Project context', exact: true})).toBeFocused();
});

test('C12: an empty Notes place says there are none yet, or that none match a filter, once', async ({
  page
}) => {
  await aligned(page);
  await menuCommand(page, 'Notes');
  const notes = page.getByRole('region', {name: 'Notes', exact: true});
  await expect(notes.locator('.empty-state')).toContainText('No notes on this project yet.');
  await expect(
    notes.locator('.empty-state').getByRole('button', {name: 'Write a note', exact: true})
  ).toBeVisible();
  await expect(notes.locator('.thread-summary')).toHaveText('');
  await expect(
    notes.locator('.thread-pane-actions').getByRole('button', {name: 'References', exact: true})
  ).toBeVisible();
  await notes.getByRole('button', {name: 'Filter notes', exact: true}).click();
  await notes.getByRole('searchbox', {name: 'Search notes', exact: true}).fill('nothing like this');
  await expect(notes.locator('.empty-state')).toHaveText('No notes match this view.');
});

test('C20: project search counts passages and notes and cuts its excerpts at words', async ({page}) => {
  await aligned(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  const words = Array.from({length: 40}, (_, i) => `word${i}`),
    middle = 'needleword';
  await target.fill([...words.slice(0, 20), middle, ...words.slice(20)].join(' '));
  await target.press('Tab');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await page.keyboard.press('ControlOrMeta+Shift+f');
  const search = page.getByRole('region', {name: 'Project search', exact: true});
  await search.getByRole('searchbox', {name: 'Search the whole project', exact: true}).fill(middle);
  await expect(search.locator('.project-search-status')).toHaveText('1 passage matches');
  const hit = search.getByRole('listitem').getByRole('button');
  await expect(hit.locator('small')).toHaveText(/^Translation · .+ · Passage 1$/);
  const excerpt = (await hit.locator('.completion-prose').textContent())!;
  // Whole words on both sides of the match, with an ellipsis where the text goes on.
  expect(excerpt).toMatch(/^…word\d+ .* needleword .* word\d+…$/);
  await expect(hit).toHaveAccessibleName(/^Translation · .+ · Passage 1: …word\d+ /);
});

test('C27, C28, C29: Edit source undoes what there is, finishes through one preview and asks before abandoning', async ({
  page
}) => {
  const p = await (await page.request.post('/__test/source/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Edit source');
  const place = page.getByRole('region', {name: 'Edit source', exact: true});
  const undo = place.getByRole('button', {name: 'Undo source edit', exact: true}),
    redo = place.getByRole('button', {name: 'Redo source edit', exact: true});
  await expect(undo).toBeDisabled();
  await expect(redo).toBeDisabled();
  await expect(place.getByRole('button', {name: 'Preview passages', exact: true})).toHaveCount(0);
  await expect(place.getByLabel('Source name', {exact: true})).toBeVisible();
  const first = page.getByRole('textbox', {name: 'Source draft passage 1', exact: true});
  await first.click();
  await page.keyboard.press('End');
  await page.keyboard.type('ཀ');
  await expect(undo).toBeEnabled();
  await undo.click();
  await expect(redo).toBeEnabled();
  await expect(undo).toBeDisabled();
  // Abandon asks first; keeping the draft leaves the place as it was.
  await place.getByRole('button', {name: 'Abandon source draft', exact: true}).click();
  const confirm = page.getByRole('dialog', {name: 'Abandon this source draft?', exact: true});
  await expect(confirm).toContainText('Every change in this draft is discarded.');
  await page.keyboard.press('Escape');
  await expect(confirm).toHaveCount(0);
  await expect(place).toBeVisible();
  await place.getByRole('button', {name: 'Abandon source draft', exact: true}).click();
  await confirm.getByRole('button', {name: 'Abandon source draft', exact: true}).click();
  await expect(place).toHaveCount(0);
});
