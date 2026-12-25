import {test, expect, type Page} from '@playwright/test';
import {chooseProject, menuCommand, goToPassage, showRail, readingCommand} from './navigation_helpers';
import {selectView} from './view_helpers';
const headers = {'X-Kanava-Client': 'navigation-tests'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}

test('one bar replaces the two: identity, edition and progress, the modes, then status, the palette and the menu', async ({
  page
}) => {
  await open(page);
  await expect(page.locator('.library,.masthead,.project-heading,.wordmark')).toHaveCount(0);
  await expect(page.locator('.app-bar')).toHaveCount(1);
  await expect(page.locator('.editor-toolbar')).toHaveCount(0);
  await expect(page.locator('.text-scroll>.reading-toolbar')).toHaveCount(0);
  const bar = page.locator('.app-bar');
  expect((await bar.boundingBox())!.height).toBe(52);
  await expect(bar.locator('.bar-title')).toBeVisible();
  await expect(bar.getByRole('combobox', {name: 'Translation edition', exact: true})).toBeVisible();
  await expect(bar.locator('.bar-progress-text')).toHaveText(/^\d+ \/ \d+ Ready$/);
  const modes = bar.getByRole('navigation', {name: 'Mode', exact: true});
  await expect(modes.getByRole('button')).toHaveText(['Translate', 'Read', 'Publish']);
  await expect(modes.getByRole('button', {name: 'Translate', exact: true})).toHaveAttribute(
    'aria-current',
    'page'
  );
  await expect(bar.getByRole('button', {name: /^Processing/})).toBeVisible();
  await expect(bar.locator('.bar-save')).toHaveText('Saved');
  await expect(bar.getByRole('button', {name: 'Search', exact: true})).toBeVisible();
  await expect(bar.getByRole('button', {name: 'Application menu', exact: true})).toBeVisible();
  // The modes sit in the middle of the bar, and every control shares one line.
  const layout = await bar.evaluate(node => {
    const box = node.getBoundingClientRect(),
      modes = node.querySelector('.bar-modes')!.getBoundingClientRect();
    const centers = [...node.querySelectorAll('button,select')]
      .filter(n => (n as HTMLElement).offsetParent)
      .map(n => {
        const r = n.getBoundingClientRect();
        return r.top + r.height / 2;
      });
    return {
      offset: Math.abs(modes.left + modes.width / 2 - (box.left + box.width / 2)),
      spread: Math.max(...centers) - Math.min(...centers)
    };
  });
  expect(layout.offset).toBeLessThan(2);
  expect(layout.spread).toBeLessThan(1);
  const pair = page.locator('.pair-row[data-segment="2"]');
  await pair.hover();
  await expect(pair.getByRole('button', {name: 'Passage style', exact: true})).toBeVisible();
  expect(
    await pair.locator('.pair-tools').evaluate(node => node.lastElementChild?.getAttribute('aria-haspopup'))
  ).toBe('menu');
  await page.screenshot({path: 'test-results/navigation-one-bar.png'});
});

test('a style choice on an inactive pair never styles the active pair instead', async ({page}) => {
  await open(page);
  const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await first.fill('A retained draft on the first pair.');
  const third = page.locator('.pair-row[data-segment="3"]');
  await third.hover();
  await third.hover();
  await third.getByRole('button', {name: 'Passage style', exact: true}).click();
  await page
    .getByRole('menu', {name: 'Passage style', exact: true})
    .getByRole('menuitemradio', {name: 'Heading 2', exact: true})
    .click();
  await expect(page.locator('.pair-row[data-segment="3"]')).toHaveAttribute('data-format', 'h2');
  await expect(page.locator('.pair-row[data-segment="1"]')).toHaveAttribute('data-format', 'body');
  await expect(first).toHaveText('A retained draft on the first pair.');
  await page.reload();
  await expect(page.locator('.pair-row[data-segment="3"]')).toHaveAttribute('data-format', 'h2');
  await expect(page.locator('.pair-row[data-segment="3"] .style-tag')).toHaveText('H2');
});

test('the menu holds each thing once, in sections, with keyboard navigation and reversible motion', async ({
  page
}) => {
  await open(page);
  await page.locator('.pair-row[data-segment="1"] .target-text').click();
  const trigger = page.getByRole('button', {name: 'Application menu', exact: true});
  await trigger.focus();
  await trigger.press('Enter');
  const menu = page.getByRole('menu', {name: 'Application menu', exact: true});
  await expect(menu).toBeVisible();
  // One index of everything: the Library and new projects, the project's places and settings, every setting, then the view.
  await expect(menu.getByRole('menuitem')).toHaveText(
    [
      'Library',
      'New project…',
      'Glossary',
      'Guidelines',
      'References',
      'Notes',
      'Processing',
      'Project search',
      'Split passage…',
      'Merge with next passage',
      'Edit source',
      'Project settings',
      'Settings',
      'Keyboard shortcuts'
    ].map(name => new RegExp('^' + name))
  );
  await expect(menu.getByRole('group', {name: 'Project', exact: true}).getByRole('menuitem')).toHaveCount(10);
  await expect(menu.getByRole('menuitem', {name: 'Merge with next passage', exact: true})).toBeEnabled();
  await expect(menu.getByRole('group', {name: 'Theme', exact: true}).getByRole('menuitemradio')).toHaveText([
    'Dark',
    'Daylight',
    'Match the system'
  ]);
  await expect(menu.getByRole('separator')).toHaveCount(4);
  await expect(menu.getByRole('menuitem', {name: 'Library', exact: true})).toBeFocused();
  await page.keyboard.press('End');
  await expect(menu.getByRole('menuitemradio', {name: 'Match the system', exact: true})).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  await expect(trigger).toBeFocused();
  await expect(trigger).toHaveAttribute('aria-expanded', 'false');
  await menuCommand(page, 'Keyboard shortcuts');
  await expect(
    page
      .getByRole('region', {name: 'Settings', exact: true})
      .getByRole('region', {name: 'Keyboard shortcuts', exact: true})
  ).toBeVisible();
});

