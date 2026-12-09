import {chooseProject} from './navigation_helpers';
import {test, expect, type Page, type Locator} from '@playwright/test';
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function open(page: Page) {
  const response = await page.request.post('/__test/alignment/project', {
    headers: {'X-Kanava-Client': 'alignment-tests'}
  });
  expect(response.ok()).toBeTruthy();
  const p = await response.json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  return p;
}
async function select(node: Locator, start: number, end: number) {
  await node.evaluate(
    (node, offsets) => {
      const r = document.createRange();
      r.setStart(node.firstChild!, offsets[0]);
      r.setEnd(node.firstChild!, offsets[1]);
      getSelection()!.removeAllRanges();
      getSelection()!.addRange(r);
      node.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
    },
    [start, end]
  );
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
async function highlighted(page: Page) {
  return page.evaluate(() =>
    Array.from(CSS.highlights.get('kanava-aligned') ?? []).map(r => ({
      text: (r as Range).toString(),
      start: r.startOffset,
      end: r.endOffset
    }))
  );
}

test('inline word boundaries append a snapshot, clear stale mapping and support fresh mapping plus undo', async ({
  page
}) => {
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
  await expect(page.locator('.token-bank')).toHaveCount(2);
  await expect(page.locator('.relationship')).toHaveCount(0);
  let state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.source_tokens.provider).toBe('human');
  expect(state.head).toEqual(before.head);
  expect(state.draft.alignment).toBeNull();
  expect(state.segment.source_text).toBe(before.segment.source_text);
  for (const token of await page.locator('.token-bank .token').all()) await token.click();
  await page.getByRole('button', {name: 'Link selected words', exact: true}).click();
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await page.getByRole('button', {name: 'Accept revision', exact: true}).click();
  await expect(page.getByText('Revision accepted.', {exact: true})).toBeVisible();
  state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.head.source_token_snapshot_id).not.toBe(before.head.source_token_snapshot_id);
  const target = row.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.press(`${ctrl}+z`);
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.revision).toBe(2);
  expect(state.draft.alignment).toBeNull();
});

