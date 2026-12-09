import {chooseProject, goToPassage} from './navigation_helpers';
import {selectView} from './view_helpers';
import {test, expect, type Page} from '@playwright/test';

// Stage 2 of the interface roadmap (#6): the text is the only thing on the page. The rhythm
// fixture has a title, a four-line stanza (2–5), a paragraph (6), a list of twelve one-line
// items (7–18), two paragraphs (19–20), a colophon (21) and an untranslated line (22).
const headers = {'X-Kanava-Client': 'quiet-rows-fixture'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.setViewportSize({width: 1440, height: 900});
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await selectView(page, 'editor');
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await rest(page);
  return p;
}
const row = (page: Page, id: number) => page.locator(`.pair-row[data-segment="${id}"]`);
const settle = (page: Page) =>
  page.evaluate(async () => {
    await Promise.all(document.getAnimations().map(a => a.finished.catch(() => {})));
  });
// Park the pointer on the chrome, away from every passage.
const rest = async (page: Page) => {
  await page.mouse.move(700, 20);
  await page.waitForTimeout(250);
};
async function jump(page: Page, id: number) {
  await goToPassage(page, id);
  await expect(row(page, id)).toBeVisible();
  await rest(page);
}
const opacity = (page: Page, id: number) =>
  row(page, id)
    .locator('.row-actions')
    .evaluate(node => Number(getComputedStyle(node).opacity));

test('rows carry no tool line; tools float for the hovered, focused or active passage without moving the text', async ({
  page
}) => {
  // ⌘P makes the passage it goes to active, so its tools float; the rest stay quiet.
  await open(page);
  await jump(page, 7);
  await expect.poll(() => opacity(page, 7)).toBe(1);
  for (const id of [8, 12, 18]) expect(await opacity(page, id)).toBe(0);
  // One-line list items and verse lines stay within 76 px at the default appearance (108 px before).
  for (const id of [8, 9, 10, 11, 12])
    expect((await row(page, id).boundingBox())!.height).toBeLessThanOrEqual(76);
  const before = await row(page, 9).boundingBox(),
    text = await row(page, 9).locator('.target-text').boundingBox();
  await row(page, 9).hover();
  await expect.poll(() => opacity(page, 9)).toBe(1);
  expect(await opacity(page, 8)).toBe(0);
  expect(await row(page, 9).boundingBox()).toEqual(before);
  expect(await row(page, 9).locator('.target-text').boundingBox()).toEqual(text);
  // The cluster ends on the text measure and sits above the first line, not on a line of its own.
  const cluster = (await row(page, 9).locator('.row-actions').boundingBox())!,
    first = await row(page, 9)
      .locator('.target-text')
      .evaluate(node => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return range.getClientRects()[0].toJSON();
      });
  const measure = await row(page, 9)
    .locator('.target-wrap')
    .evaluate(
      node =>
        node.getBoundingClientRect().left +
        Math.min(node.clientWidth, parseFloat(getComputedStyle(node).getPropertyValue('--target-width')))
    );
  expect(Math.abs(cluster.x + cluster.width - measure)).toBeLessThanOrEqual(1);
  expect(cluster.y + cluster.height).toBeLessThanOrEqual(first.top + first.height / 2);
  await rest(page);
  await expect.poll(() => opacity(page, 9)).toBe(0);
  await row(page, 11).locator('.target-text').click();
  await expect(row(page, 11)).toHaveClass(/active/);
  await rest(page);
  await expect.poll(() => opacity(page, 11)).toBe(1);
  expect((await row(page, 11).boundingBox())!.height).toBeLessThanOrEqual(76);
});

test('a list or stanza shows at least ten passages at 1440 × 900', async ({page}) => {
  await open(page);
  await jump(page, 7);
  const inView = await page.evaluate(() => {
    const box = document.querySelector('.text-scroll')!.getBoundingClientRect();
    return [...document.querySelectorAll<HTMLElement>('.pair-row')]
      .filter(node => {
        const r = node.getBoundingClientRect();
        return r.top >= box.top && r.bottom <= box.bottom;
      })
      .map(node => Number(node.dataset.segment));
  });
  expect(inView.filter(id => id >= 7 && id <= 18).length).toBeGreaterThanOrEqual(10);
});

