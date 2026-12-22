import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'kanava-local-v1'};
async function fixture(page: Page) {
  return (await page.request.post('/__test/pairs/project', {headers})).json();
}
async function open(page: Page, p: any) {
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await expect(target).toBeVisible();
  await target.click();
  return target;
}
const state = async (page: Page, edition: string) =>
  await (await page.request.get(`/api/editions/${edition}/segments/1`)).json();
/** Opens the inspector's Review tab on passage 1 from its row. */
async function showReview(page: Page) {
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
}

test('Ready shortcuts are suppressed in dialogs and composition and execute only once per keypress', async ({
  page
}) => {
  const p = await fixture(page);
  const target = await open(page, p);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  await menuCommand(page, 'Keyboard shortcuts');
  const help = page.getByRole('region', {name: 'Settings', exact: true});
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  expect((await state(page, eid)).ready).toBe(false);
  await help.getByRole('button', {name: 'Close Settings', exact: true}).click();
  await target.focus();
  await target.evaluate(node =>
    node.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}))
  );
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  expect((await state(page, eid)).ready).toBe(false);
  await target.evaluate(node => node.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true})));
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await expect.poll(async () => (await state(page, eid)).ready).toBe(true);
  await target.evaluate(node =>
    node.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'Enter',
        code: 'Enter',
        altKey: true,
        ctrlKey: true,
        repeat: true,
        bubbles: true,
        cancelable: true
      })
    )
  );
  expect((await state(page, eid)).ready).toBe(true);
});

test('a delayed Ready activation never marks the edition switched to in the meantime', async ({page}) => {
  const p = await fixture(page);
  await open(page, p);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const other = p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id;
  let release!: () => void, entered!: () => void;
  const held = new Promise<void>(resolve => {
      release = resolve;
    }),
    sent = new Promise<void>(resolve => {
      entered = resolve;
    });
  let first = true;
  await page.route(`**/api/editions/${eid}/segments/1`, async route => {
    if (route.request().method() !== 'GET' || !first) return route.continue();
    first = false;
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(page.getByLabel('Translation edition', {exact: true})).toHaveValue(other);
  release();
  await page.unrouteAll({behavior: 'wait'});
  expect((await state(page, eid)).ready).toBe(false);
  expect((await state(page, other)).ready).toBe(false);
});

test('suggestion decision shortcuts require the exact focused card and retain their decisions', async ({
  page
}) => {
  const p = await fixture(page);
  const target = await open(page, p);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const created = await page.request.post(`/__test/review/${eid}/1`, {headers});
  expect(created.ok()).toBeTruthy();
  // Suggestions are in the inspector's Review tab.
  await showReview(page);
  const card = page.locator('#passage-inspector .conv-proposal');
  await expect(card.getByRole('button', {name: 'Use this wording', exact: true})).toBeVisible();
  await target.focus();
  await page.keyboard.press('ControlOrMeta+Alt+y');
  expect((await state(page, eid)).proposals[0].state).toBe('pending');
  await card.focus();
  await page.keyboard.press('ControlOrMeta+Alt+n');
  await expect.poll(async () => (await state(page, eid)).proposals[0].state).toBe('declined');
  const after = await state(page, eid);
  expect(after.head.target_text).toBe('Tibetan text.');
  expect(after.ready).toBe(false);
  await page.reload();
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
  await showReview(page);
  // Declining a suggestion inside a point keeps the wording on the point: it folds to a line, and opens to show the decision.
  const kept = page.locator('#passage-inspector .conv-thread[data-point][data-state=done]');
  await expect(kept.locator('.conv-state')).toHaveText('Kept');
  await kept.locator('.conv-thread-line').click();
  await expect(kept.locator('.conv-proposal')).toContainText('You kept the current wording instead.');
});

test('the suggestion commands are named like their buttons and find them whatever they say (#424)', async ({
  page
}) => {
  const p = await fixture(page);
  await open(page, p);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  // Keyboard shortcuts lists them by the names the buttons carry.
  await page.keyboard.press('ControlOrMeta+Slash');
  const help = page
    .getByRole('region', {name: 'Settings', exact: true})
    .getByRole('region', {name: 'Keyboard shortcuts', exact: true});
  for (const name of ['Use this wording', 'Keep the current one']) await expect(help).toContainText(name);
  await expect(help).not.toContainText('focused suggestion');
  await page.keyboard.press('Escape');
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
  await showReview(page);
  const card = page.locator('#passage-inspector .conv-proposal'),
    use = card.getByRole('button', {name: 'Use this wording', exact: true});
  await expect(use).toBeVisible();
  await expect(use).toHaveAttribute('data-decision', 'accept');
  // Whatever its label says, the shortcut presses the button that takes the wording.
  await use.evaluate(button => {
    button.textContent = 'Take it';
  });
  await card.focus();
  await page.keyboard.press('ControlOrMeta+Alt+y');
  await expect.poll(async () => (await state(page, eid)).proposals[0].state).toBe('accepted');
});
