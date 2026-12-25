import {expect, type Page, test} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// Splitting and merging in Translate: one press on the text, the result in the same place, and Undo.
const headers = {'X-Kanava-Client': 'passage-changes'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(target(page, 1)).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  return p;
}
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const target = (page: Page, id: number) => row(page, id).locator('.target-text');
const source = (page: Page, id: number) => row(page, id).locator('[data-side="source"]');
const tibetan = (page: Page) => page.locator('.pair-row [data-side="source"]').allTextContents();
const bubble = (page: Page) => page.getByRole('toolbar', {name: 'Selection', exact: true});
const said = (page: Page, text: string | RegExp) => page.locator('#notifications .notice', {hasText: text});
/** Drags over the Tibetan as a hand does, from one character to another. */
async function drag(page: Page, from: [number, number], to: [number, number]) {
  const point = ([id, at]: [number, number]) =>
    source(page, id).evaluate((node, at) => {
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      let text = walker.nextNode()!;
      while (at >= text.textContent!.length) {
        at -= text.textContent!.length;
        text = walker.nextNode()!;
      }
      const range = document.createRange();
      range.setStart(text, at);
      range.setEnd(text, at + 1);
      const box = range.getBoundingClientRect();
      return [box.left + 1, box.top + box.height / 2];
    }, at);
  const [x, y] = await point(from);
  await page.mouse.move(x, y);
  await page.mouse.down();
  const [u, v] = await point(to);
  await page.mouse.move(u, v, {steps: 6});
  await page.mouse.up();
}

test('selecting Tibetan offers Split here: the text after it is a passage of its own, in place, and Undo brings it back', async ({
  page
}) => {
  await open(page);
  const before = await tibetan(page),
    top = (await source(page, 1).boundingBox())!.y;
  await target(page, 2).fill('Typed just now.');
  await drag(page, [1, 0], [1, 4]);
  const split = bubble(page).getByRole('button', {name: 'Split here', exact: true});
  await split.hover();
  await expect(page.locator('.split-marker')).toBeVisible();
  await split.click();
  await expect(said(page, 'Passage 1 is now passages 1 and 2.')).toBeVisible();
  const after = await tibetan(page);
  expect(after).toHaveLength(before.length + 1);
  // The space at the break belongs to neither passage's line; nothing else is lost.
  expect(
    after
      .slice(0, 2)
      .map(text => text.trim())
      .join(' ')
  ).toBe(before[0]);
  expect(after.slice(2)).toEqual(before.slice(1));
  // It stands where it stood, what was typed a moment ago is there under its new number, and both parts are lit.
  expect(Math.abs((await source(page, 1).boundingBox())!.y - top)).toBeLessThan(2);
  await expect(target(page, 3)).toHaveText('Typed just now.');
  await expect(row(page, 1)).toBeFocused();
  await said(page, 'Passage 1 is now passages 1 and 2.')
    .getByRole('button', {name: 'Undo', exact: true})
    .click();
  await expect(said(page, 'Split undone. Passage 1 is whole again.')).toBeVisible();
  expect(await tibetan(page)).toEqual(before);
  await expect(target(page, 2)).toHaveText('Typed just now.');
  await page.reload();
  await expect(target(page, 2)).toHaveText('Typed just now.');
  expect(await tibetan(page)).toEqual(before);
});

test('selecting over passages offers to merge them, and ⌘Z and ⌘⇧Z undo and redo it between edits', async ({
  page
}) => {
  await open(page);
  const before = await tibetan(page),
    english = await target(page, 1).innerText();
  await target(page, 1).click();
  await page.keyboard.press('End');
  await page.keyboard.type(' More.');
  await drag(page, [1, 1], [2, 2]);
  await bubble(page).getByRole('button', {name: 'Merge passages 1–2', exact: true}).click();
  await expect(said(page, 'Passages 1 and 2 are now passage 1.')).toBeVisible();
  expect(await tibetan(page)).toHaveLength(before.length - 1);
  await expect(target(page, 1)).toContainText(english + ' More.');
  await page.keyboard.press('ControlOrMeta+z');
  await expect(said(page, 'Merge undone. Passages 1 and 2 are back.')).toBeVisible();
  expect(await tibetan(page)).toEqual(before);
  await page.keyboard.press('ControlOrMeta+Shift+z');
  await expect(row(page, before.length)).toHaveCount(0);
  await page.keyboard.press('ControlOrMeta+z');
  await expect(row(page, before.length)).toHaveCount(1);
  // The next one back is what was typed before the merge.
  await page.keyboard.press('ControlOrMeta+z');
  await expect(target(page, 1)).toHaveText(english);
});

