import {chooseProject, goToPassage, openSettings} from './navigation_helpers';
import {selectView} from './view_helpers';
import {test, expect, type Page} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
import {cpus, platform, totalmem} from 'node:os';
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function fixture(page: Page) {
  const p = await (
    await page.request.post('/__test/source/project', {headers: {'X-Kanava-Client': 'source-tests'}})
  ).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
/** Sources is a command (⌘K) into Settings' project Sources; its entry names the source edition in use. */
async function sources(page: Page, current: string, open = true) {
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('Sources');
  const option = page.getByRole('dialog', {name: 'Search', exact: true}).getByRole('option').first();
  await expect(option).toContainText('Sources');
  await expect(option).toContainText(current);
  await page.keyboard.press(open ? 'Enter' : 'Escape');
  if (open)
    await expect(
      page
        .getByRole('region', {name: 'Settings', exact: true})
        .getByRole('region', {name: 'Sources', exact: true})
    ).toBeVisible();
}
async function edit(page: Page) {
  await sources(page, 'Original source');
  await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  const target = page.getByRole('textbox', {name: 'Tibetan passage 1', exact: true});
  await expect(target).toBeVisible();
  return target;
}
async function saved(page: Page) {
  await expect(page.locator('.source-edit-status')).toHaveText('Draft saved');
}
async function checkpoint(page: Page, reason?: string) {
  await page.getByRole('button', {name: 'Finish', exact: true}).click();
  if (reason) await page.getByLabel('Reason for the change', {exact: true}).fill(reason);
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  await expect(page.locator('.text-scroll.continuous-editor[data-mounted="true"]')).toBeVisible();
  await sources(page, 'Edited source', false);
}

test('inline source drafts autosave, reload, split/join and checkpoint exact lineage with fresh editions', async ({
  page
}) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  const p = await fixture(page),
    target = await edit(page);
  const text = 'བོད་ ཡིག་གསར།';
  await target.fill(text);
  await saved(page);
  // Reload reopens Edit source from the saved workspace; one still saving would come back as workspace recovery instead.
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/projects/${p.project.project_id}/workspace`)).json()).preferences
          .sourceDraftId
    )
    .toBeTruthy();
  await page.reload();
  await expect(target).toHaveText(text);
  await expect(page.locator('.source-edit-row[data-segment="1"] .source-was')).toContainText('བོད་ ཡིག།');
  await target.evaluate(node => {
    node.focus();
    const range = document.createRange();
    range.setStart(node.firstChild!, 4);
    range.collapse(true);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await page
    .locator('.source-edit-row[data-segment="1"]')
    .getByRole('button', {name: 'Split here', exact: true})
    .click();
  await expect(target.locator('.source-part')).toHaveCount(2);
  await page
    .locator('.source-edit-row[data-segment="1"]')
    .getByRole('button', {name: 'Merge with next', exact: true})
    .click();
  await saved(page);
  await page.getByRole('button', {name: 'Finish', exact: true}).click();
  await page
    .getByLabel('Reason for the change', {exact: true})
    .fill('Correct the transcription and group the reading.');
  await page.getByText('See every passage', {exact: true}).click();
  await expect(page.locator('.source-segment-preview section')).toHaveCount(2);
  await expect(page.locator('.source-segment-preview section').last()).toContainText('ཆོས་ཀྱི་དབྱིངས།');
  await page.screenshot({path: 'test-results/source-preview.png'});
  await page.getByRole('dialog').getByRole('button', {name: 'Close', exact: true}).click();
  await page.screenshot({path: 'test-results/source-editor.png'});
  await checkpoint(page);
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const source = detail.source_editions.find((s: any) => !s.is_original);
  expect(detail.editions).toHaveLength(4);
  const original = await (
    await page.request.get(`/api/sources/${p.source_edition.active_text_version_id}`)
  ).json();
  const child = await (await page.request.get(`/api/sources/${source.active_text_version_id}`)).json();
  expect(original.version.source_text).toBe('བོད་ ཡིག།\n\nཆོས་ཀྱི་དབྱིངས།');
  expect(child.version.source_text).toBe(text + '\n\nཆོས་ཀྱི་དབྱིངས།');
  const lineage = await (
    await page.request.get(`/api/sources/${source.active_text_version_id}/lineage`)
  ).json();
  expect(lineage.entries).toEqual([
    {parent_segment_ids: [1, 2], child_segment_ids: [1, 2], relation: 'split_merged'}
  ]);
  const selected = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(detail.editions.find((e: any) => e.translation_edition_id === selected).text_version_id).toBe(
    source.active_text_version_id
  );
  expect((await (await page.request.get(`/api/editions/${selected}/segments/1`)).json()).head).toBeNull();
  await sources(page, 'Edited source');
  const edited = page
    .locator('.source-edition-entry')
    .filter({has: page.locator('h4', {hasText: /^Edited source/})});
  await edited.getByText('Source correspondence', {exact: true}).click();
  await expect(edited).toContainText('1, 2 → 1, 2 · split merged');
  expect(errors).toEqual([]);
});

test('Split here takes a selection: the text after it becomes the new passage', async ({page}) => {
  const p = await fixture(page),
    target = await edit(page),
    row = page.locator('.source-edit-row[data-segment="1"]'),
    split = row.getByRole('button', {name: 'Split here', exact: true}),
    parts = target.locator('.source-part');
  // The passage as imported, 'བོད་ ཡིག།': a split is a finished edit on its own, with no word corrected.
  const first = 'བོད་',
    second = 'ཡིག།',
    text = first + ' ' + second,
    space = first.length;
  const select = (start: number, end: number) =>
    target.evaluate(
      (node, [start, end]) => {
        node.focus();
        // Each part of a split passage is a line of its own.
        const range = document.createRange(),
          walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
        let at = 0;
        for (let text = walker.nextNode(); text; text = walker.nextNode()) {
          const length = text.textContent!.length;
          if (start >= at && start <= at + length) range.setStart(text, start - at);
          if (end >= at && end <= at + length) range.setEnd(text, end - at);
          at += length;
        }
        getSelection()!.removeAllRanges();
        getSelection()!.addRange(range);
      },
      [start, end]
    );
  await expect(target).toHaveText(text);
  // Everything selected leaves no text on either side: it says so and splits nothing.
  await select(0, text.length);
  await split.click();
  await expect(page.getByText('A split needs text on both sides of it.', {exact: true})).toBeVisible();
  await expect(parts).toHaveCount(0);
  // A selection that runs to the end has nothing after it, so it becomes the new passage itself.
  await select(space + 1, text.length);
  await split.click();
  expect(await parts.allTextContents()).toEqual([first + ' ', second]);
  await row.getByRole('button', {name: 'Undo split', exact: true}).click();
  await expect(parts).toHaveCount(0);
  // So does one that runs to the next split.
  await select(text.length - 1, text.length - 1);
  await split.click();
  await select(space + 1, text.length - 1);
  await split.click();
  expect(await parts.allTextContents()).toEqual([first + ' ', 'ཡིག', '།']);
  await row.getByRole('button', {name: 'Undo split', exact: true}).click();
  await expect(parts).toHaveCount(0);
  // The space between two phrases selected: the second phrase is the new passage, and the space stays.
  await select(space, space + 1);
  await split.click();
  expect(await parts.allTextContents()).toEqual([first + ' ', second]);
  // A split already there is not made again, and never leaves a part that holds only the space.
  await split.click();
  await expect(page.getByText('This passage already splits there.', {exact: true})).toBeVisible();
  await select(space, space);
  await split.click();
  expect(await parts.allTextContents()).toEqual([first + ' ', second]);
  await saved(page);
  // No reason typed: finishing asks for it in its own dialog, and says what a split did.
  await page.getByRole('button', {name: 'Finish', exact: true}).click();
  await expect(page.getByRole('dialog').getByLabel('Reason for the change', {exact: true})).toHaveValue(
    'Split passage 1.'
  );
  await page.getByRole('button', {name: 'Finish and translate', exact: true}).click();
  await expect(page.getByRole('region', {name: 'Edit source', exact: true})).toHaveCount(0);
  const detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json(),
    source = detail.source_editions.find((s: any) => !s.is_original);
  const child = await (await page.request.get(`/api/sources/${source.active_text_version_id}`)).json();
  expect(child.version.source_text).toBe(text + '\n\nཆོས་ཀྱི་དབྱིངས།');
  const lineage = await (
    await page.request.get(`/api/sources/${source.active_text_version_id}/lineage`)
  ).json();
  expect(lineage.entries[0]).toMatchObject({parent_segment_ids: [1], child_segment_ids: [1, 2]});
  await expect(page.locator('.pair-row[data-segment="2"] .source-text')).toHaveText(second);
});

test('Edit source is one bar over one column: nothing to fill in until Finish, and splits outlive a correction', async ({
  page
}) => {
  await fixture(page);
  const target = await edit(page),
    place = page.getByRole('region', {name: 'Edit source', exact: true}),
    row = page.locator('.source-edit-row[data-segment="1"]'),
    finish = place.getByRole('button', {name: 'Finish', exact: true});
  await expect(place).toContainText('Your translation stays as it is until you press Finish.');
  await expect(finish).toBeDisabled();
  await expect(place.getByRole('button', {name: 'Discard changes', exact: true})).toBeDisabled();
  await expect(place.locator('input')).toHaveCount(0);
  await target.click();
  await page.keyboard.press('Home');
  for (let i = 0; i < 'བོད་ '.length; i++) await page.keyboard.press('ArrowRight');
  await row.getByRole('button', {name: 'Split here', exact: true}).click();
  const parts = target.locator('.source-part');
  await expect(parts).toHaveCount(2);
  const [first, second] = await parts.allTextContents();
  // A letter typed in either part stays in it, and the passage stays split.
  await page.keyboard.type('ཀ');
  expect(await parts.allTextContents()).toEqual([first, 'ཀ' + second]);
  await expect(row.locator('.source-was')).toBeVisible();
  // Backspace where a part begins joins it to the one before.
  await page.keyboard.press('Backspace');
  await page.keyboard.press('Backspace');
  await expect(parts).toHaveCount(0);
  await expect(row.locator('.source-was')).toBeHidden();
  await page.keyboard.press(`${ctrl}+z`);
  await expect(parts).toHaveCount(2);
  await saved(page);
  await finish.click();
  await expect(page.getByRole('dialog').getByLabel('Reason for the change', {exact: true})).toHaveValue(
    'Split passage 1.'
  );
});

test('source undo spans passages and native Tibetan composition never saves an intermediate reading', async ({
  page
}) => {
  await fixture(page);
  const first = await edit(page);
  const second = page.getByRole('textbox', {name: 'Tibetan passage 2', exact: true});
  const original = await first.innerText(),
    secondOriginal = await second.innerText();
  await first.fill('བོད་གསར།');
  await second.fill('ཆོས་གསར།');
  await first.click();
  await first.press(`${ctrl}+z`);
  await expect(second).toHaveText(secondOriginal);
  await second.press(`${ctrl}+z`);
  await expect(first).toHaveText(original);
  await first.press(`${ctrl}+Shift+z`);
  await expect(first).toHaveText('བོད་གསར།');
  await first.fill('');
  await saved(page);
  const cdp = await page.context().newCDPSession(page);
  let saves = 0;
  page.on('request', r => {
    if (r.method() === 'PUT' && /\/source-drafts\/[^/]+$/.test(new URL(r.url()).pathname)) saves++;
  });
  await cdp.send('Input.imeSetComposition', {text: 'ཆོས', selectionStart: 3, selectionEnd: 3});
  await expect(first).toHaveText('ཆོས');
  await page.waitForTimeout(650);
  expect(saves).toBe(0);
  await cdp.send('Input.insertText', {text: 'ཆོས།'});
  await expect(first).toHaveText('ཆོས།');
  await saved(page);
  expect(saves).toBe(1);
  await first.press(`${ctrl}+z`);
  await expect(first).toBeEmpty();
  await cdp.detach();
  await page.getByRole('button', {name: 'Discard changes', exact: true}).click();
  await page
    .getByRole('dialog', {name: 'Discard your changes?', exact: true})
    .getByRole('button', {name: 'Discard changes', exact: true})
    .click();
  await expect(page.locator('.text-scroll.continuous-editor[data-mounted="true"]')).toBeVisible();
  await sources(page, 'Original source', false);
});

test('source recovery retains exact clipboard Unicode after transport failure and reload', async ({page}) => {
  const p = await fixture(page),
    target = await edit(page);
  await page.route('**/api/source-drafts/*', route =>
    route.request().method() === 'PUT' ? route.abort() : route.continue()
  );
  const exact = '\uFEFFབོད་ e\u0301 😀\r\nཆོས།';
  await target.evaluate((node, text) => {
    node.focus();
    const range = document.createRange();
    range.selectNodeContents(node);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
    const data = new DataTransfer();
    data.setData('text/plain', text);
    node.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: data}));
  }, exact);
  await expect(page.locator('.source-edit-status')).toContainText('Not saved');
  page.on('dialog', d => d.accept());
  await page.reload();
  await page.getByRole('button', {name: 'Review local recovery', exact: true}).click();
  await page.unroute('**/api/source-drafts/*');
  await page.getByRole('button', {name: 'Restore local source draft', exact: true}).click();
  await saved(page);
  const drafts = await (await page.request.get(`/api/projects/${p.project.project_id}/source-drafts`)).json();
  expect(drafts[0].passages[0].text).toBe(exact);
  await page.reload();
  expect(await target.textContent()).toBe(exact);
});

test('two source windows explicitly resolve a stale revision and retain the displaced immutable draft', async ({
  page,
  browser
}) => {
  const p = await fixture(page),
    first = await edit(page);
  // A fresh browser restores the acknowledged portable source-draft choice.
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/projects/${p.project.project_id}/workspace`)).json()).preferences
          .sourceDraftId
    )
    .toBeTruthy();
  const otherContext = await browser.newContext();
  const other = await otherContext.newPage();
  await other.goto('http://127.0.0.1:8754/');
  await chooseProject(other, new RegExp(p.project.title));
  const second = other.getByRole('textbox', {name: 'Tibetan passage 1', exact: true});
  await expect(second).toBeVisible();
  await first.fill('བོད་གསར།');
  await saved(page);
  await second.fill('བོད་རྙིང།');
  await expect(other.locator('.source-edit-status')).toContainText('Changed elsewhere');
  await other.getByRole('button', {name: 'Review local recovery', exact: true}).click();
  await expect(other.getByRole('dialog')).toContainText('བོད་གསར།');
  await expect(other.getByRole('dialog')).toContainText('བོད་རྙིང།');
  await other.getByRole('button', {name: 'Restore local source draft', exact: true}).click();
  await saved(other);
  await page.reload();
  await expect(first).toHaveText('བོད་རྙིང།');
  await otherContext.close();
});