test('counterpart highlighting selects the exact repeated occurrence and disappears when translation changes', async ({
  page
}) => {
  await open(page);
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  const headers = {'X-Kanava-Client': 'alignment-tests'};
  const groups = [
    {
      source_token_ids: [1],
      target_token_ids: [1],
      kind: 'lexical',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    },
    {
      source_token_ids: [3],
      target_token_ids: [3],
      kind: 'lexical',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    },
    {
      source_token_ids: [4],
      target_token_ids: [4],
      kind: 'punctuation',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    }
  ];
  const draft = await (
    await page.request.put(`/api/editions/${eid}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'fixture',
        operation_id: 'repeated-' + eid,
        expected_sequence: 0,
        expected_parent_revision: 1,
        text: 'Tibetan Tibetan.',
        source_token_snapshot_id: state.source_tokens.token_snapshot_id,
        alignment: groups,
        marks: []
      }
    })
  ).json();
  expect(draft.alignment_valid).toBe(true);
  expect(
    (
      await page.request.post(`/api/editions/${eid}/segments/1/commit`, {
        headers,
        data: {
          operation_id: 'commit-' + eid,
          expected_sequence: draft.sequence,
          expected_parent_revision: 1,
          reason: 'Repeated occurrence fixture'
        }
      })
    ).ok()
  ).toBeTruthy();
  await page.reload();
  const row = page.locator('[data-segment="1"]'),
    source = row.locator('[data-side="source"]'),
    target = row.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await select(source, 5, 8);
  await expect.poll(() => highlighted(page)).toEqual([{text: 'Tibetan', start: 8, end: 15}]);
  await page.screenshot({path: 'test-results/alignment-highlight.png'});
  await select(target, 8, 15);
  await expect.poll(() => highlighted(page)).toEqual([{text: 'ཡིག', start: 5, end: 8}]);
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await target.press('End');
  await page.keyboard.type(' More.');
  await expect(page.locator('.relationship')).toHaveCount(0);
  await expect.poll(() => highlighted(page)).toEqual([]);
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await expect(page.locator('.relationship')).toHaveCount(0);
});

test('incomplete relationship edits autosave and remain undoable after changing the inspector', async ({
  page
}) => {
  await open(page);
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.locator('.relationship').first().getByRole('button', {name: 'Remove', exact: true}).click();
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await page.getByRole('tab', {name: /^History/}).click();
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await expect(page.locator('.relationship')).toHaveCount(0);
  await row.getByRole('textbox', {name: 'Translation passage 1', exact: true}).press(`${ctrl}+z`);
  await expect(row.locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  const toggle = row.getByRole('button', {name: 'Alignment', exact: true});
  if ((await toggle.getAttribute('aria-pressed')) === 'true') await toggle.click();
  await row.hover();
  await toggle.click();
  await expect(page.locator('.relationship')).toHaveCount(1);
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

test('relationship editing supports explicit transliteration with the retained phonetic profile', async ({
  page
}) => {
  await open(page);
  const row = page.locator('[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Alignment', exact: true}).click();
  await page.getByRole('button', {name: 'Edit link', exact: true}).click();
  await page.getByLabel('Kind of link', {exact: true}).selectOption('transliteration');
  await page.getByLabel('Transliteration use', {exact: true}).selectOption('name');
  await page.getByLabel('Explanation', {exact: true}).fill('Declared name in a structural fixture');
  await page.getByRole('button', {name: 'Link selected words', exact: true}).click();
  await expect(row.locator('.save-status')).toHaveAttribute('data-aligned', 'true');
  await page.getByRole('button', {name: 'Accept revision', exact: true}).click();
  await expect(page.getByText('Revision accepted.', {exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(state.head.alignment[0].kind).toBe('transliteration');
  expect(state.head.alignment[0].transliteration_tag).toBe('name');
  expect(state.head.alignment[0].transliteration_profile_ref).toBe(state.transliteration_profile_ref);
  expect(state.ready).toBe(false);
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

test('counterpart highlights use the selected edition’s own occurrence mapping', async ({page}) => {
  const project = await open(page);
  const selected = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  const other = project.editions.find(
    (e: any) => e.translation_edition_id !== selected
  ).translation_edition_id;
  const state = await (await page.request.get(`/api/editions/${other}/segments/1`)).json();
  const groups = [
    {
      source_token_ids: [1],
      target_token_ids: [5],
      kind: 'lexical',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    },
    {
      source_token_ids: [3],
      target_token_ids: [1, 3],
      kind: 'lexical',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    },
    {
      source_token_ids: [4],
      target_token_ids: [6],
      kind: 'punctuation',
      reason: null,
      transliteration_tag: null,
      transliteration_profile_ref: null
    }
  ];
  const headers = {'X-Kanava-Client': 'edition-fixture'};
  const draft = await (
    await page.request.put(`/api/editions/${other}/segments/1/draft`, {
      headers,
      data: {
        client_id: 'fixture',
        operation_id: 'different-' + other,
        expected_sequence: 0,
        expected_parent_revision: 1,
        text: 'Writing from Tibet.',
        source_token_snapshot_id: state.source_tokens.token_snapshot_id,
        alignment: groups,
        marks: []
      }
    })
  ).json();
  expect(draft.alignment_valid).toBe(true);
  expect(
    (
      await page.request.post(`/api/editions/${other}/segments/1/commit`, {
        headers,
        data: {
          operation_id: 'different-commit-' + other,
          expected_sequence: draft.sequence,
          expected_parent_revision: 1,
          reason: 'Synthetic edition-specific mapping'
        }
      })
    ).ok()
  ).toBeTruthy();
  const source = page.locator('[data-segment="1"] [data-side="source"]');
  await select(source, 0, 4);
  await expect.poll(async () => (await highlighted(page)).map(r => r.text)).toEqual(['Tibetan', 'text', '.']);
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Writing from Tibet.'
  );
  await select(source, 0, 4);
  await expect.poll(() => highlighted(page)).toEqual([{text: 'Tibet', start: 13, end: 18}]);
});