test('with nothing selected, S and the Split tool ask where, and M and the Merge tool take the next passage', async ({
  page
}) => {
  await open(page);
  const count = (await tibetan(page)).length;
  await target(page, 1).click();
  await page.keyboard.press('Escape');
  await expect(row(page, 1)).toBeFocused();
  await page.keyboard.press('s');
  const hint = page.locator('.split-hint');
  await expect(hint).toContainText('Click where passage 2 begins');
  await page.keyboard.press('Escape');
  await expect(hint).toHaveCount(0);
  await expect(row(page, 1)).toBeFocused();
  await row(page, 1).getByRole('button', {name: 'Split passage', exact: true}).click();
  await expect(hint).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(row(page, count + 1)).toHaveCount(1);
  await expect(row(page, 1)).toBeFocused();
  await page.keyboard.press('m');
  await expect(row(page, count + 1)).toHaveCount(0);
  await row(page, 1).getByRole('button', {name: 'Merge with passage 2', exact: true}).click();
  await expect(row(page, count)).toHaveCount(0);
  // The last passage says why it has nothing to merge with.
  await row(page, count - 1).hover();
  const last = row(page, count - 1).locator('.merge-action');
  await last.hover();
  await expect(last).toHaveAttribute('aria-disabled', 'true');
  await last.click({force: true});
  await expect(said(page, 'This is the last passage.')).toBeVisible();
});

test('another window goes on where the passages are now, with what was being typed there', async ({
  page,
  browser
}) => {
  const p = await open(page),
    context = await browser.newContext({viewport: {width: 1920, height: 1000}, serviceWorkers: 'block'}),
    other = await context.newPage();
  await other.goto(new URL('/', page.url()).href);
  await chooseProject(other, new RegExp(p.project.title));
  await target(other, 3).click();
  await target(page, 1).click();
  await row(page, 1).getByRole('button', {name: 'Split passage', exact: true}).click();
  await page.keyboard.press('Enter');
  await expect(said(page, 'Passage 1 is now passages 1 and 2.')).toBeVisible();
  // What is typed in the window left behind is not lost: it goes with its passage.
  await target(other, 3).fill('Typed in the other window.');
  await expect(said(other, 'Passage 3 is now passage 4.')).toBeVisible({timeout: 20000});
  await expect(target(other, 4)).toHaveText('Typed in the other window.');
  await expect
    .poll(async () => {
      const project = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json(),
        id = await other.getByLabel('Translation edition', {exact: true}).inputValue();
      expect(project.editions.map((e: any) => e.translation_edition_id)).toContain(id);
      return (await (await page.request.get(`/api/editions/${id}/segments/4`)).json()).draft?.text;
    })
    .toBe('Typed in the other window.');
  await context.close();
});

test('an answer not sent yet goes with its passage', async ({page}) => {
  await open(page);
  await target(page, 2).click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('n');
  const box = page.locator('.inspector .thread-input').last();
  await box.fill('Ask about this word.');
  await target(page, 1).click();
  await row(page, 1).getByRole('button', {name: 'Split passage', exact: true}).click();
  await page.keyboard.press('Enter');
  await expect(said(page, 'Passage 1 is now passages 1 and 2.')).toBeVisible();
  await target(page, 3).click();
  await expect(page.locator('.inspector .thread-input').last()).toHaveValue('Ask about this word.');
});