test('each passage is one tab stop, and the toolbar is reached with Ctrl/⌘ + Alt + P', async ({page}) => {
  await open(page);
  const stops = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('.pair-row')].map(
      node =>
        [
          ...node.querySelectorAll<HTMLElement>(
            'a[href], button, input, select, textarea, [tabindex], [contenteditable="true"]'
          )
        ].filter(
          e =>
            (e.tabIndex >= 0 || (e.isContentEditable && !e.hasAttribute('tabindex'))) &&
            !e.closest('[hidden], [inert]')
        ).length
    )
  );
  expect(new Set(stops)).toEqual(new Set([1]));
  const text = (id: number) => page.getByRole('textbox', {name: `Translation passage ${id}`, exact: true});
  await text(3).click();
  await page.keyboard.press('Tab');
  await expect(text(4)).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(text(3)).toBeFocused();
  await page.keyboard.press('ControlOrMeta+Alt+p');
  const tools = row(page, 3).getByRole('toolbar', {name: 'Passage 3 tools'});
  await expect(tools.getByRole('button', {name: 'Word boundaries', exact: true})).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(tools.getByRole('button', {name: 'Alignment', exact: true})).toBeFocused();
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  await expect(tools.getByRole('button', {name: 'Passage style', exact: true})).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(text(3)).toBeFocused();
});

test('the gutter shows state by shape: findings are marked, and each stage has its own glyph', async ({
  page
}) => {
  await open(page);
  const finding = row(page, 9).getByRole('button', {name: '1 finding to review', exact: true});
  await expect(finding).toHaveAttribute('data-mark', 'finding');
  await expect(finding).toContainText('1');
  await expect(page.locator('.pair-row [data-mark=finding]')).toHaveCount(1);
  await expect(row(page, 2).getByRole('img', {name: 'Translated', exact: true})).toHaveAttribute(
    'data-shape',
    'translated'
  );
  // The glyph names itself on hover, like the icon tools.
  await row(page, 2).locator('.passage-state').hover();
  await expect(page.getByRole('tooltip')).toHaveText('Translated', {timeout: 3000});
  await rest(page);
  await jump(page, 22);
  await expect(row(page, 22).getByRole('img', {name: 'Awaiting translation', exact: true})).toHaveAttribute(
    'data-shape',
    'untranslated'
  );
  await row(page, 20).locator('.target-text').click();
  await page.keyboard.press('End');
  await page.keyboard.type(' Again.');
  const status = row(page, 20).locator('.save-status');
  await expect(status).toHaveAttribute('data-activity', 'saved');
  await expect(status).toHaveText('Draft · alignment needs review');
  await expect(row(page, 20).locator('.passage-state')).toHaveAttribute('data-shape', 'alignment');
  await row(page, 19).locator('.target-text').click();
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await expect(row(page, 19).locator('.passage-state')).toHaveAttribute('data-shape', 'ready');
  await expect(row(page, 19).locator('.save-status')).toHaveText('');
  // Shapes, not hues: every state draws different geometry.
  const shapes = await page.evaluate(() =>
    Object.fromEntries(
      [...document.querySelectorAll<HTMLElement>('.pair-row .passage-state')].map(node => [
        node.dataset.shape,
        node.querySelector('svg')!.innerHTML
      ])
    )
  );
  expect(Object.keys(shapes).sort()).toEqual(['alignment', 'ready', 'translated', 'untranslated']);
  expect(new Set(Object.values(shapes)).size).toBe(4);
});