test('20,000-passage source workspace keeps bounded rows and durable edits at the end of the text', async ({
  page
}) => {
  test.setTimeout(120000);
  const p = await (
    await page.request.post('/__test/reader/scale', {
      headers: {'X-Kanava-Client': 'source-scale'},
      timeout: 60000
    })
  ).json();
  await page.goto('/');
  await chooseProject(page, /Long reading acceptance fixture/);
  await selectView(page, 'editor');
  await goToPassage(page, 1);
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  await edit(page);
  const before = performance.now();
  await goToPassage(page, 19500);
  const target = page.getByRole('textbox', {name: 'Tibetan passage 19500', exact: true});
  await expect(target).toBeVisible();
  const navigation = performance.now() - before;
  await expect
    .poll(() =>
      target.evaluate(node => {
        const range = document.createRange();
        range.setStart(node.firstChild!, 0);
        range.collapse(true);
        return (
          range.getBoundingClientRect().top -
          Math.max(
            document.querySelector('.text-scroll')!.getBoundingClientRect().top,
            document.querySelector('.text-scroll .reading-toolbar')?.getBoundingClientRect().bottom ?? 0
          )
        );
      })
    )
    .toBeGreaterThanOrEqual(-1);
  const original = await target.innerText();
  await target.fill(original + ' གསར།');
  await saved(page);
  await goToPassage(page, 1);
  await page.getByRole('textbox', {name: 'Tibetan passage 1', exact: true}).click();
  await expect(target).toHaveCount(0);
  await goToPassage(page, 19500);
  await expect(target).toHaveText(original + ' གསར།');
  await expect
    .poll(() =>
      target.evaluate(node => {
        const range = document.createRange();
        range.setStart(node.firstChild!, 0);
        range.collapse(true);
        return (
          range.getBoundingClientRect().top -
          Math.max(
            document.querySelector('.text-scroll')!.getBoundingClientRect().top,
            document.querySelector('.text-scroll .reading-toolbar')?.getBoundingClientRect().bottom ?? 0
          )
        );
      })
    )
    .toBeGreaterThanOrEqual(-1);
  const mounted = await page.locator('.source-edit-row').count();
  expect(mounted).toBeLessThan(120);
  await page.screenshot({path: 'test-results/source-scale.png'});
  await writeFile(
    'test-results/source-scale.json',
    JSON.stringify(
      {
        fixture: p.scale,
        machine: {cpu: cpus()[0].model, platform: platform(), memory_gb: totalmem() / 1024 ** 3},
        warm_passage_navigation_ms: navigation,
        mounted_rows: mounted
      },
      null,
      2
    ) + '\n'
  );
  expect(navigation).toBeLessThan(1000);
});

