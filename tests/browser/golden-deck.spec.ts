import {randomUUID} from 'node:crypto';
import {expect, test, type APIRequestContext} from '@playwright/test';

const headers = () => ({'x-kanava-client': 'golden-deck-test', 'x-operation-id': randomUUID()});
const addition = 'དྷརྨ་ཀཱིརྟི་';

const body = 'དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། དབྱིངས་ཉིད་རང་གྲོལ། '.repeat(40) + 'ཟབ་མོ་སྙིང་ཐིག་སྦས་པའི་གཏེར་དུ་བཞག །';
const title = 'ཆོས་ཀྱི་དབྱིངས།\n\n',
  opening = 'རིག་པའི་རང་བཞིན། གནས་ལུགས་འདི་ལས། ';
const sources = {
  base: {
    locator: 'Delhi 1999, vol. 3, f. 12a',
    source_url: 'https://purl.bdrc.io/resource/W1KG0001',
    facsimile_url: 'https://library.bdrc.io/show/bdr:W1KG0001'
  },
  other: {
    locator: 'Beijing 2009, p. 45',
    source_url: 'https://purl.bdrc.io/resource/W1KG0002',
    facsimile_url: ''
  }
};

/** Matches the Deck's variant request with this one query parameter (globs don't match query strings reliably). */
const variantQuery = (key: string, value: string) => (url: URL) =>
  url.pathname.endsWith('/variant') && url.searchParams.get(key) === value;

/** A preparation paused at choosing readings. By default it has three variants: an addition, a substitution and a late one. */
async function preparation(
  request: APIRequestContext,
  texts = {
    base: title + opening + body,
    other:
      title + addition.repeat(2) + opening.replace('རང་བཞིན', 'ངོ་བོ') + body.replace('གཏེར་དུ་བཞག', 'གཏེར་དུ་བཀོད')
  },
  variants = 3
) {
  const start = await request.post('/api/golden-editions', {
    headers: headers(),
    data: {
      title: 'Golden Edition deck fixture',
      automatic: [],
      base_witness_id: 'base',
      witnesses: [
        {witness_id: 'base', name: 'Base witness, Delhi 1999', text: texts.base, ...sources.base},
        {witness_id: 'other', name: 'Other witness, Beijing 2009', text: texts.other, ...sources.other}
      ]
    }
  });
  expect(start.ok()).toBe(true);
  let draft = await start.json();
  const path = '/api/golden-editions/' + draft.preparation_id;
  for (const action of ['run', 'run', 'accept', 'run']) {
    expect(
      (
        await request.post(path + '/control', {
          headers: headers(),
          data: {action, expected_version: draft.entity_version}
        })
      ).ok()
    ).toBe(true);
    if (action === 'run')
      expect(await (await request.post('/__test/golden-edition/run', {headers: headers()})).json()).toEqual({
        processed: true
      });
    draft = await (await request.get(path)).json();
  }
  expect([draft.stage, draft.variant_count]).toEqual(['choose', variants]);
  return {draft, path};
}