test('only a style other than Paragraph is tagged, and styles change from the tool cluster', async ({
  page
}) => {
  await open(page);
  await expect(row(page, 1).locator('.style-tag')).toHaveText('H1');
  await expect(row(page, 1).locator('.style-tag')).toBeVisible();
  for (const id of [2, 6, 7]) await expect(row(page, id).locator('.style-tag')).toBeHidden();
  await row(page, 2).locator('.target-text').click();
  await row(page, 2).getByRole('button', {name: 'Passage style', exact: true}).click();
  const menu = page.getByRole('menu', {name: 'Passage style', exact: true});
  await expect(menu.getByRole('menuitemradio', {name: 'Paragraph', exact: true})).toHaveAttribute(
    'aria-checked',
    'true'
  );
  await menu.getByRole('menuitemradio', {name: 'Citation', exact: true}).click();
  await expect(row(page, 2)).toHaveAttribute('data-format', 'citation');
  await expect(row(page, 2).locator('.style-tag')).toHaveText('Cit');
  await jump(page, 21);
  await expect(row(page, 21).locator('.style-tag')).toHaveText('Col');
});

test('lines of a stanza or list sit close and follow Verse rhythm; breaks open around them, on the 4 px grid', async ({
  page
}) => {
  await open(page);
  await jump(page, 7);
  const joins = await page.evaluate(() =>
    Object.fromEntries(
      [...document.querySelectorAll<HTMLElement>('.pair-row')].map(node => [
        node.dataset.segment,
        node.dataset.join
      ])
    )
  );
  expect([joins[6], joins[7], joins[8], joins[18], joins[19], joins[20]]).toEqual([
    'break',
    'break',
    'line',
    'line',
    'break',
    'paragraph'
  ]);
  const gap = (id: number) => row(page, id).evaluate(node => parseFloat(getComputedStyle(node).paddingTop));
  expect([await gap(8), await gap(7), await gap(20)]).toEqual([8, 32, 16]);
  await page.evaluate(() => document.documentElement.style.setProperty('--verse-rhythm', '1.5'));
  await expect.poll(() => gap(8)).toBe(12);
  await page.evaluate(() => document.documentElement.style.removeProperty('--verse-rhythm'));
  const paddings = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('.pair-row')].flatMap(node => {
      const style = getComputedStyle(node);
      return [style.paddingTop, style.paddingBottom, style.paddingLeft, style.paddingRight].map(parseFloat);
    })
  );
  expect(paddings.filter(value => value % 4)).toEqual([]);
  // The gutter's number starts level with the top of the first Tibetan line's letters (their headline; vowels rise above it).
  // Noto Serif Tibetan's content area is 1.466 em above the baseline and 1.349 em below it, and its letters' tops are 0.678 em up.
  for (const id of [7, 8, 9]) {
    const [number, head] = await row(page, id).evaluate(node => {
      const n = node.querySelector('.segment-number')!.getBoundingClientRect(),
        s = node.querySelector('.source-text')!,
        style = getComputedStyle(s),
        size = parseFloat(style.fontSize),
        line = parseFloat(style.lineHeight);
      return [n.top, s.getBoundingClientRect().top + (line - 2.815 * size) / 2 + (1.466 - 0.678) * size];
    });
    expect(Math.abs(number - head)).toBeLessThanOrEqual(1);
  }
});