test('Library finds text inside a working translation and reopens it without losing the current draft', async ({
  page
}) => {
  const p = await open(page);
  const keyword = 'marmalade ' + p.project.project_id,
    content = 'Unique library keyword ' + keyword + '.';
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill(content);
  await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toHaveAttribute(
    'data-activity',
    'saved'
  );
  await page.locator('.bar-title').click();
  const modal = page.getByRole('region', {name: 'Library', exact: true});
  const search = modal.getByRole('searchbox', {name: 'Search projects', exact: true});
  await expect(search).toBeFocused();
  await search.fill(keyword.toUpperCase());
  await expect(modal.locator('.library-text')).toHaveCount(1);
  await expect(modal.locator('.library-text')).toContainText(p.project.title);
  await modal.locator('.library-text').click();
  await expect(modal).toHaveCount(0);
  await expect(target).toHaveText(content);
  await page.locator('.bar-title').click();
  await search.fill('[definitely absent].*');
  await expect(modal.locator('.library-text')).toHaveCount(0);
  await expect(modal.locator('.library-empty')).toContainText('No projects match');
  await page.keyboard.press('Escape');
  await expect(target).toHaveText(content);
});

test('passage jumps live in ⌘P and reading layouts in the menu, without a toolbar row', async ({page}) => {
  await open(page);
  await goToPassage(page, 3);
  await expect(page.locator('.pair-row[data-segment="3"]')).toBeVisible();
  await selectView(page, 'reader');
  await page.getByRole('button', {name: 'Application menu', exact: true}).click();
  await expect(page.getByRole('menuitem', {name: 'Merge with next passage', exact: true})).toBeDisabled();
  await page.keyboard.press('Escape');
  // Read's options are in the bar's Reading control; the rail is the same in every mode.
  await readingCommand(page, 'Translation + phonetics + Tibetan');
  await expect(page.locator('.reading-unit[data-segment="3"] [data-reader-part]')).toHaveCount(3);
  const rail = await showRail(page);
  await expect(rail.getByLabel('Reading layout', {exact: true})).toHaveCount(0);
  await selectView(page, 'editor');
  await expect(page.locator('.pair-row .phonetics')).toHaveCount(0);
});

test('formatting icons preserve the exact target selection and never style Tibetan instead', async ({
  page
}) => {
  await open(page);
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.focus();
  await target.evaluate(node => {
    getSelection()!.setBaseAndExtent(node.firstChild!, 0, node.firstChild!, 7);
    document.dispatchEvent(new Event('selectionchange'));
  });
  const bold = page.getByRole('button', {name: 'Bold', exact: true});
  await expect(bold).toBeEnabled();
  await bold.click();
  await expect(target.locator('b,strong')).toHaveText('Tibetan');
  await expect(bold).toHaveAttribute('aria-pressed', 'true');
  await target.press('ControlOrMeta+z');
  await expect(target.locator('b,strong')).toHaveCount(0);
  await target.press('ControlOrMeta+Shift+z');
  await expect(target.locator('b,strong')).toHaveText('Tibetan');
  await page.locator('.pair-row[data-segment="1"] .source-text').evaluate(node => {
    getSelection()!.selectAllChildren(node);
    document.dispatchEvent(new Event('selectionchange'));
  });
  // The Tibetan is never formatted: the bubble goes away.
  await expect(bold).toBeHidden();
});

test('the mode buttons keep keyboard focus, and narrow chrome wraps the modes onto a second row', async ({
  page
}) => {
  await open(page);
  const read = page.getByRole('button', {name: 'Read', exact: true});
  await read.focus();
  await read.press('Space');
  await expect(read).toHaveAttribute('aria-current', 'page');
  await expect(read).toBeFocused();
  const translate = page.getByRole('button', {name: 'Translate', exact: true});
  await translate.press('Space');
  await expect(translate).toHaveAttribute('aria-current', 'page');
  await expect(translate).toBeFocused();
  await page.setViewportSize({width: 740, height: 1000});
  await expect(page.getByRole('complementary', {name: 'Contents', exact: true})).toBeHidden();
  await goToPassage(page, 3);
  const dimensions = await page.evaluate(() => ({
    page: document.documentElement.scrollWidth,
    viewport: innerWidth,
    bar: document.querySelector('.app-bar')!.getBoundingClientRect().height
  }));
  expect(dimensions.page).toBeLessThanOrEqual(dimensions.viewport);
  expect(dimensions.bar).toBeLessThan(100);
  await page.screenshot({path: 'test-results/navigation-narrow.png'});
});