test('the Deck chooses readings one variant at a time: keep, depart with a reason, undo and skip', async ({
  page
}) => {
  const {draft, path} = await preparation(page.request);
  const recorded = async () => (await (await page.request.get(path)).json()).decision_count;
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  // On a desk with a mouse the Golden Edition still opens on its text; the Deck is the Choose view.
  await expect(place.locator('.golden-text')).toBeVisible();
  const choose = place.getByRole('button', {name: 'Choose', exact: true});
  await choose.click();
  const deck = place.getByRole('region', {name: 'Choose readings'});
  const position = deck.locator('.golden-deck-position'),
    phrase = deck.locator('.golden-deck-phrase');
  const tiles = deck.getByRole('radio'),
    toast = deck.getByRole('status');
  const keep = deck.getByRole('button', {name: 'Keep this reading'}),
    use = deck.getByRole('button', {name: 'Use this reading'});
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  await expect(deck.locator('.golden-deck-open')).toHaveText('3 open');
  // The edition's reading is chosen first; here the base omits what the other witness adds.
  await expect(tiles).toHaveCount(2);
  await expect(tiles.nth(0)).toHaveAttribute('aria-checked', 'true');
  // The digits work straight away, while focus is still on the Choose switch.
  await expect(choose).toBeFocused();
  await page.keyboard.press('2');
  await expect(tiles.nth(1)).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('1');
  await expect(tiles.nth(0)).toHaveAttribute('aria-checked', 'true');
  await expect(tiles.nth(0)).toContainText('Omitted');
  await expect(tiles.nth(1)).toContainText('Other witness');
  await expect(phrase).not.toContainText(addition);
  // The omission is a bar at the join that takes no room: the words either side close up, as they print.
  const gap = phrase.locator('.golden-deck-gap');
  await expect(gap).toHaveAttribute('aria-label', 'Omitted');
  expect(
    await gap.evaluate(node => {
      const style = getComputedStyle(node);
      return (
        node.getBoundingClientRect().width +
        parseFloat(style.marginInlineStart) +
        parseFloat(style.marginInlineEnd)
      );
    })
  ).toBeCloseTo(0, 1);
  // Another reading goes into the phrase and asks why; with one witness each, no reason is offered for it.
  await tiles.nth(1).click();
  await expect(phrase).toContainText(addition);
  // Its highlight is drawn on its letters, with no room of its own either side.
  expect(
    await phrase.locator('.golden-deck-variant').evaluate(node => getComputedStyle(node).paddingInline)
  ).toBe('0px');
  await expect(tiles.nth(1)).toHaveAttribute('aria-checked', 'true');
  await expect(use).toBeEnabled();
  await deck.getByRole('button', {name: 'Other…'}).click();
  const reason = deck.getByLabel('Editorial reason');
  await reason.fill('x'.repeat(2001));
  const rejected = page.waitForResponse(
    response => response.url().endsWith(path + '/reading') && response.status() === 422
  );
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
  const rows = sheet.locator('.golden-deck-source-witness');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText('Base witness, Delhi 1999');
  await expect(rows.nth(0)).toContainText(sources.base.locator);
  await expect(rows.nth(0).getByRole('link', {name: 'Text'})).toHaveAttribute(
    'href',
    sources.base.source_url
  );
  await expect(rows.nth(0).getByRole('link', {name: 'Facsimile'})).toHaveAttribute(
    'href',
    sources.base.facsimile_url
  );
  await expect(rows.nth(1)).toContainText('Other witness, Beijing 2009');
  await expect(rows.nth(1)).toContainText(sources.other.locator);
  await expect(rows.nth(1).getByRole('link', {name: 'Text'})).toHaveAttribute(
    'href',
    sources.other.source_url
  );
  await expect(rows.nth(1).getByRole('link', {name: 'Facsimile'})).toHaveCount(0);
  // The sheet is modal: Tab goes round its own controls and never reaches the Deck behind it.
  const done = sheet.getByRole('button', {name: 'Done'});
  await expect(done).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(rows.nth(1).getByRole('link', {name: 'Text'})).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(done).toBeFocused();
  for (let step = 0; step < 4; step++) {
    await page.keyboard.press('Shift+Tab');
    expect(await sheet.evaluate(node => node.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  // A departure here, with a chip for its reason.
  await tiles.nth(1).click();
  await deck.getByRole('button', {name: 'Grammar'}).click();
  await use.click();
  await expect(toast).toContainText('Recorded');
  await expect(position).toHaveText('Variant 3 of 3 · Page 2 of 2');
  // The text opens at the variant the Deck was showing.
  await place.getByRole('button', {name: 'Text', exact: true}).click();
  await expect(place.getByRole('heading', {name: 'Variant 3 of 3'})).toBeVisible();
  await expect(place.locator('.golden-folio')).toHaveText('Page 2 of 2');
  // The text shows what was recorded: the departure in place with its reason, the kept omission left out.
  await place.getByRole('button', {name: 'Previous page'}).click();
  const reader = place.locator('.golden-text'),
    departure = reader.locator('.golden-mark[data-variant="2"]');
  await expect(departure).toHaveText(/ངོ་བོ/u);
  await expect(reader).toContainText('ཆོས་ཀྱི་དབྱིངས།');
  await expect(reader).not.toContainText('རིག་པའི་རང་བཞིན');
  await expect(reader).not.toContainText(addition);
  await departure.click();
  await expect(place.getByRole('heading', {name: 'Variant 2 of 3'})).toBeVisible();
  // A reading you recorded names you, never an actor code (PRODUCT.md naming table).
  await expect(place.getByText('Recorded by you', {exact: true})).toBeVisible();
  await expect(place.getByRole('textbox', {name: 'Editorial reason'})).toHaveValue('Grammar');
});

test('the Deck saves against the card it shows: other editors, failed requests and a slow next card', async ({
  page
}) => {
  const {draft, path} = await preparation(page.request);
  const current = async () => (await page.request.get(path)).json();
  const decision = async (id: number) =>
    (await (await page.request.get(path + '/variant?variant_id=' + id)).json()).variant.decision;
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await place.getByRole('button', {name: 'Choose', exact: true}).click();
  const deck = place.getByRole('region', {name: 'Choose readings'});
  const position = deck.locator('.golden-deck-position'),
    tiles = deck.getByRole('radio'),
    toast = deck.getByRole('status');
  const keep = deck.getByRole('button', {name: 'Keep this reading'}),
    skip = deck.getByRole('button', {name: 'Skip'});
  const undo = toast.getByRole('button', {name: 'Undo'});
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  // Another editor records this variant while the card is open: keeping is a conflict, not an overwrite.
  const theirs = async (variantId: number) => {
    const response = await page.request.put(path + '/reading', {
      headers: headers(),
      data: {
        expected_version: (await current()).entity_version,
        variant_id: variantId,
        reading: 1,
        reason: 'Another editor'
      }
    });
    expect(response.ok()).toBe(true);
  };
  await theirs(1);
  await keep.click();
  await expect(toast).toContainText('The edition changed meanwhile');
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  await expect(tiles.nth(1)).toHaveAttribute('aria-checked', 'true');
  expect(await decision(1)).toMatchObject({reading: 1, reason: 'Another editor'});
  await expect(skip).toBeEnabled();
  // A save that fails leaves the controls usable.
  await skip.click();
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  await page.route(
    '**/reading',
    route =>
      route.request().method() === 'PUT'
        ? route.fulfill({status: 503, json: {code: 'UNAVAILABLE', message: 'The library is busy.'}})
        : route.fallback(),
    {times: 1}
  );
  await keep.click();
  await expect(page.getByText('The library is busy.')).toBeVisible();
  await expect(skip).toBeEnabled();
  await expect(keep).toBeEnabled();
  expect(await decision(2)).toBeNull();
  // Undo works while the next card is still on its way, and the late card does not replace the one Undo brings back.
  let release = () => {};
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  await page.route(
    variantQuery('after', '2'),
    async route => {
      await held;
      await route.continue();
    },
    {times: 1}
  );
  await keep.click();
  await expect(undo).toBeVisible();
  await undo.click();
  await expect(toast).toBeHidden();
  expect(await decision(2)).toBeNull();
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  const late = page.waitForResponse(response => response.url().includes('/variant?after=2'));
  release();
  await late;
  await page.evaluate(() => new Promise(resolve => setTimeout(resolve, 400)));
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  await expect(keep).toBeEnabled();
  // An Undo that fails keeps its button, and a second tap goes through.
  await keep.click();
  await expect(undo).toBeVisible();
  await page.route(
    '**/reading/clear',
    route => route.fulfill({status: 503, json: {code: 'UNAVAILABLE', message: 'The library is busy.'}}),
    {times: 1}
  );
  await undo.click();
  await expect(toast).toContainText('Undo did not go through');
  expect(await decision(2)).toMatchObject({reading: 0});
  await undo.click();
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  expect(await decision(2)).toBeNull();
  // Undo never clears a decision once someone else has changed the edition since.
  await keep.click();
  await expect(undo).toBeVisible();
  await theirs(3);
  await undo.click();
  await expect(toast).toContainText('can no longer be undone');
  expect(await decision(2)).toMatchObject({reading: 0});
  expect(await decision(3)).toMatchObject({reading: 1, reason: 'Another editor'});
});

test('a Skip that Undo overtakes leaves no toast behind', async ({page}) => {
  const {draft} = await preparation(page.request);
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await place.getByRole('button', {name: 'Choose', exact: true}).click();
  const deck = place.getByRole('region', {name: 'Choose readings'});
  const position = deck.locator('.golden-deck-position'),
    toast = deck.getByRole('status');
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  await deck.getByRole('button', {name: 'Keep this reading'}).click();
  await expect(position).toHaveText('Variant 2 of 3 · Page 1 of 2');
  // Skip's card and Undo's card are both held; Skip's arrives first and is dropped, since Undo came later.
  const gate = () => {
    let open = () => {};
    const shut = new Promise<void>(resolve => {
      open = resolve;
    });
    return {open, shut};
  };
  const skipped = gate(),
    undone = gate();
  await page.route(variantQuery('after', '2'), async route => {
    await skipped.shut;
    await route.continue();
  });
  await page.route(variantQuery('variant_id', '1'), async route => {
    await undone.shut;
    await route.continue();
  });
  await deck.getByRole('button', {name: 'Skip'}).click();
  // Undo's withdrawal has gone through and its card is on its way before Skip's card arrives.
  const asked = page.waitForRequest(request => variantQuery('variant_id', '1')(new URL(request.url())));
  await toast.getByRole('button', {name: 'Undo'}).click();
  await asked;
  const late = page.waitForResponse(response => variantQuery('after', '2')(new URL(response.url())));
  skipped.open();
  // Skip's card has been read in full and its exit has played out, so Skip has finished before Undo's card arrives.
  await (await late).finished();
  await page.waitForFunction(() =>
    document.getAnimations().every(animation => animation.playState !== 'running')
  );
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => setTimeout(resolve, 50))));
  // Checked once, not retried: a wrong toast would hide itself after a few seconds.
  expect(await toast.isVisible()).toBe(false);
  undone.open();
  await expect(position).toHaveText('Variant 1 of 3 · Page 1 of 2');
  expect(await toast.isVisible()).toBe(false);
});