for (const format of ['body', 'h4'] as const) {
  const passages = format === 'h4' ? 'headings' : 'body passages';
  test(`side-by-side ${passages} keep the same gap after one or two lines in either column`, async ({
    page
  }) => {
    await open(page);
    await jump(page, 8);
    await expect(row(page, 8)).toHaveCSS('display', 'grid');
    if (format === 'h4') {
      for (const id of [8, 9, 10]) {
        const pair = row(page, id);
        await pair.locator('.target-text').click();
        await pair.getByRole('button', {name: 'Passage style', exact: true}).click();
        await page.getByRole('menuitemradio', {name: 'Heading 4', exact: true}).click();
        await expect(pair).toHaveAttribute('data-format', 'h4');
      }
    }

    const spacing = (side: 'source' | 'target') =>
      page.evaluate(side => {
        const texts = [8, 9, 10].map(
          id => document.querySelector(`.pair-row[data-segment="${id}"] .${side}-text`)!
        );
        const [first, wrapped, next] = texts.map(text => text.getBoundingClientRect());
        return {
          lines: [first, wrapped].map((box, i) =>
            Math.round(box.height / parseFloat(getComputedStyle(texts[i]).lineHeight))
          ),
          gapDifference: Math.abs(wrapped.top - first.bottom - (next.top - wrapped.bottom))
        };
      }, side);
    const checkSpacing = async (side: 'source' | 'target') => {
      expect((await spacing(side)).lines).toEqual([1, 2]);
      expect((await spacing(side === 'source' ? 'target' : 'source')).lines).toEqual([1, 1]);
      // The viewport rounds measured passage heights to whole pixels.
      await expect.poll(async () => (await spacing(side)).gapDifference).toBeLessThan(1.5);
    };

    const target = row(page, 9).locator('.target-text');
    await target.evaluate(
      (node, width) => {
        node.style.maxWidth = width;
      },
      format === 'h4' ? '190px' : '170px'
    );
    await checkSpacing('target');

    await target.evaluate(node => {
      node.style.removeProperty('max-width');
    });
    await page.evaluate(
      size => document.documentElement.style.setProperty('--target-size', size),
      format === 'h4' ? '26px' : '30px'
    );
    await row(page, 9)
      .locator('.source-text')
      .evaluate(
        (node, width) => {
          node.style.maxWidth = width;
        },
        format === 'h4' ? '100px' : '90px'
      );
    await checkSpacing('source');
  });
}

