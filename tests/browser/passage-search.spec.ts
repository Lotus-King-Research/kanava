import {chooseProject, menuCommand} from './navigation_helpers';
import {test, expect, type Page} from '@playwright/test';
const headers = {'X-Kanava-Client': 'passage-search-fixture'};
const ctrl = process.platform === 'darwin' ? 'Meta' : 'Control';
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeVisible();
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  for (const segment of [2, 4])
    expect(
      (
        await page.request.post(`/api/editions/${eid}/segments/${segment}/ready`, {
          headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
          data: {revision: 1, acknowledge_findings: true, ready: true}
        })
      ).ok()
    ).toBeTruthy();
  return {
    p,
    eid,
    other: p.editions.find((e: any) => e.translation_edition_id !== eid).translation_edition_id
  };
}
async function rows(page: Page) {
  return page
    .locator('.editing-unit')
    .evaluateAll(nodes => nodes.map(n => Number((n as HTMLElement).dataset.segment)));
}
/** The find bar (⌘F) holds the words, where to look and which passages to show. */
const find = (page: Page) => page.getByRole('region', {name: 'Find in text', exact: true});
async function openFind(page: Page) {
  if (!(await find(page).isVisible())) await page.keyboard.press('ControlOrMeta+f');
  await expect(find(page)).toBeVisible();
}
async function filter(page: Page, value: string) {
  await openFind(page);
  await find(page)
    .getByRole('radiogroup', {name: 'Show', exact: true})
    .locator(`[data-value="${value}"]`)
    .click();
}
async function scope(page: Page, value: string) {
  await openFind(page);
  await find(page)
    .getByRole('radiogroup', {name: 'Search in', exact: true})
    .locator(`[data-value="${value}"]`)
    .click();
}
async function words(page: Page, value: string) {
  await openFind(page);
  const field = find(page).getByRole('searchbox', {name: 'Find in text', exact: true});
  await field.fill(value);
  await field.press('Enter');
}