test('a witness that opens with a shad shows its phrase, and added syllables are marked', async ({page}) => {
  const opens = '། བཀྲ་ཤིས་བདེ་ལེགས། ';
  const {draft} = await preparation(
    page.request,
    {base: opens + body, other: opens.replace('ལེགས', 'ཆེན') + body},
    1
  );
  // Readings that share their opening, one longer: the added syllables are the difference.
  let longer = false;
  await page.route('**/variant?*', async route => {
    const response = await route.fetch(),
      view = await response.json();
    if (longer && view.variant) {
      view.variant.readings[0].text = 'བདེ་ལེགས་';
      view.variant.readings[1].text = 'བདེ་ལེགས་ཆེན་པོ་';
    }
    await route.fulfill({response, json: view});
  });
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await place.getByRole('button', {name: 'Choose', exact: true}).click();
  const deck = place.getByRole('region', {name: 'Choose readings'});
  // The variant sits three syllables in: the phrase before it is all there is, back to the opening shad.
  await expect(deck.locator('.golden-deck-position')).toHaveText('Variant 1 of 1 · Page 1 of 2');
  await expect(deck.locator('.golden-deck-phrase')).toHaveText(/^བཀྲ་ཤིས་བདེ་ལེགས/u);
  await expect(deck.getByRole('radio')).toHaveCount(2);
  longer = true;
  await deck.getByRole('button', {name: 'Skip'}).click();
  const tiles = deck.getByRole('radio');
  await expect(tiles.nth(1)).toContainText('བདེ་ལེགས་ཆེན་པོ་');
  await expect(tiles.nth(0).locator('.golden-deck-differs')).toHaveCount(0);
  await expect(tiles.nth(1).locator('.golden-deck-differs')).toHaveText(['ཆེན་', 'པོ་']);
});

