import {chooseProject, goToPassage} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
import {cpus, platform, totalmem} from 'node:os';
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function open(page: Page) {
  await page.request.post('/__test/appearance/project', {headers: {'X-Kanava-Client': 'editor'}});
  await page.goto('/');
  await chooseProject(page, /Appearance acceptance fixture/);
  await goToPassage(page, 1);
  return page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
}

test('inline undo restores text and emphasis across durable saves', async ({page}) => {
  const target = await open(page);
  await target.fill('Plain text.');
  await target.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await page.getByRole('button', {name: 'Italic', exact: true}).click();
  await expect(target.locator('i,em')).toHaveText('Plain text.');
  await target.press(`${ctrl}+z`);
  await expect(target.locator('i,em')).toHaveCount(0);
  await expect(target).toHaveText('Plain text.');
  await target.press(`${ctrl}+Shift+z`);
  await expect(target.locator('i,em')).toHaveText('Plain text.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await page.reload();
  await expect(target.locator('i,em')).toHaveText('Plain text.');
});

test('Enter and boundary arrows navigate passages while Shift Enter retains an exact line break', async ({
  page
}) => {
  const target = await open(page);
  await target.fill('Line one');
  await target.press(ctrl === 'Meta' ? 'Meta+ArrowRight' : 'End');
  await target.press('Shift+Enter');
  await page.keyboard.type('Line two');
  expect(await target.innerText()).toBe('Line one\nLine two');
  await target.press('Enter');
  const next = page.getByRole('textbox', {name: 'Translation passage 2', exact: true});
  await expect(next).toBeFocused();
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  expect((await (await page.request.get(`/api/editions/${edition}/segments/1`)).json()).draft.text).toBe(
    'Line one\nLine two'
  );
  await next.press('ArrowUp');
  await expect(target).toBeFocused();
  await target.evaluate(node => {
    const range = document.createRange();
    range.setStart(document.createTreeWalker(node, NodeFilter.SHOW_TEXT).nextNode()!, 2);
    range.collapse(true);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await target.press('ArrowDown');
  await expect(target).toBeFocused();
  await target.press(ctrl === 'Meta' ? 'Meta+ArrowRight' : 'End');
  await target.press(ctrl === 'Meta' ? 'Meta+ArrowDown' : 'Control+End');
  await target.press('ArrowDown');
  await expect(next).toBeFocused();
});

test('Tibetan composition defers saves and keyboard commands, then becomes one undoable edit', async ({
  page
}) => {
  const target = await open(page);
  await target.fill('Before');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  let saves = 0;
  page.on('request', request => {
    if (request.method() === 'PUT' && request.url().endsWith('/segments/1/draft')) saves++;
  });
  await target.evaluate(node => {
    node.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
    node.textContent = 'བོད་';
    node.dispatchEvent(
      new InputEvent('input', {bubbles: true, isComposing: true, inputType: 'insertCompositionText'})
    );
    node.dispatchEvent(new KeyboardEvent('keydown', {bubbles: true, key: 'Enter', isComposing: true}));
  });
  // Two animation frames and a real save debounce: no checkpoint may contain partial composition.
  await expect
    .poll(
      async () => (await (await page.request.get(`/api/editions/${edition}/segments/1`)).json()).draft.text,
      {timeout: 1500}
    )
    .toBe('Before');
  await page.waitForTimeout(600);
  expect(saves).toBe(0);
  await expect(target).toBeFocused();
  await target.evaluate(node =>
    node.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true, data: 'བོད་'}))
  );
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  expect(saves).toBe(1);
  await target.press(`${ctrl}+z`);
  await expect(target).toHaveText('Before');
});

test('failed saves recover exact rich text and are retried without inventing a conflict', async ({page}) => {
  const target = await open(page);
  await target.fill('Retained rich text.');
  await page.route('**/segments/1/draft', route => route.abort());
  await target.evaluate(node => {
    const r = document.createRange();
    r.selectNodeContents(node);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(r);
  });
  await page.getByRole('button', {name: 'Bold', exact: true}).click();
  await expect(page.locator('[data-segment="1"] .save-status')).toContainText('Not saved');
  page.on('dialog', dialog => dialog.accept());
  await page.reload();
  await page
    .locator('[data-segment="1"]')
    .getByRole('button', {name: 'Review recovered local draft'})
    .click();
  await page.unroute('**/segments/1/draft');
  await page.getByRole('dialog').getByRole('button', {name: 'Restore as a new draft', exact: true}).click();
  await expect(target.locator('b,strong')).toHaveText('Retained rich text.');
  await page.reload();
  await expect(target.locator('b,strong')).toHaveText('Retained rich text.');
});

