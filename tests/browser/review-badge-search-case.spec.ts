import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// #403: the Review tab's count is one number on Review, Words and History: the open threads of the passage's
// conversation. #404: English is found in any case by Find and Go to (⌘P), and Tibetan exactly, tsheg included.
// Fixtures are synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'review-badge-search-case'};
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const tab = (page: Page, name: string) => page.getByRole('tab', {name: new RegExp(`^${name}`)});
const badge = (page: Page) => tab(page, 'Review').locator('.tab-count');
const openThreads = (page: Page) =>
  page.locator('#passage-inspector .conversation .conv-threads').first().locator('.conv-thread');

async function aligned(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  // Earlier specs can install library-wide glossaries in the shared test server.
  const selection = await page.request.put(`/api/projects/${p.project.project_id}/shared-policies`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {expected_version: 0, collection_ids: []}
  });
  expect(selection.ok(), await selection.text()).toBeTruthy();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return {
    pid: p.project.project_id as string,
    eid: await page.getByLabel('Translation edition', {exact: true}).inputValue()
  };
}
async function rhythm(page: Page) {
  const p = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await expect(row(page, 1)).toBeVisible();
}

test('#403: the Review count is the same open threads on Review, Words and History', async ({page}) => {
  const {pid, eid} = await aligned(page);
  // The review's point carries its own suggestion, which is one thread, not a point and a suggestion; an open note is another.
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  const noteId = crypto.randomUUID();
  const posted = await page.request.post(`/api/projects/${pid}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: noteId,
      edition_id: eid,
      segment_id: 1,
      body: 'A note that waits on this passage.',
      assigned_to: 'reviewer'
    }
  });
  expect(posted.ok(), await posted.text()).toBeTruthy();
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  // One point, and the suggestion it carries pending beside it.
  expect(state.points).toHaveLength(1);
  expect(
    state.proposals.filter(
      (proposal: {state: string; new_text: string}) =>
        proposal.state === 'pending' && proposal.new_text === 'Written Tibetan'
    )
  ).toHaveLength(1);
  await page.reload();
  await expect(row(page)).toBeVisible();
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(openThreads(page)).toHaveCount(2);
  await expect(badge(page)).toHaveText('2');
  for (const name of ['Words', 'History', 'Review', 'History', 'Words']) {
    await tab(page, name).click();
    await expect(tab(page, name)).toHaveAttribute('aria-selected', 'true');
    await expect(badge(page)).toHaveText('2');
  }
  // Reopened on Words by a reload, before the Review tab has shown anything, it counts the same.
  await expect(page).toHaveURL(/passage=1/);
  await page.waitForTimeout(400);
  await page.reload();
  await expect(tab(page, 'Words')).toHaveAttribute('aria-selected', 'true');
  await expect(badge(page)).toHaveText('2');
  await tab(page, 'History').click();
  await expect(badge(page)).toHaveText('2');
  // The note resolved in another window: History counts again, and Review agrees.
  const resolved = await page.request.patch(`/api/projects/${pid}/threads/${noteId}`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      edition_id: eid,
      expected_revision: (await posted.json()).entity_version ?? 1,
      state: 'completed'
    }
  });
  expect(resolved.ok(), await resolved.text()).toBeTruthy();
  await expect(badge(page)).toHaveText('1', {timeout: 15000});
  await tab(page, 'Review').click();
  await expect(openThreads(page)).toHaveCount(1);
  await expect(badge(page)).toHaveText('1');
  await tab(page, 'Words').click();
  await expect(badge(page)).toHaveText('1');
});

test('#404: Find matches English in any case and Tibetan exactly, tsheg included', async ({page}) => {
  await rhythm(page);
  await page.locator('article[aria-label="Passage 4"] [role=textbox]').click();
  await page.keyboard.press('ControlOrMeta+f');
  const field = page.getByRole('searchbox', {name: 'Find in text', exact: true}),
    count = page.locator('.find-count');
  const marked = () => page.evaluate(() => CSS.highlights.get('kanava-find')?.size ?? 0);
  // "Primordial wisdom is present." (9) begins with the word; "…self-arising primordial wisdom:" (19) has it in the middle.
  // Each time from another count ("…is present." is in 7 to 14), so the count read is this query's.
  for (const words of ['primordial', 'Primordial', 'PRIMORDIAL']) {
    await field.fill('present');
    await expect(count).toHaveText('8 matches');
    await field.fill(words);
    await expect(count).toHaveText('2 matches');
    await expect.poll(marked).toBe(2);
  }
  await field.press('Enter');
  await expect(count).toHaveText('1 of 2');
  await field.press('Enter');
  await expect(count).toHaveText('2 of 2');
  expect(await page.evaluate(() => CSS.highlights.get('kanava-find-current')?.size ?? 0)).toBe(1);
  // The marks are the words as written.
  expect(
    await page.evaluate(() =>
      [...CSS.highlights.get('kanava-find')!].map(range => (range as Range).toString()).sort()
    )
  ).toEqual(['Primordial', 'primordial']);
  // Tibetan has no case and is matched exactly: ཡེ་ཤེས in 6, 9 and 19; with a non-breaking tsheg, nowhere.
  await field.fill('ཡེ་ཤེས');
  await expect(count).toHaveText('3 matches');
  await field.fill('ཡེ༌ཤེས');
  await expect(count).toHaveText('No matches');
});

test('#404: Go to finds a passage by its English words in any case', async ({page}) => {
  await rhythm(page);
  const go = page.getByRole('dialog', {name: 'Search', exact: true});
  for (const words of ['primordial', 'PRIMORDIAL']) {
    await page.keyboard.press('ControlOrMeta+p');
    await expect(go).toBeVisible();
    await page.keyboard.type(words);
    const found = go.getByRole('group', {name: 'Passages'}).getByRole('option');
    await expect(found).toHaveCount(2);
    await expect(found.nth(0)).toContainText('Passage 9');
    await expect(found.nth(1)).toContainText('Passage 19');
    await page.keyboard.press('Escape');
    await expect(go).toBeHidden();
  }
  // Chosen, the passage opens where its words are.
  await page.keyboard.press('ControlOrMeta+p');
  await page.keyboard.type('Primordial');
  await expect(go.getByRole('group', {name: 'Passages'}).getByRole('option')).toHaveCount(2);
  await page.keyboard.press('Enter');
  await expect(go).toBeHidden();
  await expect(row(page, 9)).toHaveClass(/active/);
});