test('a touch phone opens the Golden Edition on the Deck', async ({browser, baseURL}) => {
  const phone = await browser.newContext({
    baseURL,
    viewport: {width: 390, height: 844},
    isMobile: true,
    hasTouch: true,
    serviceWorkers: 'block'
  });
  const page = await phone.newPage();
  const {draft} = await preparation(page.request);
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await expect(place.getByRole('button', {name: 'Choose', exact: true})).toHaveAttribute(
    'aria-pressed',
    'true'
  );
  const deck = place.getByRole('region', {name: 'Choose readings'});
  await expect(deck.getByRole('radio')).toHaveCount(2);
  await expect(deck.getByRole('button', {name: 'Keep this reading'})).toBeInViewport();
  const overflow = await place.evaluate(node =>
    [...node.querySelectorAll('.golden-deck, .golden-deck-stage, .golden-deck-tiles, .golden-deck-bar')].map(
      el => el.scrollWidth - el.clientWidth
    )
  );
  expect(overflow.every(value => value <= 1)).toBe(true);
  await deck.getByRole('radio').nth(1).tap();
  await expect(deck.locator('.golden-deck-phrase')).toContainText(addition);
  await phone.close();
});

test('steps that record many readings ask first: keeping the base is undone at once or taken back later, and Kanava chooses only when asked', async ({
  page
}) => {
  const {draft, path} = await preparation(page.request);
  const state = async () =>
    (await (await page.request.get(path)).json()) as {decision_count: number; entity_version: number};
  // One reading recorded by hand first: the bulk step leaves it as it is.
  const first = await page.request.put(path + '/reading', {
    headers: headers(),
    data: {
      expected_version: draft.entity_version,
      variant_id: 2,
      reading: 1,
      reason: 'The lineage names him here.'
    }
  });
  expect(first.ok(), await first.text()).toBe(true);
  await page.setViewportSize({width: 1280, height: 900});
  await page.goto('/?project=' + draft.project_id);
  const place = page.getByRole('region', {name: 'Golden Edition', exact: true});
  await place.getByRole('button', {name: 'Workflow', exact: true}).click();
  const keep = place.getByRole('button', {name: 'Keep base at remaining sites'});
  const asked = page.getByRole('dialog', {name: 'Keep the base reading at 2 open variants?'});
  await keep.click();
  await expect(asked).toContainText('in your name');
  await asked.getByRole('button', {name: 'Cancel'}).click();
  await expect(asked).toBeHidden();
  expect((await state()).decision_count).toBe(1);
  await keep.click();
  await asked.getByRole('button', {name: 'Keep base at 2 variants'}).click();
  const undo = page.locator('#notifications .notice-undo');
  await expect(undo).toContainText('Kept the base reading at 2 variants.');
  expect((await state()).decision_count).toBe(3);
  await undo.getByRole('button', {name: 'Undo'}).click();
  await expect.poll(async () => (await state()).decision_count).toBe(1);
  // Kept again, the step can still be taken back from Workflow later; the reading recorded by hand stays.
  await keep.click();
  await asked.getByRole('button', {name: 'Keep base at 2 variants'}).click();
  await expect.poll(async () => (await state()).decision_count).toBe(3);
  const takeBack = place.getByRole('button', {name: 'Take back 2 kept readings'});
  await takeBack.click();
  await page
    .getByRole('dialog', {name: 'Take back 2 kept readings?'})
    .getByRole('button', {name: 'Take back', exact: true})
    .click();
  await expect.poll(async () => (await state()).decision_count).toBe(1);
  await expect(takeBack).toHaveCount(0);
  const variant = await (await page.request.get(path + '/variant?variant_id=2')).json();
  expect(variant.variant.decision).toMatchObject({reading: 1, reason: 'The lineage names him here.'});
  // Letting Kanava choose asks first too, and says whose the readings will be; cancelled, nothing runs.
  const version = (await state()).entity_version;
  await place.getByRole('button', {name: 'Let Kanava choose', exact: true}).click();
  const choose = page.getByRole('dialog', {name: 'Let Kanava choose 2 readings?'});
  await expect(choose).toContainText('records it as Kanava’s');
  await choose.getByRole('button', {name: 'Cancel'}).click();
  await expect(choose).toBeHidden();
  expect((await state()).entity_version).toBe(version);
});