test('20,000-passage editor keeps typing mounted, recycles idle rows and retains late-passage drafts', async ({
  page
}) => {
  test.setTimeout(120000);
  const fixture = await (
    await page.request.post('/__test/reader/scale', {
      headers: {'X-Kanava-Client': 'editor-scale'},
      timeout: 60000
    })
  ).json();
  await page.goto('/');
  await chooseProject(page, /Long reading acceptance fixture/);
  const before = performance.now();
  await goToPassage(page, 19500);
  const target = page.getByRole('textbox', {name: 'Translation passage 19500', exact: true});
  await expect(target).toBeVisible();
  const navigation = performance.now() - before;
  await expect
    .poll(() =>
      page.locator('[data-segment="19500"] .source-text').evaluate(node => {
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
  await target.fill('A draft at passage 19500.');
  await expect(page.locator('[data-segment="19500"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await target.evaluate(node => (node.dataset.retained = 'original-node'));
  await page.locator('.text-scroll').evaluate(node => {
    node.scrollTop += 6000;
  });
  await expect(target).toHaveAttribute('data-retained', 'original-node');
  await expect(target).toBeFocused();
  await page.keyboard.type(' Kept.');
  await expect(target).toContainText('Kept.');
  await goToPassage(page, 1);
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).click();
  await expect(target).toHaveCount(0);
  expect(await page.locator('.editing-unit').count()).toBeLessThan(120);
  await goToPassage(page, 19500);
  await expect(target).toHaveText('A draft at passage 19500. Kept.');
  await target.press(`${ctrl}+z`);
  await expect(target).toHaveText('A draft at passage 19500.');
  await page.screenshot({path: 'test-results/editor-scale.png'});
  await writeFile(
    'test-results/editor-scale.json',
    JSON.stringify(
      {
        fixture: fixture.scale,
        machine: {cpu: cpus()[0].model, platform: platform(), memory_gb: totalmem() / 1024 ** 3},
        warm_passage_navigation_ms: navigation,
        mounted_rows: await page.locator('.editing-unit').count()
      },
      null,
      2
    ) + '\n'
  );
  expect(navigation).toBeLessThan(1000);
});

test('undo follows the latest edit across passages and restores its selection', async ({page}) => {
  const first = await open(page);
  const before = await first.innerText();
  await first.fill('First changed.');
  const second = page.getByRole('textbox', {name: 'Translation passage 2', exact: true});
  const secondBefore = await second.innerText();
  await second.fill('Second changed.');
  await first.click();
  await first.press(`${ctrl}+z`);
  await expect(second).toHaveText(secondBefore);
  await expect(second).toBeFocused();
  await second.press(`${ctrl}+z`);
  await expect(first).toHaveText(before);
  await expect(first).toBeFocused();
  await first.press(`${ctrl}+Shift+z`);
  await expect(first).toHaveText('First changed.');
  await first.press(`${ctrl}+Shift+z`);
  await expect(second).toHaveText('Second changed.');
});

test('Chromium native IME composition commits Tibetan as a single undo step', async ({page}) => {
  const target = await open(page);
  await target.fill('');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  const cdp = await page.context().newCDPSession(page);
  let saves = 0;
  page.on('request', r => {
    if (r.method() === 'PUT' && r.url().endsWith('/segments/1/draft')) saves++;
  });
  await cdp.send('Input.imeSetComposition', {text: 'ཆོས', selectionStart: 3, selectionEnd: 3});
  await expect(target).toHaveText('ཆོས');
  await page.waitForTimeout(600);
  expect(saves).toBe(0);
  await cdp.send('Input.insertText', {text: 'ཆོས།'});
  await expect(target).toHaveText('ཆོས།');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await target.press(`${ctrl}+z`);
  await expect(target).toBeEmpty();
  await cdp.detach();
});

test('multiline rich text uses exact scalar offsets for formatting, links and undo', async ({page}) => {
  const target = await open(page);
  await target.evaluate(node => {
    node.dispatchEvent(new InputEvent('beforeinput', {bubbles: true, inputType: 'insertText'}));
    node.innerHTML = '<em>A😀</em><div><em>ཆོས་</em></div><div><br></div><div><strong>B</strong></div>';
    node.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText'}));
  });
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const state = await (await page.request.get(`/api/editions/${edition}/segments/1`)).json();
  expect(state.draft.text).toBe('A😀\nཆོས་\n\nB');
  expect(state.draft.marks).toEqual([
    {start: 0, end: 2, kind: 'italic', href: null},
    {start: 3, end: 7, kind: 'italic', href: null},
    {start: 9, end: 10, kind: 'bold', href: null}
  ]);
  await target.evaluate(node => {
    const text = node.querySelector(':scope > div em')!.firstChild!;
    const r = document.createRange();
    r.selectNodeContents(text);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(r);
  });
  await page.getByRole('button', {name: 'Link', exact: true}).click();
  await page.getByLabel('Link URL').fill('https://example.org/term');
  await page.getByRole('button', {name: 'Apply link', exact: true}).click();
  await expect(target.locator('a')).toHaveText('ཆོས་');
  await expect(target.locator('a')).toHaveAttribute('href', 'https://example.org/term');
  await target.press(`${ctrl}+z`);
  await expect(target.locator('a')).toHaveCount(0);
  await target.press(`${ctrl}+Shift+z`);
  await expect(target.locator('a')).toHaveText('ཆོས་');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await page.reload();
  await expect(target.locator('a')).toHaveText('ཆོས་');
  expect(
    (await (await page.request.get(`/api/editions/${edition}/segments/1`)).json()).draft.marks
  ).toContainEqual({start: 3, end: 7, kind: 'link', href: 'https://example.org/term'});
});

test('undoing accepted alignment retains its immutable revision and clears Ready', async ({page}) => {
  await open(page);
  const row = page.locator('[data-segment="3"]');
  const target = row.getByRole('textbox', {name: 'Translation passage 3', exact: true});
  await target.fill('Space.');
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await expect(page.locator('.token-bank')).toHaveCount(2);
  for (const token of await page.locator('.token-bank .token').all()) await token.click();
  await page.getByRole('button', {name: 'Link selected words', exact: true}).click();
  await page.getByRole('button', {name: 'Accept revision', exact: true}).click();
  await expect(page.getByText('Revision accepted.', {exact: true})).toBeVisible();
  await target.press('ControlOrMeta+Alt+Enter');
  await expect(row.locator('.save-status')).toHaveAttribute('data-stage', 'ready');
  const edition = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const accepted = await (await page.request.get(`/api/editions/${edition}/segments/3`)).json();
  expect(accepted.ready).toBe(true);
  await target.press(`${ctrl}+z`);
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  const undone = await (await page.request.get(`/api/editions/${edition}/segments/3`)).json();
  expect(undone.head).toEqual(accepted.head);
  // With word matching off, the unlinked draft is saved as valid, with no links.
  expect(undone.draft.alignment).toEqual([]);
  expect(undone.draft.alignment_valid).toBe(true);
  expect(undone.ready).toBe(false);
  await target.press(`${ctrl}+Shift+z`);
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  const redone = await (await page.request.get(`/api/editions/${edition}/segments/3`)).json();
  expect(redone.draft.alignment).toEqual(accepted.head.alignment);
  expect(redone.ready).toBe(false);
});

test('two browser windows retain both drafts through an explicit rich-text conflict merge', async ({
  page,
  context
}) => {
  await open(page);
  const other = await context.newPage();
  await open(other);
  const local = page.getByRole('textbox', {name: 'Translation passage 4', exact: true}),
    remote = other.getByRole('textbox', {name: 'Translation passage 4', exact: true});
  await expect(remote).toBeVisible();
  let release!: () => void;
  let attempted = false;
  const gate = new Promise<void>(resolve => (release = resolve));
  await page.route('**/segments/4/draft', async route => {
    attempted = true;
    await gate;
    await route.continue();
  });
  try {
    await local.fill('My Tibetan ཆོས་ edit.');
    await local.evaluate(node => {
      const r = document.createRange();
      r.selectNodeContents(node);
      getSelection()!.removeAllRanges();
      getSelection()!.addRange(r);
    });
    await page.getByRole('button', {name: 'Italic', exact: true}).click();
    await expect.poll(() => attempted).toBe(true);
    await remote.fill('Saved in the other window.');
    await expect(other.locator('[data-segment="4"] .save-status')).toHaveAttribute('data-activity', 'saved');
  } finally {
    release();
  }
  await expect(page.locator('[data-segment="4"] .save-status')).toContainText('Changed elsewhere');
  await page
    .locator('[data-segment="4"]')
    .getByRole('button', {name: 'Resolve save conflict', exact: true})
    .click();
  const modal = page.getByRole('dialog');
  await expect(modal).toContainText('Saved in the other window.');
  await expect(modal.getByRole('textbox', {name: 'Text to keep'}).locator('i,em')).toHaveText(
    'My Tibetan ཆོས་ edit.'
  );
  await modal.getByRole('button', {name: 'Keep this text as a new draft', exact: true}).click();
  await expect(modal).toHaveCount(0);
  await expect(local.locator('i,em')).toHaveText('My Tibetan ཆོས་ edit.');
  await page.reload();
  await expect(local.locator('i,em')).toHaveText('My Tibetan ཆོས་ edit.');
  await expect(remote).toHaveText('Saved in the other window.');
  await other.close();
});

test('the first saved edit keeps undo when an idle tokenized passage is recycled', async ({page}) => {
  // A short window, so passage 5 leaves the virtual window whatever the rows' width.
  await page.setViewportSize({width: 1920, height: 600});
  await open(page);
  const first = page.getByRole('textbox', {name: 'Translation passage 5', exact: true});
  await first.fill('First translation.');
  await expect(page.locator('[data-segment="5"] .save-status')).toHaveAttribute('data-activity', 'saved');
  await goToPassage(page, 30);
  await page.getByRole('textbox', {name: 'Translation passage 30', exact: true}).click();
  await expect(first).toHaveCount(0);
  await goToPassage(page, 5);
  await expect(first).toHaveText('First translation.');
  await first.press(`${ctrl}+z`);
  await expect(first).toBeEmpty();
});