test('advancing a derived source retains earlier translations and permits switching back to the original', async ({
  page
}) => {
  const p = await fixture(page);
  let target = await edit(page);
  await target.fill('བོད་གསར།');
  await checkpoint(page, 'First correction');
  let detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const source = detail.source_editions.find((s: any) => !s.is_original);
  const firstVersion = source.active_text_version_id;
  await sources(page, 'Edited source');
  await page
    .locator('.source-edition-entry')
    .filter({has: page.locator('h4', {hasText: /^Edited source/})})
    .getByRole('button', {name: 'Edit source', exact: true})
    .click();
  target = page.getByRole('textbox', {name: 'Tibetan passage 1', exact: true});
  await expect(target).toHaveText('བོད་གསར།');
  await target.fill('བོད་གསར་པ།');
  await checkpoint(page, 'Second correction');
  detail = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  expect(detail.source_editions).toHaveLength(2);
  expect(detail.editions).toHaveLength(6);
  expect(detail.source_editions.find((s: any) => !s.is_original).active_text_version_id).not.toBe(
    firstVersion
  );
  await sources(page, 'Edited source');
  await page.getByRole('button', {name: /Open earlier source/}).click();
  await expect(page.locator('[data-segment="1"] .source-text')).toHaveText('བོད་གསར།');
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect(detail.editions.find((e: any) => e.translation_edition_id === edition).text_version_id).toBe(
    firstVersion
  );
  await sources(page, 'Edited source');
  await page
    .locator('.source-edition-entry')
    .filter({has: page.locator('h4', {hasText: /^Original source/})})
    .getByRole('button', {name: 'Use this source edition', exact: true})
    .click();
  await expect(page.locator('[data-segment="1"] .source-text')).toHaveText('བོད་ ཡིག།');
});