test('Ready and unresolved filters follow source order and keep edition readiness independent', async ({
  page
}) => {
  const {other} = await open(page);
  await filter(page, 'ready');
  await expect.poll(() => rows(page)).toEqual([2, 4]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByText('No unresolved passages in these results.', {exact: true})).toBeVisible();
  await filter(page, 'not_ready');
  await expect.poll(() => rows(page)).toEqual([1, 3]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 3', exact: true})).toBeFocused();
  await page.getByRole('button', {name: 'Previous unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toBeFocused();
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  await expect.poll(() => rows(page)).toEqual([1, 2, 3, 4]);
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 2', exact: true})).toBeFocused();
  await page.screenshot({path: 'test-results/passage-filters.png'});
});

test('annotation search is literal, preserves source identity, and survives reload', async ({page}) => {
  const {p, eid} = await open(page);
  expect(
    (
      await page.request.put(`/api/projects/${p.project.project_id}/annotations/fixture-${eid}`, {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          expected_revision: 0,
          annotation: {
            type: 'research',
            body: '[.*] An exact research note.',
            text_version_id: p.source_edition.active_text_version_id,
            translation_edition_id: eid,
            segment_id: 3
          }
        }
      })
    ).ok()
  ).toBeTruthy();
  await scope(page, 'annotations');
  await words(page, '[.*]');
  await expect.poll(() => rows(page)).toEqual([3]);
  // A reload keeps the find, so the bar is open with its words and scope.
  await page.reload();
  await expect(find(page).getByRole('searchbox', {name: 'Find in text', exact: true})).toHaveValue('[.*]');
  await expect(find(page).locator('[data-value="annotations"]')).toHaveAttribute('aria-checked', 'true');
  await expect.poll(() => rows(page)).toEqual([3]);
  await scope(page, 'target');
  await expect(page.getByText('No passage contains “[.*]”.', {exact: true})).toBeVisible();
  await words(page, 'Tibetan');
  await expect.poll(() => rows(page)).toEqual([1, 2, 3, 4]);
});

test('unresolved shortcuts flush typing, respect composition and leave drafts recoverable', async ({
  page
}) => {
  const {eid} = await open(page);
  const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await first.fill('A draft before moving.');
  await first.press(`${ctrl}+Alt+ArrowDown`);
  const third = page.getByRole('textbox', {name: 'Translation passage 3', exact: true});
  await expect(third).toBeFocused();
  const saved = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect(saved.draft.text).toBe('A draft before moving.');
  await third.dispatchEvent('compositionstart');
  await third.press(`${ctrl}+Alt+ArrowUp`);
  await expect(third).toBeFocused();
  await third.dispatchEvent('compositionend', {data: ''});
  await third.press(`${ctrl}+Alt+ArrowUp`);
  await expect(first).toBeFocused();
  await filter(page, 'alignment');
  await expect.poll(() => rows(page)).toEqual([1]);
  await expect(first).toHaveText('A draft before moving.');
});

test('a delayed unresolved response cannot navigate a different edition', async ({page}) => {
  const {eid, other} = await open(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  let received!: () => void;
  const sent = new Promise<void>(resolve => {
    received = resolve;
  });
  await page.route(`**/editions/${eid}/unresolved?**`, async route => {
    const response = await route.fetch();
    received();
    await held;
    await route.fulfill({response});
  });
  await page.getByRole('button', {name: 'Next unresolved', exact: true}).click();
  await sent;
  await page.getByLabel('Translation edition', {exact: true}).selectOption(other);
  const first = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await first.fill('Another edition remains here.');
  await expect(page.locator('[data-segment="1"] .save-status')).toHaveAttribute('data-activity', 'saved');
  release();
  await menuCommand(page, 'Processing');
  await expect(page.getByRole('region', {name: 'Processing', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(first).toHaveText('Another edition remains here.');
  await expect(page.locator('[data-segment="1"]')).toHaveClass(/active/);
});

test('a Ready decision updates the current filter on its own', async ({page}) => {
  await open(page);
  await filter(page, 'not_ready');
  await expect.poll(() => rows(page)).toEqual([1, 3]);
  const next = page.locator('.pair-row[data-segment="3"]');
  await next.evaluate(node => {
    node.dataset.kept = 'true';
  });
  // ⌘⌥↵ marks the passage Ready from its text.
  await page.locator('.pair-row[data-segment="1"] .target-text').click();
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  await expect.poll(() => rows(page)).toEqual([3]);
  await expect(next).toBeFocused();
  await expect(next).toHaveAttribute('data-kept', 'true');
  await page.getByRole('button', {name: 'Read', exact: true}).click();
  await expect(page.locator('.reading-unit')).toHaveCount(1);
  await expect(page.locator('.reading-unit')).toHaveAttribute('data-segment', '3');
});

test('a saved Ready decision updates the filter even if advancing fails', async ({page}) => {
  const {eid} = await open(page);
  await filter(page, 'not_ready');
  await expect.poll(() => rows(page)).toEqual([1, 3]);
  await page.route(`**/editions/${eid}/unresolved?**`, route =>
    route.fulfill({status: 503, json: {message: 'Service temporarily unavailable.'}})
  );
  const first = page.locator('.pair-row[data-segment="1"]');
  await first.locator('.target-text').click();
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await expect(page.getByText(/^Passage 1 marked Ready\./)).toBeVisible();
  // The Ready succeeded: the failed lookup is a plain notice, not an error (#362), and the filter still updates (#360).
  await expect(
    page.getByText('Ready is saved. The next passage could not be opened.', {exact: true})
  ).toBeVisible();
  await expect(page.locator('.notice.error')).toHaveCount(0);
  await expect.poll(() => rows(page)).toEqual([3]);
  await expect(page.locator('.pair-row[data-segment="1"]')).toHaveCount(0);
});

test('a saved Ready change whose passage refresh fails still updates the filter and shows no error', async ({
  page
}) => {
  const {eid} = await open(page);
  await filter(page, 'ready');
  await expect.poll(() => rows(page)).toContain(2);
  const second = page.locator('.pair-row[data-segment="2"]');
  await second.hover();
  let saved = false;
  await page.route(`**/editions/${eid}/segments/2/ready`, async route => {
    const response = await route.fetch();
    saved = true;
    await route.fulfill({response});
  });
  await page.route(`**/editions/${eid}/segments/2`, route =>
    saved && route.request().method() === 'GET'
      ? route.fulfill({status: 503, json: {message: 'Service temporarily unavailable.'}})
      : route.fallback()
  );
  // ⌘⌥↵ on a Ready passage reopens its review.
  await second.locator('.target-text').click();
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  await expect(page.getByText('Ready marking removed.', {exact: true})).toBeVisible();
  await expect(
    page.getByText('Ready is removed. The passage could not be refreshed.', {exact: true})
  ).toBeVisible();
  await expect(page.locator('.notice.error')).toHaveCount(0);
  await expect.poll(() => rows(page)).not.toContain(2);
});

test('initial translation uncertainty is a point that Ready keeps and Undo opens again', async ({page}) => {
  const p = await (await page.request.post('/__test/search/uncertain', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await filter(page, 'ai_findings');
  await expect.poll(() => rows(page)).toEqual([1]);
  await page.locator('[data-segment="1"] .passage-mark[data-mark=finding]').click();
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#passage-inspector .conversation')).toContainText(
    'Retained source uncertainty from the initial translation fixture.'
  );
  await expect(page.locator('#passage-inspector .inspector-sentence')).toHaveText(
    'One point is yours. Mark Ready keeps the wording and records it as kept.'
  );
  // Ready asks nothing first: it keeps the wording, records the doubt as kept, and says so with Undo.
  await page.locator('.pair-row[data-segment="1"] .target-text').click();
  await page.keyboard.press('ControlOrMeta+Alt+Enter');
  const notice = page
    .locator('.notice-undo')
    .filter({hasText: 'Passage 1 marked Ready. One point recorded as kept.'});
  await expect(notice).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  // Nothing is open on it now, so the findings filter lets it go; Undo brings it back, open again.
  await expect.poll(() => rows(page)).toEqual([]);
  await notice.getByRole('button', {name: 'Undo', exact: true}).click();
  await expect(page.getByText('Ready marking removed.', {exact: true})).toBeVisible();
  await expect.poll(() => rows(page)).toEqual([1]);
  await expect(page.locator('.pair-row[data-segment="1"]')).toHaveAttribute('data-ready', 'false');
});
