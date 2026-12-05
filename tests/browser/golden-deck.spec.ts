import {randomUUID} from 'node:crypto';
import {expect, test, type APIRequestContext} from '@playwright/test';

const headers = () => ({'x-kanava-client': 'golden-deck-test', 'x-operation-id': randomUUID()});
const addition = 'དྷརྨ་ཀཱིརྟི་';

/** A preparation paused at choosing readings, with three variants: an addition, a substitution and a late one. */
async function preparation(request: APIRequestContext) {
  const body = 'དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། དབྱིངས་ཉིད་རང་གྲོལ། '.repeat(40) + 'ཟབ་མོ་སྙིང་ཐིག་སྦས་པའི་གཏེར་དུ་བཞག །';
  const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n', opening = 'རིག་པའི་རང་བཞིན། གནས་ལུགས་འདི་ལས། ';
  const start = await request.post('/api/golden-editions', {headers: headers(), data: {
    title: 'Golden Edition deck fixture', automatic: [], base_witness_id: 'base',
    witnesses: [
      {witness_id: 'base', name: 'Base witness, Delhi 1999', text: title + opening + body},
      {witness_id: 'other', name: 'Other witness, Beijing 2009',
        text: title + addition.repeat(2) + opening.replace('རང་བཞིན', 'ངོ་བོ') + body.replace('གཏེར་དུ་བཞག', 'གཏེར་དུ་བཀོད')},
    ],
  }});
  expect(start.ok()).toBe(true);
  let draft = await start.json();
  const path = '/api/golden-editions/' + draft.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    expect((await request.post(path + '/control', {headers: headers(), data: {action, expected_version: draft.entity_version}})).ok()).toBe(true);
    if (action === 'run') expect(await (await request.post('/__test/golden-edition/run', {headers: headers()})).json()).toEqual({processed: true});
    draft = await (await request.get(path)).json();
  }
  expect([draft.stage, draft.variant_count]).toEqual(['choose', 3]);
  return {draft, path};
}

test('the Deck chooses readings one variant at a time: keep, depart with a reason, undo and skip', async ({page}) => {
  const {draft, path} = await preparation(page.request);
  const recorded = async () => (await (await page.request.get(path)).json()).decision_count;
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  // On a desk with a mouse the Golden Edition still opens on its text; the Deck is the Choose view.
  await expect(place.locator('.golden-text')).toBeVisible();
  await place.getByRole('button', {name: 'Choose', exact: true}).click();
  const deck = place.getByRole('region', {name: 'Choose readings'});
  const position = deck.locator('.golden-deck-position'), phrase = deck.locator('.golden-deck-phrase');
  const tiles = deck.getByRole('radio'), toast = deck.getByRole('status');
  const keep = deck.getByRole('button', {name: 'Keep this reading'}), use = deck.getByRole('button', {name: 'Use this reading'});
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  await expect(deck.locator('.golden-deck-open')).toHaveText('3 open');
  // The edition's reading is chosen first; here the base omits what the other witness adds.
  await expect(tiles).toHaveCount(2);
  await expect(tiles.nth(0)).toHaveAttribute('aria-checked', 'true');
  await expect(tiles.nth(0)).toContainText('Omitted');
  await expect(tiles.nth(1)).toContainText('Other witness');
  await expect(phrase).not.toContainText(addition);
  // Another reading goes into the phrase and asks why; with one witness each, no reason is offered for it.
  await tiles.nth(1).click();
  await expect(phrase).toContainText(addition);
  await expect(tiles.nth(1)).toHaveAttribute('aria-checked', 'true');
  await expect(use).toBeEnabled();
  await deck.getByRole('button', {name: 'Other…'}).click();
  const reason = deck.getByLabel('Editorial reason');
  await reason.fill('x'.repeat(2001));
  const rejected = page.waitForResponse(response => response.url().endsWith(path + '/reading') && response.status() === 422);
  await use.click();
  await rejected;
  await expect(use).toBeEnabled();
  await reason.fill('The lineage names him here.');
  await use.click();
  await expect(toast).toContainText('Recorded');
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  expect(await recorded()).toBe(1);
  const variant = await (await page.request.get(path + '/variant?variant_id=1')).json();
  expect(variant.variant.decision).toMatchObject({reading: 1, reason: 'The lineage names him here.'});
  // Undo withdraws it and comes back to the same variant, with the reading still chosen.
  await toast.getByRole('button', {name: 'Undo'}).click();
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  await expect(tiles.nth(1)).toHaveAttribute('aria-checked', 'true');
  expect(await recorded()).toBe(0);
  // Keeping the edition's reading is one step; the keyboard's digits choose too.
  await tiles.nth(1).focus();
  await page.keyboard.press('1');
  await expect(tiles.nth(0)).toHaveAttribute('aria-checked', 'true');
  await keep.click();
  await expect(toast).toContainText('Kept the omission');
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  expect(await recorded()).toBe(1);
  // Skip leaves a variant open: past the last open one the Deck comes round to the first that is still open.
  await deck.getByRole('button', {name: 'Skip'}).click();
  await expect(position).toHaveText('Variant 3 of 3 · Page 2 of 2');
  await deck.getByRole('button', {name: 'Skip'}).click();
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  // Each witness's page and links, since a phone has no hover.
  await deck.getByRole('button', {name: 'Witnesses'}).click();
  const sheet = deck.getByRole('dialog', {name: 'Witnesses for variant 2'});
  await expect(sheet).toContainText('Base witness, Delhi 1999');
  await expect(sheet).toContainText('Other witness, Beijing 2009');
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  // The text shows what was recorded.
  await place.getByRole('button', {name: 'Text', exact: true}).click();
  await expect(place.locator('.golden-text')).toBeVisible();
});

test('a touch phone opens the Golden Edition on the Deck', async ({browser, baseURL}) => {
  const phone = await browser.newContext({baseURL, viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, serviceWorkers: 'block'});
  const page = await phone.newPage();
  const {draft} = await preparation(page.request);
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await expect(place.getByRole('button', {name: 'Choose', exact: true})).toHaveAttribute('aria-pressed', 'true');
  const deck = place.getByRole('region', {name: 'Choose readings'});
  await expect(deck.getByRole('radio')).toHaveCount(2);
  await expect(deck.getByRole('button', {name: 'Keep this reading'})).toBeInViewport();
  const overflow = await place.evaluate(node => [...node.querySelectorAll('.golden-deck, .golden-deck-stage, .golden-deck-tiles, .golden-deck-bar')]
    .map(el => el.scrollWidth - el.clientWidth));
  expect(overflow.every(value => value <= 1)).toBe(true);
  await deck.getByRole('radio').nth(1).tap();
  await expect(deck.locator('.golden-deck-phrase')).toContainText(addition);
  await phone.close();
});
