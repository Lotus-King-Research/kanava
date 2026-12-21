import {chooseProject, goToPassage} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
const headers = {'X-Kanava-Client': 'pair-flow-fixture'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  return p;
}
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const settle = (page: Page) =>
  page.evaluate(async () => {
    await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})));
  });

test('Translate merges two selected adjacent pairs and retains the previous edition', async ({page}) => {
  await open(page);
  const editions = page.getByLabel('Translation edition', {exact: true}),
    original = await editions.inputValue(),
    source = row(page).locator('.source-text'),
    left = await source.textContent(),
    right = await row(page, 2).locator('.source-text').textContent(),
    first = row(page).getByRole('button', {name: 'Select passage 1', exact: true}),
    second = row(page, 2).getByRole('button', {name: 'Select passage 2', exact: true});
  await row(page, 2).locator('.target-text').fill('Revised second passage.');
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await page.getByRole('menuitem', {name: 'Merge passages…', exact: true}).click();
  const merge = page.getByRole('button', {name: 'Merge passages', exact: true});
  await expect(merge).toBeDisabled();
  await second.click();
  await expect(second).toHaveAttribute('aria-pressed', 'true');
  await first.press('Space');
  await expect(first).toHaveAttribute('aria-pressed', 'true');
  await merge.click();
  await expect(editions).not.toHaveValue(original);
  await expect(row(page).locator('.target-text')).toHaveText('Tibetan text. Revised second passage.');
  await expect(page.locator('.pair-row')).toHaveCount(3);
  expect(await source.textContent()).toBe(`${left}\n\n${right}`);
  expect(await source.innerText()).toBe(`${left} ${right}`);
  await page.reload();
  await expect(row(page).locator('.target-text')).toHaveText('Tibetan text. Revised second passage.');
  const boundaries = row(page).getByRole('button', {name: 'Word boundaries', exact: true});
  await boundaries.click();
  await expect(source).toHaveAttribute('data-boundaries', 'editing');
  expect(await source.innerText()).toBe(`${left} ${right}`);
  await page.keyboard.press('Escape');
  await expect(source).not.toHaveAttribute('data-boundaries', 'editing');
  expect(await source.innerText()).toBe(`${left} ${right}`);
  await editions.selectOption(original);
  await expect(row(page).locator('.target-text')).toHaveText('Tibetan text.');
  await expect(row(page, 2).locator('.target-text')).toHaveText('Revised second passage.');
});