test('the counterpart of a selection is underlined, not filled, so the two never look alike', async ({
  page
}) => {
  await open(page);
  const rules = await page.evaluate(() => {
    const found: Record<string, {background: string; decoration: string}> = {};
    const walk = (list: CSSRuleList) => {
      for (const rule of [...list]) {
        if ('cssRules' in rule) walk((rule as CSSGroupingRule).cssRules);
        if (
          rule instanceof CSSStyleRule &&
          /^::(selection|highlight\(kanava-aligned\))$/.test(rule.selectorText)
        )
          found[rule.selectorText] = {
            background: rule.style.backgroundColor,
            decoration: rule.style.textDecorationLine || rule.style.textDecoration
          };
      }
    };
    for (const sheet of [...document.styleSheets]) walk(sheet.cssRules);
    return found;
  });
  expect(rules['::highlight(kanava-aligned)'].background).toBe('transparent');
  expect(rules['::highlight(kanava-aligned)'].decoration).toContain('underline');
  expect(rules['::selection'].background).not.toBe('transparent');
  const target = row(page, 7).locator('.target-text');
  await target.click();
  await target.evaluate(node => {
    const text = node.firstChild!,
      range = document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, 7);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await expect
    .poll(() =>
      page.evaluate(() => {
        const ranges = [...(CSS.highlights.get('kanava-aligned') ?? [])] as Range[];
        return (
          ranges.length > 0 &&
          ranges.every(r => r.startContainer.parentElement?.closest('[data-side="source"]') !== null)
        );
      })
    )
    .toBe(true);
});

test('word boundaries are edited on the Tibetan line itself, and saved when you finish', async ({page}) => {
  await open(page);
  const pair = row(page, 9),
    source = pair.locator('[data-side="source"]'),
    original = await source.textContent();
  await pair.locator('.target-text').click();
  await pair.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  const editor = pair.locator('.word-boundary-editor');
  await expect(editor).toBeVisible();
  await expect(source).toHaveAttribute('contenteditable', 'true');
  await expect(source).toBeFocused();
  expect(await editor.textContent()).not.toContain(original!.slice(0, 3));
  await expect(editor.locator('[lang=bo], .tibetan')).toHaveCount(0);
  // No Save button: finishing saves, and Discard changes is the way out without saving (H2).
  await expect(editor.getByRole('button')).toHaveText(['?', 'Discard changes', 'Done']);
  const words = () => source.locator('.source-word').count(),
    count = await words();
  await source.evaluate(node => {
    const text = node.querySelector('.source-word')!.firstChild!,
      range = document.createRange();
    range.setStart(text, 1);
    range.collapse(true);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(range);
  });
  await page.keyboard.press('Space');
  await expect.poll(words).toBe(count + 1);
  await expect(source).toHaveText(original!);
  await page.keyboard.type('x');
  await expect(source).toHaveText(original!);
  await page.keyboard.press('Backspace');
  await expect.poll(words).toBe(count);
  await page.keyboard.press('Space');
  await expect.poll(words).toBe(count + 1);
  // Esc finishes: the new grouping is saved once, and the translation's word links then need a look.
  const saved = page.waitForResponse(
    response => response.url().endsWith('/segments/9/source-tokens') && response.request().method() === 'POST'
  );
  await page.keyboard.press('Escape');
  expect((await saved).ok()).toBeTruthy();
  await expect(editor).toHaveCount(0);
  await expect(source).not.toHaveAttribute('contenteditable', 'true');
  await expect(source.locator('.source-word')).toHaveCount(0);
  await expect(source).toHaveText(original!);
  await expect(pair.locator('.passage-state')).toHaveAttribute('data-shape', 'alignment');
  // Saving opens the word links to look at; close them to reach the row again.
  const inspector = page.locator('#passage-inspector');
  await expect(inspector).toBeVisible();
  await inspector.getByRole('button', {name: 'Close inspector', exact: true}).click();
  await expect(inspector).toBeHidden();
  // Reopened, it starts from the saved grouping with nothing to recover, and Done without a change just closes.
  await pair.locator('.target-text').click();
  await pair.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(pair.locator('.boundary-status')).toHaveText('');
  await expect.poll(words).toBe(count + 1);
  await pair.getByRole('button', {name: 'Done with word boundaries', exact: true}).click();
  await expect(pair.locator('.word-boundary-editor')).toHaveCount(0);
  await expect(source).toHaveText(original!);
});

test('the Reader names passage states as the editor does', async ({page}) => {
  await open(page);
  await expect(row(page, 2).locator('.passage-state')).toHaveAttribute('aria-label', 'Translated');
  await selectView(page, 'reader');
  await expect(page.locator('.reading-unit[data-segment="2"] .reading-review')).toHaveText('2 · Translated');
  await goToPassage(page, 22);
  await expect(page.locator('.reading-unit[data-segment="22"] .reading-review')).toHaveText(
    '22 · Awaiting translation'
  );
});

test('stacked pairs stand further from their neighbours than their two halves stand apart', async ({
  page
}) => {
  await open(page);
  await page.setViewportSize({width: 740, height: 900});
  await jump(page, 8);
  await expect(row(page, 8)).toHaveCSS('flex-direction', 'column');
  const [within, between] = await page.evaluate(() => {
    const a = document.querySelector('.pair-row[data-segment="8"]')!,
      b = document.querySelector('.pair-row[data-segment="9"]')!;
    return [
      a.querySelector('.target-wrap')!.getBoundingClientRect().top -
        a.querySelector('.source-text')!.getBoundingClientRect().bottom,
      b.querySelector('.source-text')!.getBoundingClientRect().top -
        a.querySelector('.target-wrap')!.getBoundingClientRect().bottom
    ];
  });
  expect(between).toBeGreaterThanOrEqual(2 * within);
  // The number and its glyph stay clear of the active passage's accent rule.
  await row(page, 18).locator('.target-text').click();
  const [rule, number] = await row(page, 18).evaluate(node => [
    node.getBoundingClientRect().left + 2,
    node.querySelector('.segment-number')!.getBoundingClientRect().left
  ]);
  expect(number).toBeGreaterThan(rule);
});
