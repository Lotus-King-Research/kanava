import {expect, test, type Browser, type Page} from '@playwright/test';
import {textReady} from './navigation_helpers';

// An agent may reopen a passage a person marked Ready (#399). History tells the reopening as that agent's, by the label
// of its access where Kanava knows it, and never as You or a person's. The test server names the account behind a
// request by the cookie kanava-test-person and makes the request one of that account's agents with the header
// X-Kanava-Test-Agent (scripts/serve_test.py), as hosted Kanava does by session and bearer grant. Fixtures are
// synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'ready-reopen'};

async function person(browser: Browser, baseURL: string, account: string) {
  const context = await browser.newContext({
    baseURL,
    viewport: {width: 1920, height: 1000},
    serviceWorkers: 'block'
  });
  await context.addCookies([{name: 'kanava-test-person', value: account, url: baseURL}]);
  return context.newPage();
}
async function fixture(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const pid = p.project.project_id as string,
    eid = p.editions[0].translation_edition_id as string;
  // Earlier specs can install library-wide glossaries in the shared test server.
  const selection = await page.request.put(`/api/projects/${pid}/shared-policies`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {expected_version: 0, collection_ids: []}
  });
  expect(selection.ok(), await selection.text()).toBeTruthy();
  return {pid, eid};
}
/** Marks passage 1's accepted revision Ready, or reopens it, as whoever `as` makes the request. */
async function ready(page: Page, eid: string, value: boolean, as: Record<string, string> = {}) {
  const response = await page.request.post(`/api/editions/${eid}/segments/1/ready`, {
    headers: {...headers, ...as, 'X-Operation-Id': crypto.randomUUID()},
    data: {revision: 1, ready: value, ...(value ? {acknowledge_findings: true} : {})}
  });
  expect(response.ok(), await response.text()).toBeTruthy();
}
/** Passage 1's Ready events in History, newest first. */
async function readyEvents(page: Page, pid: string, eid: string) {
  await page.goto(`/?project=${pid}&edition=${eid}&view=editor`);
  await textReady(page);
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'History', exact: true}).click();
  const events = page
    .getByRole('region', {name: 'Translation versions', exact: true})
    .locator('.history-event[data-event^="ready:"]');
  await expect(events).toHaveCount(2);
  return events;
}

test('an agent reopening a shared passage is the agent’s in History, named by its access', async ({
  browser,
  baseURL
}) => {
  const owner = await person(browser, baseURL!, 'person-first'),
    editor = await person(browser, baseURL!, 'person-second');
  try {
    const {pid, eid} = await fixture(owner);
    await ready(owner, eid, true);
    await ready(owner, eid, false, {'X-Kanava-Test-Agent': 'grant-first'});
    for (const [page, marker] of [
      [owner, 'You'],
      [editor, 'first']
    ] as const) {
      const events = await readyEvents(page, pid, eid),
        reopening = events.nth(0),
        marking = events.nth(1);
      // The agent's access belongs to the owner, yet the reopening is the agent's: neither You nor first.
      await expect(reopening).toHaveAttribute('data-who', 'agent');
      await expect(reopening.locator('.conv-who')).toHaveText('Agent “Research agent”');
      await expect(reopening.locator('.conv-ai')).toHaveText('ai');
      await expect(reopening.locator('.conv-what')).toHaveText('reopened it');
      await expect(marking.locator('.conv-who')).toHaveText(marker);
      await expect(marking.locator('.conv-what')).toHaveText('marked it Ready');
    }
  } finally {
    await owner.context().close();
    await editor.context().close();
  }
});

test('an agent reopening a passage in local Kanava is the agent’s in History', async ({page}) => {
  const {pid, eid} = await fixture(page);
  await ready(page, eid, true);
  await ready(page, eid, false, {'X-Kanava-Client': 'agent-cli'});
  const events = await readyEvents(page, pid, eid);
  await expect(events.nth(0)).toHaveAttribute('data-who', 'agent');
  await expect(events.nth(0).locator('.conv-who')).toHaveText('Agent');
  await expect(events.nth(0).locator('.conv-what')).toHaveText('reopened it');
  await expect(events.nth(1).locator('.conv-who')).toHaveText('You');
  await expect(events.nth(1).locator('.conv-what')).toHaveText('marked it Ready');
});