test('source editing uses editor typography and preserves a Tibetan selection through live controls', async ({
  page
}) => {
  await fixture(page);
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('editor');
  const size = page.locator('[data-parameter="bo-size"] input[type="number"]');
  await size.fill('30');
  await size.press('Tab');
  await expect(page.locator('[data-segment="1"] .source-text')).toHaveCSS('font-size', '30px');
  // Appearance is in Settings, over the text: close it to switch views, then reopen it.
  const close = () =>
    page
      .getByRole('region', {name: 'Settings', exact: true})
      .getByRole('button', {name: 'Close Settings', exact: true})
      .click();
  await close();
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.text-scroll.continuous-reader[data-mounted="true"]')).toBeVisible();
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('reader');
  await size.fill('34');
  await size.press('Tab');
  await expect(page.locator('[data-segment="1"] .source-text')).toHaveCSS('font-size', '34px');
  await close();
  const source = await edit(page);
  await expect(source).toHaveCSS('font-size', '30px');
  await source.evaluate(node => {
    node.focus();
    const range = document.createRange();
    range.setStart(node.firstChild!, 0);
    range.setEnd(node.firstChild!, 4);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await openSettings(page, 'Appearance');
  await page.getByLabel('Edit appearance for', {exact: true}).selectOption('editor');
  await size.fill('32');
  await size.press('Tab');
  await close();
  await expect(source).toHaveCSS('font-size', '32px');
  await expect.poll(() => page.evaluate(() => getSelection()!.toString())).toBe('བོད་');
  await expect(source).toBeFocused();
});

test('an original source object offers neither a split nor a join', async ({page}) => {
  // The library refuses to split or join an original object (#214); the editor reads which passages are objects from
  // the draft's index (#222). Passage 2 is made one here, so a text passage precedes it.
  await page.route(
    url => url.pathname.startsWith('/api/source-drafts/') && url.pathname.endsWith('/index'),
    async route => {
      const response = await route.fetch(),
        index = await response.json();
      for (const item of index.items) if (item.segment_id === 2) item.fixed_boundaries = true;
      await route.fulfill({response, json: index});
    }
  );
  await fixture(page);
  await edit(page);
  const row = (id: number) => page.locator(`.source-edit-row[data-segment="${id}"]`);
  await expect(row(2).getByRole('button', {name: 'Split here', exact: true})).toBeDisabled();
  await expect(row(2).getByRole('button', {name: 'Merge with next', exact: true})).toBeDisabled();
  // The text passage before the object may be split, but never joined to the object after it.
  await expect(row(1).getByRole('button', {name: 'Split here', exact: true})).toBeEnabled();
  await expect(row(1).getByRole('button', {name: 'Merge with next', exact: true})).toBeDisabled();
});