test('pair row is text-first with four accessible icon toggles, a Ready state, a style menu and no phonetics or redundant navigation', async ({
  page
}) => {
  await open(page);
  const pair = row(page);
  await expect(pair.locator('.pair-tools button')).toHaveCount(6);
  await expect(pair.locator('.pair-tools svg')).toHaveCount(6);
  expect(await pair.locator('.pair-tools button').allInnerTexts()).toEqual(['', '', '', '', '', '']);
  await expect(pair.getByRole('button', {name: 'Passage style', exact: true})).toHaveAttribute(
    'aria-haspopup',
    'menu'
  );
  await expect(pair.locator('.phonetics, [data-reader-part="phonetic"]')).toHaveCount(0);
  await expect(pair.getByRole('button', {name: /^(Previous|Next)$/})).toHaveCount(0);
  for (const label of ['Word boundaries', 'Alignment', 'Review', 'History'])
    await expect(pair.getByRole('button', {name: label, exact: true})).toHaveAttribute(
      'aria-pressed',
      'false'
    );
  // The Ready ring is a state, not a toggle.
  await expect(pair.getByRole('button', {name: 'Not Ready', exact: true})).not.toHaveAttribute(
    'aria-pressed'
  );
  // Status text appears only for an exception, beside the tools on one centre line.
  await expect(pair.locator('.save-status')).toHaveText('');
  await pair.locator('.target-text').fill('An exception to show.');
  await expect(pair.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await expect(pair.locator('.save-status')).toHaveText('Draft · alignment needs review');
  const boxes = await pair.evaluate(node => {
    const status = node.querySelector('.save-status')!.getBoundingClientRect(),
      tools = node.querySelector('.pair-tools')!.getBoundingClientRect();
    return {
      statusRight: status.right,
      toolsLeft: tools.left,
      delta: Math.abs((status.top + status.bottom) / 2 - (tools.top + tools.bottom) / 2)
    };
  });
  expect(boxes.statusRight).toBeLessThanOrEqual(boxes.toolsLeft);
  expect(boxes.delta).toBeLessThan(1);
});

test('word boundaries close on the same icon, retain unsaved edits and remain independent of the translation', async ({
  page
}) => {
  await open(page);
  const pair = row(page),
    toggle = pair.getByRole('button', {name: 'Word boundaries', exact: true});
  const original = await pair.locator('.source-text').textContent();
  await pair.hover();
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await page.getByLabel('Word grouping reason', {exact: true}).fill('A retained grouping decision.');
  await pair.hover();
  await toggle.click();
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(0);
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await pair.hover();
  await toggle.click();
  await expect(page.getByLabel('Word grouping reason', {exact: true})).toHaveValue(
    'A retained grouping decision.'
  );
  await row(page, 2).hover();
  await row(page, 2).getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(0);
  await expect(row(page, 2).locator('.word-boundary-editor')).toBeVisible();
  await expect(pair.locator('.source-text')).toHaveText(original!);
  await page.keyboard.press('Escape');
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
});

test('alignment toggles symmetrically, follows the selected pair and leaves the exact editing selection intact', async ({
  page
}) => {
  await open(page);
  const pair = row(page),
    target = pair.locator('.target-text'),
    toggle = pair.getByRole('button', {name: 'Alignment', exact: true});
  await target.focus();
  await target.evaluate(node => {
    getSelection()!.setBaseAndExtent(node.firstChild!, 2, node.firstChild!, 7);
  });
  const before = await target.textContent();
  await pair.hover();
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await settle(page);
  await expect(page.locator('.inspector')).toBeVisible();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('betan');
  await pair.hover();
  await toggle.click();
  await expect(page.locator('.inspector')).toBeHidden();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(target).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('betan');
  const nextPair = row(page, 2);
  await nextPair.getByRole('button', {name: 'Select passage 2', exact: true}).hover();
  const nextToggle = nextPair.getByRole('button', {name: 'Alignment', exact: true});
  await nextToggle.click();
  await expect(nextToggle).toHaveAttribute('aria-pressed', 'true');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(target).toHaveText(before!);
});

test('the Ready ring shows the passage state and opens its options; R marks and reopens it without losing the icon', async ({
  page
}) => {
  await open(page);
  const pair = row(page),
    ready = pair.locator('.ready-action');
  await expect(ready).toHaveAccessibleName('Not Ready');
  await expect(ready).not.toHaveAttribute('aria-pressed');
  // The ring opens the inspector's first tab, Options, where Mark Ready is; it never marks Ready itself.
  await ready.focus();
  await ready.press('Space');
  await expect(page.getByRole('tab', {name: /^Options/})).toHaveAttribute('aria-selected', 'true');
  await expect(ready).toHaveAccessibleName('Not Ready');
  // R marks it Ready from the passage; the ring follows, and the next passage takes focus.
  await pair.locator('.target-text').click();
  await page.keyboard.press('Escape');
  await expect(pair).toBeFocused();
  await page.keyboard.press('r');
  await expect(ready).toHaveAccessibleName('Ready');
  await expect(ready).toHaveAttribute('data-ready', 'true');
  await expect(ready.locator('svg')).toHaveCount(1);
  await expect(row(page, 2)).toBeFocused();
  // R on a Ready passage reopens its review.
  await page.keyboard.press('k');
  await expect(pair).toBeFocused();
  await page.keyboard.press('r');
  await expect(ready).toHaveAttribute('data-ready', 'false');
  await expect(ready).toHaveAccessibleName('Not Ready');
  await expect(ready.locator('svg')).toHaveCount(1);
  await pair.locator('.target-text').fill('Continue editing the continuous text.');
  await expect(pair.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await expect(ready.locator('svg')).toHaveCount(1);
});

test('pending tool loads cannot reopen a closed toggle or overwrite a different edition', async ({page}) => {
  const p = await open(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const toggle = row(page).getByRole('button', {name: 'Word boundaries', exact: true});
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (entered = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route(`**/api/editions/${eid}/segments/1`, async route => {
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await row(page).hover();
  await toggle.click();
  await sent;
  await row(page).hover();
  await toggle.click();
  release();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
  const other = p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(row(page)).toHaveAttribute('data-edition', other);
  await expect(row(page).getByRole('button', {name: 'Word boundaries', exact: true})).toHaveAttribute(
    'aria-pressed',
    'false'
  );
  await expect(row(page).locator('.target-text')).toBeEditable();
});

test('prose pairs stand a paragraph apart and expansion moves following rows continuously', async ({
  page
}) => {
  await open(page);
  await settle(page);
  const rhythm = await row(page).evaluate(node => {
    const a = node.querySelector('.target-text')!,
      b = document.querySelector('.pair-row[data-segment="2"] .target-text')!;
    return {
      gap: b.getBoundingClientRect().top - a.getBoundingClientRect().bottom,
      line: parseFloat(getComputedStyle(a).lineHeight)
    };
  });
  // No line of tools between pairs: the space is the paragraph rhythm and the Tibetan line's own height.
  expect(rhythm.gap / rhythm.line).toBeGreaterThanOrEqual(0.5);
  expect(rhythm.gap / rhythm.line).toBeLessThanOrEqual(1.5);
  const samples = page.evaluate(async () => {
    const first = document.querySelector<HTMLElement>('.pair-row[data-segment="1"]')!,
      next = document.querySelector<HTMLElement>('.pair-row[data-segment="2"]')!;
    const samples: {height: number; next: number; time: number}[] = [],
      begin = performance.now();
    first.querySelector<HTMLButtonElement>('.source-word-action')!.click();
    while (performance.now() - begin < 650) {
      await new Promise(requestAnimationFrame);
      samples.push({
        height: first.getBoundingClientRect().height,
        next: next.getBoundingClientRect().top,
        time: performance.now() - begin
      });
    }
    return samples;
  });
  const motion = await samples;
  const heights = [...new Set(motion.map(s => Math.round(s.height)))];
  expect(heights.length).toBeGreaterThan(5);
  for (let i = 1; i < motion.length; i++)
    expect(motion[i].height).toBeGreaterThanOrEqual(motion[i - 1].height - 1);
  expect(motion.at(-1)!.height).toBeGreaterThan(motion[0].height + 40);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
  await writeFile('test-results/pair-flow-motion.json', JSON.stringify({rhythm, motion}, null, 2));
  await page.screenshot({path: 'test-results/pair-flow.png'});
});

test('reduced-motion preference disables expansion animation without changing toggle behavior', async ({
  page
}) => {
  await page.emulateMedia({reducedMotion: 'reduce'});
  await open(page);
  const toggle = row(page).getByRole('button', {name: 'Word boundaries', exact: true});
  await row(page).hover();
  await toggle.click();
  await expect(row(page).locator('.word-boundary-editor')).toBeVisible();
  expect(
    await page.evaluate(
      () => document.getAnimations().filter(a => (a.effect?.getTiming().duration as number) > 0).length
    )
  ).toBe(0);
  await row(page).hover();
  await toggle.click();
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
});

test('reversing a collapse mid-transition keeps one live editor and a truthful toggle', async ({page}) => {
  await open(page);
  const pair = row(page),
    toggle = pair.getByRole('button', {name: 'Word boundaries', exact: true});
  await pair.hover();
  await toggle.click();
  await expect(pair.locator('.word-boundary-editor')).toBeVisible();
  await settle(page);
  await page.getByLabel('Word grouping reason', {exact: true}).fill('Keep this draft through reversals.');
  await toggle.evaluate(async node => {
    node.click();
    await new Promise(requestAnimationFrame);
    await new Promise(requestAnimationFrame);
    node.click();
  });
  await settle(page);
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(1);
  await expect(page.getByLabel('Word grouping reason', {exact: true})).toHaveValue(
    'Keep this draft through reversals.'
  );
  await pair.hover();
  await toggle.click();
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(0);
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

test('Enter and boundary arrows flow between already-visible pairs without resetting the scroll position', async ({
  page
}) => {
  await open(page);
  const first = row(page).locator('.target-text'),
    second = row(page, 2).locator('.target-text');
  await first.focus();
  const before = await page.locator('.text-scroll').evaluate(node => node.scrollTop);
  await first.press('Enter');
  await expect(second).toBeFocused();
  expect(await page.locator('.text-scroll').evaluate(node => node.scrollTop)).toBeCloseTo(before, 0);
  await second.press('ArrowUp');
  await expect(first).toBeFocused();
  expect(await page.locator('.text-scroll').evaluate(node => node.scrollTop)).toBeCloseTo(before, 0);
  await expect(first).toHaveText('Tibetan text.');
  await expect(second).toHaveText('Tibetan text.');
});

test('alignment loading can be cancelled without a delayed drawer reopening', async ({page}) => {
  await open(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const toggle = row(page).getByRole('button', {name: 'Alignment', exact: true});
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (entered = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route(`**/api/editions/${eid}/segments/1`, async route => {
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await row(page).hover();
  await toggle.click();
  await sent;
  await row(page).hover();
  await toggle.click();
  release();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(page.locator('.inspector-shell:not(.versions-shell)')).toBeHidden();
  await row(page).hover();
  await toggle.click();
  await expect(page.locator('.inspector')).toBeVisible();
  await settle(page);
  await row(page).hover();
  await toggle.click();
  await expect(page.locator('.inspector-shell:not(.versions-shell)')).toBeHidden();
});

test('Ready rejects duplicate activation while its exact checkpoint is in flight', async ({page}) => {
  await open(page);
  const ready = row(page).locator('.ready-action');
  let writes = 0;
  await page.route('**/segments/1/ready', async route => {
    writes++;
    await route.continue();
  });
  // R pressed twice at once, from the passage.
  await row(page).evaluate(node => {
    for (let n = 0; n < 2; n++)
      node.dispatchEvent(new KeyboardEvent('keydown', {key: 'r', bubbles: true, cancelable: true}));
  });
  await expect(ready).toHaveAttribute('data-ready', 'true');
  expect(writes).toBe(1);
  await expect(ready).not.toHaveAttribute('aria-busy', 'true');
  await expect(ready.locator('svg')).toHaveCount(1);
});

test('collapse moves following pairs continuously with no overlap or last-frame jump', async ({page}) => {
  await open(page);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await settle(page);
  const samples = await page.evaluate(async () => {
    const first = document.querySelector<HTMLElement>('.pair-row[data-segment="1"]')!,
      next = document.querySelector<HTMLElement>('.pair-row[data-segment="2"]')!;
    const values: {height: number; gap: number; time: number}[] = [],
      start = performance.now();
    first.querySelector<HTMLButtonElement>('.source-word-action')!.click();
    while (performance.now() - start < 450) {
      // ResizeObserver arranges virtual rows after rAF, before paint. Sample that committed frame.
      await new Promise<void>(resolve => requestAnimationFrame(() => setTimeout(resolve, 0)));
      const a = first.getBoundingClientRect(),
        b = next.getBoundingClientRect();
      values.push({height: a.height, gap: b.top - a.bottom, time: performance.now() - start});
    }
    return values;
  });
  expect(new Set(samples.map(s => Math.round(s.height))).size).toBeGreaterThan(5);
  expect(Math.max(...samples.map(s => Math.abs(s.gap)))).toBeLessThan(2);
  for (let i = 1; i < samples.length; i++)
    expect(samples[i].height).toBeLessThanOrEqual(samples[i - 1].height + 1);
  await expect(row(page).locator('.word-boundary-editor')).toHaveCount(0);
  await writeFile('test-results/pair-flow-collapse.json', JSON.stringify(samples, null, 2));
});

test('stacked narrow editor retains the quiet tool rail and exact toggle state', async ({page}) => {
  await page.setViewportSize({width: 740, height: 1000});
  await open(page);
  const pair = row(page);
  const rect = await pair.evaluate(node => ({scroll: node.scrollWidth, width: node.clientWidth}));
  expect(rect.scroll).toBeLessThanOrEqual(rect.width + 1);
  await pair.hover();
  await pair.getByRole('button', {name: 'Alignment', exact: true}).click();
  await settle(page);
  await expect(page.locator('.inspector')).toBeVisible();
  await page.locator('.inspector-header').getByRole('button', {name: 'Close inspector', exact: true}).click();
  await expect(pair.locator('.alignment-action')).toHaveAttribute('aria-pressed', 'false');
});

test('boundary changes made while saving remain available for explicit recovery', async ({page}) => {
  await open(page);
  const pair = row(page),
    toggle = pair.locator('.source-word-action');
  await pair.hover();
  await toggle.click();
  const reason = page.getByLabel('Word grouping reason', {exact: true});
  // Select across the words on the Tibetan line itself; Backspace joins them.
  await expect(pair.locator('.source-word')).toHaveCount(4);
  await expect(pair.locator('.source-text')).toBeFocused();
  await pair.locator('.source-text').evaluate(node => {
    const words = node.querySelectorAll('.source-word');
    getSelection()!.setBaseAndExtent(
      words[0].firstChild!,
      0,
      words[words.length - 2].lastChild!,
      words[words.length - 2].textContent!.length
    );
  });
  await page.keyboard.press('Backspace');
  await expect(pair.locator('.source-word')).toHaveCount(2);
  await reason.fill('The submitted grouping reason.');
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (entered = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  await page.route('**/segments/1/source-tokens', async route => {
    const response = await route.fetch();
    entered();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Done with word boundaries', exact: true}).click();
  await sent;
  await reason.fill('Later reasoning must not disappear.');
  release();
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(0);
  await pair.hover();
  await toggle.click();
  await page.getByRole('button', {name: 'Review recovered boundaries', exact: true}).click();
  await expect(reason).toHaveValue('Later reasoning must not disappear.');
  await expect(pair.locator('.source-text')).toHaveText('བོད་ ཡིག།');
});

test('opening Alignment during an inline expansion settles to the exact natural content height', async ({
  page
}) => {
  await open(page);
  const pair = row(page);
  await pair.hover();
  await pair.locator('.source-word-action').click();
  await pair.hover();
  await pair.locator('.alignment-action').click();
  await expect(page.locator('.inspector')).toBeVisible();
  await expect
    .poll(() =>
      pair
        .locator('.pair-disclosure')
        .evaluate(node =>
          Math.abs(
            node.getBoundingClientRect().height - node.firstElementChild!.getBoundingClientRect().height
          )
        )
    )
    .toBeLessThan(1);
  await expect(pair.locator('.source-word-action')).toHaveAttribute('aria-expanded', 'true');
  await expect(pair.locator('.alignment-action')).toHaveAttribute('aria-expanded', 'true');
});

test('a completed disclosure never leaves an old scroll anchor behind after navigation', async ({page}) => {
  const p = await (await page.request.post('/__test/appearance/project?unique=true', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const go = async (id: number) => {
    await goToPassage(page, id);
    await expect(row(page, id).locator('.source-text')).toBeVisible();
  };
  await go(20);
  const toggle = row(page, 20).locator('.source-word-action');
  await row(page, 20).hover();
  await toggle.click();
  await expect(row(page, 20).locator('.word-boundary-editor')).toBeVisible();
  await settle(page);
  await row(page, 20).hover();
  await toggle.click();
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
  await go(5);
  const visible = () =>
    row(page, 5)
      .locator('.source-text')
      .evaluate(node => {
        const rect = node.getBoundingClientRect(),
          viewport = document.querySelector('.text-scroll')!.getBoundingClientRect();
        return rect.bottom > viewport.top && rect.top < viewport.bottom;
      });
  await expect.poll(visible).toBe(true);
  await page.setViewportSize({width: 1480, height: 1000});
  await settle(page);
  await expect.poll(visible).toBe(true);
});
