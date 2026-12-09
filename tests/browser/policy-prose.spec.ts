import {glossaryTerms, menuCommand} from './navigation_helpers';
import {chooseProject} from './navigation_helpers';
import {test, expect, type Page, type Locator} from '@playwright/test';
const headers = {'X-Kanava-Client': 'kanava-local-v1'};
const box = (page: Page, name: string) => page.getByRole('textbox', {name, exact: true});
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Guidelines');
  await expect(box(page, 'Style and voice')).toBeVisible();
  return p;
}
async function saved(page: Page) {
  await expect(page.locator('.policy-save-status')).toHaveText(
    'Changes saved · apply them to use them in translation.'
  );
}
async function selectText(node: Locator, start: number, end: number, backwards = false) {
  await node.focus();
  await node.evaluate(
    (root, range) => {
      const point = (offset: number): [Node, number] => {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        let node: Node | null;
        while ((node = walker.nextNode())) {
          const chars = Array.from(node.textContent ?? '');
          if (offset <= chars.length) return [node, chars.slice(0, offset).join('').length];
          offset -= chars.length;
        }
        return [root, root.childNodes.length];
      };
      getSelection()?.setBaseAndExtent(
        ...point(range.backwards ? range.end : range.start),
        ...point(range.backwards ? range.start : range.end)
      );
    },
    {start, end, backwards}
  );
}

test('rich guidelines retain exact Unicode, backwards ranges, reload undo and immutable revision metadata', async ({
  page
}) => {
  await open(page);
  const text = '🪷 Tibetan e\u0301\r\nSecond line\n\n';
  const style = box(page, 'Style and voice');
  await style.fill(text);
  await saved(page);
  await selectText(style, 2, 9, true);
  await style.press('ControlOrMeta+b');
  await saved(page);
  expect(await style.evaluate(node => node.textContent)).toBe(text);
  await expect(style.locator('strong')).toHaveText('Tibetan');
  expect(await page.evaluate(() => getSelection()?.toString())).toBe('Tibetan');
  await page.reload();
  await menuCommand(page, 'Guidelines');
  await expect(style.locator('strong')).toHaveText('Tibetan');
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await saved(page);
  await expect(style.locator('strong')).toHaveCount(0);
  expect(await style.evaluate(node => node.textContent)).toBe(text);
  await page.getByRole('button', {name: 'Redo change', exact: true}).click();
  await saved(page);
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  const id = await page.getByLabel('Collection', {exact: true}).inputValue();
  const policy = (await (await page.request.get(`/api/policies/${id}/revisions/1`)).json()).policy;
  expect(policy.guidelines.style).toBe(text);
  expect(policy.guidelines.prose_marks.style).toEqual([{start: 2, end: 9, kind: 'bold', href: null}]);
});

test('glossary definitions and reference passages preserve links and emphasis through term undo', async ({
  page
}) => {
  // The Glossary edits a collection once it exists: Guidelines creates it, empty.
  await open(page);
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 1');
  await menuCommand(page, 'Glossary');
  await glossaryTerms(page);
  await page.getByRole('button', {name: '+ Add term', exact: true}).click();
  await box(page, 'Tibetan term').fill('བོད་');
  await box(page, 'Preferred translation').fill('Tibetan');
  await box(page, 'Definition').fill('A retained source');
  await selectText(box(page, 'Definition'), 2, 10);
  await page.getByRole('button', {name: 'Link Definition', exact: true}).click();
  await box(page, 'Link URL Definition').fill('https://example.org/reference');
  await page.getByRole('button', {name: 'Apply link Definition', exact: true}).click();
  await expect(box(page, 'Definition').locator('a')).toHaveText('retained');
  await page.getByRole('button', {name: 'Add reference', exact: true}).click();
  await box(page, 'Referenced passage').fill('བོད་ 🪷 exact');
  await selectText(box(page, 'Referenced passage'), 0, 4);
  await page.getByRole('button', {name: 'Italic Referenced passage', exact: true}).click();
  await saved(page);
  await page.getByRole('button', {name: 'Remove reference', exact: true}).click();
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await saved(page);
  await expect(box(page, 'Referenced passage').locator('em')).toHaveText('བོད་');
  await page.getByRole('button', {name: 'Apply changes', exact: true}).click();
  await expect(page.locator('.policy-save-status')).toHaveText('Saved revision 2');
  const id = await page.getByLabel('Glossary collection', {exact: true}).inputValue();
  const entry = (await (await page.request.get(`/api/policies/${id}/revisions/2`)).json()).policy.entries[0];
  expect(entry.prose_marks.definition).toEqual([
    {start: 2, end: 10, kind: 'link', href: 'https://example.org/reference'}
  ]);
  expect(entry.references[0].passage_marks).toEqual([{start: 0, end: 4, kind: 'italic', href: null}]);
});

test('rich guideline presets support local undo and apply as one undoable policy change', async ({page}) => {
  await open(page);
  const style = box(page, 'Style and voice');
  await style.fill('Preset source');
  await selectText(style, 0, 13);
  await style.press('ControlOrMeta+b');
  await saved(page);
  await page.getByRole('button', {name: 'Guideline presets', exact: true}).click();
  await page.getByRole('button', {name: 'Create preset from current draft', exact: true}).click();
  const form = page.getByRole('dialog', {name: 'Create guideline preset', exact: true});
  await form
    .getByRole('textbox', {name: 'Preset name', exact: true})
    .fill('Rich preset ' + crypto.randomUUID());
  const prose = form.getByRole('textbox', {name: 'Target-language style', exact: true});
  await expect(prose.locator('strong')).toHaveText('Preset source');
  await selectText(prose, 0, 6);
  await prose.press('ControlOrMeta+i');
  await expect(prose.locator('em')).toHaveText('Preset');
  await form.getByRole('button', {name: 'Undo preset prose', exact: true}).click();
  await expect(prose.locator('em')).toHaveCount(0);
  await form.getByRole('button', {name: 'Redo preset prose', exact: true}).click();
  await expect(prose.locator('em')).toHaveText('Preset');
  await form.getByRole('button', {name: 'Create guideline preset', exact: true}).click();
  await expect(form).toHaveCount(0);
  const presets = page.getByRole('dialog', {name: 'Guideline presets', exact: true});
  const card = presets.locator('.completion-card').filter({hasText: 'Rich preset'});
  await card.getByRole('button', {name: 'Compare and apply preset', exact: true}).click();
  await page.getByRole('button', {name: 'Apply preset to draft', exact: true}).click();
  await expect(presets).toHaveCount(0);
  await saved(page);
  await expect(style.locator('em')).toHaveText('Preset');
  await page.getByRole('button', {name: 'Undo change', exact: true}).click();
  await saved(page);
  await expect(style.locator('em')).toHaveCount(0);
  await expect(style.locator('strong')).toHaveText('Preset source');
});
