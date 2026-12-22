import {chooseProject} from './navigation_helpers';
import {test, expect, type Page, type Locator} from '@playwright/test';
async function open(page: Page) {
  const response = await page.request.post('/__test/pairs/project', {
    headers: {'X-Kanava-Client': 'word-boundary-tests'}
  });
  expect(response.ok()).toBeTruthy();
  const p = await response.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}
async function caret(node: Locator, offset: number) {
  await node.evaluate((node, offset) => {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    let left = offset,
      text: Node | null;
    while ((text = walker.nextNode())) {
      const length = text.textContent!.length;
      if (left <= length) {
        const r = document.createRange();
        r.setStart(text, left);
        r.collapse(true);
        getSelection()!.removeAllRanges();
        getSelection()!.addRange(r);
        return;
      }
      left -= length;
    }
  }, offset);
}
test('inline word boundaries append a snapshot and leave the wording a draft to accept', async ({page}) => {
  await open(page);
  const row = page.locator('[data-segment="1"]'),
    source = row.locator('[data-side="source"]');
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const before = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  await row.hover();
  await row.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(source).toBeFocused();
  await caret(source, 2);
  await page.keyboard.press('Space');
  await expect(row.locator('.source-word')).toHaveCount(5);
  await page.getByLabel('Word grouping reason', {exact: true}).fill('Correct this word boundary');
  await page.screenshot({path: 'test-results/word-boundaries.png'});
  await page.getByRole('button', {name: 'Done with word boundaries', exact: true}).click();
  await expect(
    page.getByText('Word grouping saved. The passage is a draft again.', {exact: true})
  ).toBeVisible();
  let state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.source_tokens.provider).toBe('human');
  expect(state.head).toEqual(before.head);
  // The wording and its marks are as they were, on the new grouping, waiting to be accepted.
  expect(state.draft.text).toBe(before.head.target_text);
  expect(state.draft.source_token_snapshot_id).toBe(state.source_tokens.token_snapshot_id);
  expect(state.accept_on_ready).toBe(true);
  expect(state.segment.source_text).toBe(before.segment.source_text);
  await expect(row.locator('.passage-state')).toHaveAttribute('aria-label', 'Draft');
  // Accept draft accepts it as it stands and leaves Ready alone.
  await row.hover();
  await row.getByRole('button', {name: 'Words', exact: true}).click();
  await page.locator('#passage-inspector').getByRole('button', {name: 'Accept draft', exact: true}).click();
  await expect(page.getByText('Draft accepted.', {exact: true})).toBeVisible();
  state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.head.target_text).toBe(before.head.target_text);
  expect(state.head.source_token_snapshot_id).not.toBe(before.head.source_token_snapshot_id);
  expect(state.accept_on_ready).toBe(false);
  expect(state.ready).toBe(false);
  await expect(row.locator('.passage-state')).toHaveAttribute('aria-label', 'Translated');
});

test('unsaved word boundaries recover after reload without changing the Tibetan text', async ({page}) => {
  await open(page);
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(row.locator('[data-side="source"]')).toBeFocused();
  await caret(row.locator('[data-side="source"]'), 2);
  await page.keyboard.press('Space');
  await page.getByLabel('Word grouping reason', {exact: true}).fill('Pending word edit');
  await page.reload();
  await row.hover();
  await row.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(row.locator('.source-word')).toHaveCount(5);
  await expect(page.getByLabel('Word grouping reason', {exact: true})).toHaveValue('Pending word edit');
  await expect(row.locator('[data-side="source"]')).toHaveText('བོད་ ཡིག།');
});

test('a stale word correction retains its local boundaries for explicit review against the new snapshot', async ({
  page
}) => {
  await open(page);
  const row = page.locator('[data-segment="1"]'),
    eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  await row.hover();
  await row.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await expect(row.locator('[data-side="source"]')).toBeFocused();
  await caret(row.locator('[data-side="source"]'), 2);
  await page.keyboard.press('Space');
  await page.getByLabel('Word grouping reason', {exact: true}).fill('My retained correction');
  expect(
    (
      await page.request.post(`/api/editions/${eid}/segments/1/source-tokens`, {
        headers: {'X-Kanava-Client': 'other-window'},
        data: {
          operation_id: 'concurrent-' + eid,
          client_id: 'other',
          expected_sequence: 0,
          expected_parent_revision: 1,
          expected_source_snapshot_id: state.source_tokens.token_snapshot_id,
          expected_preference_version: state.source_token_preference_version,
          boundaries: [1, 4, 5, 8],
          reason: 'Concurrent correction fixture'
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.getByRole('button', {name: 'Done with word boundaries', exact: true}).click();
  await expect(
    page.getByText('The translation changed before its word boundaries were saved.', {exact: true})
  ).toBeVisible();
  await page.reload();
  await row.hover();
  await row.getByRole('button', {name: 'Word boundaries', exact: true}).click();
  await page.getByRole('button', {name: 'Review recovered boundaries', exact: true}).click();
  await expect(page.getByLabel('Word grouping reason', {exact: true})).toHaveValue('My retained correction');
  await page.getByRole('button', {name: 'Done with word boundaries', exact: true}).click();
  await expect(page.locator('.word-boundary-editor')).toHaveCount(0);
  const current = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(current.source_tokens.tokens[0].end).toBe(2);
  expect(current.segment.source_text).toBe(state.segment.source_text);
  expect(current.head).toEqual(state.head);
});
