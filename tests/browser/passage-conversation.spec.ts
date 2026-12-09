import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// The passage conversation: the Review tab shows what is open on a passage, as threads, and History tells its story
// (review rounds among the saved versions). The inspector's foot says what is open and whose turn it is. Fixtures are
// synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'passage-conversation'};
async function open(page: Page) {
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
    eid: await page.getByLabel('Translation edition', {exact: true}).inputValue(),
    word: p.editions.find((edition: {purpose: string}) => edition.purpose === 'close')
      .translation_edition_id as string
  };
}
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
const foot = (page: Page) => page.locator('#passage-inspector .inspector-footer');
async function show(page: Page, id = 1) {
  await row(page, id).hover();
  await row(page, id).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(conversation(page)).toBeVisible();
}
async function note(page: Page, pid: string, eid: string, body: string, assigned_to = 'reviewer') {
  const response = await page.request.post(`/api/projects/${pid}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      body,
      assigned_to
    }
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test('Readable Notes can preview Word and approve a draft with current word links', async ({page}) => {
  const {eid, word} = await open(page);
  const path = `/api/editions/${eid}/segments/1`,
    wordPath = `/api/editions/${word}/segments/1`;
  await page.getByRole('textbox', {name: 'Translation passage 1', exact: true}).fill('Tibetan writing.');
  await expect(row(page).locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await show(page);
  const ready = foot(page).getByRole('button', {name: 'Accept and mark Ready', exact: true});
  await expect(ready).toBeDisabled();
  await conversation(page).getByText('Also apply to Word', {exact: true}).click();
  const preview = conversation(page).locator('.conv-word-preview');
  await expect(preview.locator('del')).toHaveText('text.');
  await expect(preview.locator('ins')).toHaveText('writing.');
  expect((await (await page.request.get(wordPath)).json()).draft).toBeNull();
  await preview.getByRole('button', {name: 'Save Word draft', exact: true}).click();
  await expect(conversation(page).getByText('Word draft saved', {exact: true})).toBeVisible();
  const items = await (await page.request.get(`${path}/alignment-proposals`)).json();
  expect(
    (
      await page.request.post(`/__test/alignment/complete/${items[0].request_id}?uncertain=false`, {headers})
    ).ok()
  ).toBeTruthy();
  await expect(ready).toBeEnabled();
  await ready.click();
  await expect.poll(async () => (await (await page.request.get(path)).json()).ready).toBe(true);
  const state = await (await page.request.get(path)).json();
  expect(state.head.target_text).toBe('Tibetan writing.');
  expect(state.draft.alignment_valid).toBe(true);
  const wordState = await (await page.request.get(wordPath)).json();
  expect(wordState.draft.text).toBe('Tibetan writing.');
  expect(wordState.head.target_text).toBe('Tibetan text.');
  expect(wordState.ready).toBe(false);
});

test('review rounds are told in History among the saved versions, and Review keeps only what is open', async ({
  page
}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  const path = `/api/editions/${eid}/segments/1`,
    state = await (await page.request.get(path)).json();
  const saved = await page.request.put(`${path}/draft`, {
    headers,
    data: {
      client_id: 'conversation-fixture',
      operation_id: crypto.randomUUID(),
      expected_sequence: state.draft?.sequence ?? 0,
      expected_parent_revision: state.head.revision,
      text: 'Written text.',
      source_token_snapshot_id: state.head.source_token_snapshot_id,
      alignment: state.head.alignment,
      marks: []
    }
  });
  expect(saved.ok(), await saved.text()).toBeTruthy();
  const committed = await page.request.post(`${path}/commit`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      expected_sequence: (await saved.json()).sequence,
      expected_parent_revision: state.head.revision,
      reason: 'Conversation round fixture'
    }
  });
  expect(committed.ok(), await committed.text()).toBeTruthy();
  expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
  await page.reload();
  await show(page);
  // Review says where the passage stands, once, and lists nothing that is settled.
  await expect(conversation(page).locator('.conv-standing')).toHaveText('Translated · reviewed twice');
  await expect(conversation(page).locator('.conv-thread')).toHaveCount(0);
  await expect(conversation(page).locator('.conv-empty')).toHaveText('Nothing is open on this passage.');
  // History is one timeline, newest first: the passing round, the revision it reviewed, the round that asked for it.
  await page.getByRole('tab', {name: /^History/}).click();
  const history = page.locator('#translation-versions .version-list > *');
  const events = page.locator('#translation-versions .history-event');
  await expect(events).toHaveCount(2);
  await expect(events.nth(0)).toContainText('passed it');
  await expect(events.nth(0)).toContainText('round two');
  await expect(events.nth(1)).toContainText('asked for changes');
  await expect(events.nth(1)).toContainText('round one');
  await expect(events.nth(1)).toContainText('Review the proposed wording in this retained fixture.');
  await expect(history.first()).toHaveClass(/history-event/);
  // The versions name the revision the events speak of, and an earlier accepted one can come back as a draft.
  const revision = page
    .locator('#translation-versions .version-entry')
    .filter({hasText: 'Accepted revision 2'});
  await expect(revision.getByRole('button', {name: 'Restore as a new draft', exact: true})).toBeVisible();
  // The current version is not offered back to itself (cohesion C6).
  const current = page
    .locator('#translation-versions .version-entry')
    .filter({has: page.locator('.version-current:visible')});
  await expect(current).toHaveCount(1);
  await expect(current.getByRole('button', {name: 'Restore as a new draft', exact: true})).toHaveCount(0);
  await page.getByRole('tab', {name: /^Review/}).click();
  await expect(foot(page).locator('.inspector-standing')).toHaveText('Reviewed · nothing open');
  await expect(foot(page).locator('.inspector-sentence')).toHaveText('Nothing is open.');
});

test('a failed close keeps the reason dialog and its text', async ({page}) => {
  const {pid, eid} = await open(page);
  await note(page, pid, eid, 'A thread to close.');
  await show(page);
  const thread = conversation(page).locator('.conv-thread').filter({hasText: 'A thread to close.'});
  await thread.getByRole('button', {name: 'More', exact: true}).click();
  await thread.getByRole('button', {name: 'Close without resolving…', exact: true}).click();
  const modal = page.getByRole('dialog', {name: 'Close without resolving'}),
    reason = modal.getByLabel('Reason for closing');
  await reason.fill('Keep this explanation');
  await page.route(`**/projects/${pid}/threads/*`, route =>
    route.request().method() === 'PATCH'
      ? route.fulfill({status: 503, json: {detail: 'unavailable'}})
      : route.continue()
  );
  await modal.getByRole('button', {name: 'Close note', exact: true}).click();
  await expect(modal).toBeVisible();
  await expect(reason).toHaveValue('Keep this explanation');
  await page.unroute(`**/projects/${pid}/threads/*`);
  await modal.getByRole('button', {name: 'Close note', exact: true}).click();
  await expect(modal).toBeHidden();
  await expect(thread).toHaveAttribute('data-status', 'closed');
});

test('leaving Review does not retain its old empty summary after a new note', async ({page}) => {
  const {pid, eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
  await show(page);
  await expect(foot(page).locator('.inspector-sentence')).toHaveText('Nothing is open.');
  await page.getByRole('tab', {name: /^Words/}).click();
  await note(page, pid, eid, 'A new finding while Words is open.');
  await page.evaluate(() => document.dispatchEvent(new Event('kanava:notes-changed')));
  await expect(foot(page).locator('.inspector-sentence')).not.toHaveText('Nothing is open.', {
    timeout: 10000
  });
});

test('changed check messages replace cached text without a new revision', async ({page}) => {
  const {eid} = await open(page);
  let message = 'Original check message';
  await page.route(`**/editions/${eid}/segments/1`, async route => {
    const response = await route.fetch(),
      state = await response.json();
    // A check reaches the Review tab as a point's voice, as passage_points.py composes it.
    state.validation_findings = [{code: 'fixture', message}];
    state.points = [
      {
        point_id: 'fixture-check',
        source_token_ids: [],
        target_spans: [],
        decision: null,
        voices: [
          {
            kind: 'check',
            who: 'checks',
            index: 0,
            code: 'fixture',
            note: message,
            source_token_ids: [],
            target_spans: []
          }
        ]
      }
    ];
    await route.fulfill({response, json: state});
  });
  await show(page);
  await expect(conversation(page)).toContainText(message);
  message = 'Updated check message';
  await expect(conversation(page)).toContainText(message, {timeout: 10000});
  await expect(conversation(page)).not.toContainText('Original check message');
});

test('a refresh deferred by focused controls renders when focus leaves', async ({page}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  let message = 'Review the proposed wording in this retained fixture.';
  await page.route(`**/editions/${eid}/segments/1`, async route => {
    const response = await route.fetch(),
      state = await response.json();
    if (state.reviews.length) state.reviews[0].findings[0].note = message;
    for (const point of state.points ?? [])
      for (const voice of point.voices) if (voice.kind === 'finding') voice.note = message;
    await route.fulfill({response, json: state});
  });
  await show(page);
  const thread = conversation(page).locator('.conv-thread').filter({hasText: message});
  await thread.getByRole('button', {name: 'Use this wording', exact: true}).focus();
  message = 'Updated review finding';
  await page.waitForTimeout(2500);
  await page.getByRole('tab', {name: /^Review/}).focus();
  await expect(conversation(page)).toContainText(message, {timeout: 5000});
});

test('a failed history read retries without another state change', async ({page}) => {
  const {eid} = await open(page);
  await show(page);
  let attempts = 0;
  await page.route(`**/editions/${eid}/segments/1/history`, async route => {
    if (++attempts === 1) await route.fulfill({status: 503, json: {detail: 'unavailable'}});
    else await route.continue();
  });
  expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
  await expect(conversation(page).locator('.conv-standing')).toHaveText('Translated · reviewed once', {
    timeout: 10000
  });
  expect(attempts).toBeGreaterThanOrEqual(2);
});

test('a long conversation can load replies beyond the first 200', async ({page}) => {
  const {pid, eid} = await open(page),
    root = await note(page, pid, eid, 'Long thread.');
  await page.route(`**/projects/${pid}/threads?*`, async route => {
    const response = await route.fetch(),
      result = await response.json();
    const thread = result.entries.find((item: any) => item.annotation_id === root.annotation_id);
    if (thread) thread.reply_count = 205;
    await route.fulfill({response, json: result});
  });
  await page.route(`**/projects/${pid}/threads/${root.annotation_id}/comments?*`, async route => {
    const after = Number(new URL(route.request().url()).searchParams.get('after'));
    if (after === 200) await new Promise(resolve => setTimeout(resolve, 2500));
    const end = Math.min(after + 50, 205);
    const entries = Array.from({length: end - after}, (_, index) => ({
      ...root,
      annotation_id: `reply-${after + index + 1}`,
      parent_annotation_id: root.annotation_id,
      body: `Reply ${after + index + 1}`,
      reply_count: 0
    }));
    await route.fulfill({json: {thread: root, entries, next_after: end < 205 ? end : null}});
  });
  await show(page);
  const thread = conversation(page).locator('.conv-thread').filter({hasText: 'Long thread.'});
  await expect(thread.getByRole('button', {name: 'Load more replies', exact: true})).toHaveCount(1);
  await thread.getByRole('button', {name: 'Load more replies', exact: true}).click();
  await expect(thread).toContainText('Reply 205');
  await expect(thread.getByRole('button', {name: 'Load more replies', exact: true})).toHaveCount(0);
});

test('a slower comments refresh cannot replace newer replies', async ({page}) => {
  const {pid, eid} = await open(page),
    root = await note(page, pid, eid, 'Racing thread.');
  let phase = 0,
    release!: () => void,
    started!: () => void,
    completed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/projects/${pid}/threads?*`, async route => {
    const response = await route.fetch(),
      result = await response.json();
    const thread = result.entries.find((item: any) => item.annotation_id === root.annotation_id);
    if (thread && phase) {
      thread.reply_count = phase;
      thread.entity_version += phase;
    }
    await route.fulfill({response, json: result});
  });
  await page.route(`**/projects/${pid}/threads/${root.annotation_id}/comments?*`, async route => {
    const generation = phase;
    if (generation === 1) {
      started();
      await held;
    }
    const reply = {
      ...root,
      annotation_id: `reply-${generation}`,
      parent_annotation_id: root.annotation_id,
      body: generation === 1 ? 'Older reply' : 'Newer reply',
      reply_count: 0,
      entity_version: generation
    };
    try {
      await route.fulfill({json: {thread: root, entries: [reply], next_after: null}});
    } finally {
      if (generation === 1) completed();
    }
  });
  try {
    await show(page);
    const thread = conversation(page).locator('.conv-thread').filter({hasText: 'Racing thread.'});
    await expect(thread.getByRole('textbox', {name: 'Reply to this note', exact: true})).toBeVisible();
    phase = 1;
    await requested;
    phase = 2;
    await thread.getByRole('textbox', {name: 'Reply to this note', exact: true}).fill('Actual response');
    await thread.getByRole('button', {name: 'Reply', exact: true}).click();
    await expect(thread).toContainText('Newer reply');
    release();
    await done;
    expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
    await expect(conversation(page).locator('.conv-standing')).toHaveText('Translated · reviewed once', {
      timeout: 10000
    });
    await expect(thread).toContainText('Newer reply');
    await expect(thread).not.toContainText('Older reply');
  } finally {
    release();
  }
});

test('the editor’s final pass arrives as a question and a wording, each its own thread', async ({page}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/final-edit/${eid}/1`, {headers})).ok()).toBeTruthy();
  await show(page);
  const query = conversation(page).locator('.conv-thread').filter({hasText: 'Keep the language name'});
  await expect(query.locator('.conv-anchor')).toHaveText('“Tibetan”');
  await expect(query.locator('.conv-message-head').first()).toContainText('Editor');
  await expect(query.locator('.conv-message-head').first()).toContainText('asks before the final pass');
  await expect(query.locator('.conv-state')).toHaveText('Your turn');
  const wording = conversation(page)
    .locator('.conv-thread')
    .filter({hasText: 'Let the line land on its noun.'});
  await expect(wording.locator('.conv-message-head')).toContainText('suggests a final wording');
  await expect(wording.locator('.conv-proposal-label')).toHaveText('The editor’s wording');
  await expect(conversation(page).locator('.conv-chip[data-turn=you]')).toHaveText(
    '1 suggestion and 1 note for you'
  );
  await wording.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText(
    'Tibetan, plainly said.'
  );
  // A taken wording is settled: it leaves Review, and History tells it.
  await expect(wording).toHaveCount(0);
  await expect(conversation(page).locator('.conv-chip[data-turn=you]')).toHaveText('1 note for you');
  // Answering the editor is a reply; resolving the question settles it.
  await query
    .getByRole('textbox', {name: 'Reply to this note', exact: true})
    .fill('Keep the name; it is the established term.');
  await query.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(query.locator('.conv-message')).toHaveCount(2);
  await query.getByRole('button', {name: 'Resolve', exact: true}).click();
  await expect(query).toHaveAttribute('data-status', 'completed');
});

test('the foot names the points Ready keeps, and Ready records them as kept', async ({page}) => {
  const {pid, eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  const asked = await note(page, pid, eid, 'Ask about the verb.', 'translator');
  await note(page, pid, eid, 'A note to come back to.');
  await show(page);
  await expect(foot(page).locator('.inspector-standing')).toHaveText('The translator is writing a reply');
  // The chips count the open threads by whose turn they are; the foot says what Ready does with the open point.
  await expect(foot(page).locator('.inspector-sentence')).toHaveText(
    'One point is yours. Mark Ready keeps the wording and records it as kept.'
  );
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveText('Review3');
  await foot(page).getByRole('button', {name: 'Mark Ready', exact: true}).click();
  await expect(row(page)).toHaveAttribute('data-ready', 'true');
  await expect(row(page, 2)).toHaveClass(/active/);
  await row(page).getByRole('button', {name: 'Select passage 1', exact: true}).click();
  await expect(foot(page).locator('.inspector-standing')).toHaveText('Ready');
  await expect(conversation(page).locator('.conv-colophon')).toContainText('You marked it Ready.');
  await expect(conversation(page).locator('.conv-colophon')).toContainText(
    'Ready kept the wording on one point.'
  );
  await expect(conversation(page).locator('.conv-thread[data-state=open] .conv-state').first()).toHaveText(
    'Acknowledged at Ready'
  );
  // Withdraw the queued translator work, so no later test's fixture run picks it up.
  const current = (
    await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()
  ).entries.find((n: any) => n.annotation_id === asked.annotation_id);
  expect(
    (
      await page.request.patch(`/api/projects/${pid}/threads/${asked.annotation_id}`, {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          edition_id: eid,
          expected_revision: current.entity_version,
          assigned_to: 'reviewer'
        }
      })
    ).ok()
  ).toBeTruthy();
});

test('what arrived since you last looked is marked, and your own words never are', async ({page}) => {
  const {pid, eid} = await open(page);
  const asked = await note(page, pid, eid, 'Please tighten this line.', 'translator');
  await show(page);
  await expect(conversation(page).locator('.conv-new')).toHaveCount(0);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(page.locator('.inspector')).toBeHidden();
  await page.waitForTimeout(30);
  await note(page, pid, eid, 'My own new words.');
  await show(page);
  await expect(conversation(page)).toContainText('My own new words.');
  await expect(conversation(page).locator('.conv-new')).toHaveCount(0);
  await row(page).hover();
  await row(page).getByRole('button', {name: 'Review', exact: true}).click();
  await expect(page.locator('.inspector')).toBeHidden();
  // The fixture worker takes the oldest queued job first, so run it until this thread's answer arrives.
  await expect
    .poll(
      async () => {
        await page.request.post('/__test/annotations/run', {headers});
        return (
          await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()
        ).entries.find((n: any) => n.annotation_id === asked.annotation_id).state;
      },
      {timeout: 20000}
    )
    .toBe('completed');
  await show(page);
  const card = conversation(page).locator('.conv-thread[data-status=completed]');
  await card.locator('.conv-thread-line').click();
  await expect(card.locator('.conv-new')).toHaveCount(1);
  await expect(card.locator('.conv-new + .conv-message')).toContainText('Translator');
  await expect(card.getByText('Also apply to Word', {exact: true})).toBeVisible();
  await expect(conversation(page).getByText('Also apply to Word', {exact: true})).toHaveCount(1);
});

test('a refresh of another thread does not discard replies loaded concurrently', async ({page}) => {
  const {pid, eid} = await open(page),
    first = await note(page, pid, eid, 'Long cached thread.');
  const second = await note(page, pid, eid, 'Another changing thread.');
  let phase = 0,
    release!: () => void,
    started!: () => void,
    completed!: () => void;
  const held = new Promise<void>(resolve => {
    release = resolve;
  });
  const requested = new Promise<void>(resolve => {
    started = resolve;
  });
  const done = new Promise<void>(resolve => {
    completed = resolve;
  });
  await page.route(`**/projects/${pid}/threads?*`, async route => {
    const response = await route.fetch(),
      result = await response.json();
    for (const thread of result.entries) {
      if (thread.annotation_id === first.annotation_id) thread.reply_count = 205;
      if (thread.annotation_id === second.annotation_id && phase) {
        thread.reply_count = 1;
        thread.entity_version += 1;
      }
    }
    await route.fulfill({response, json: result});
  });
  await page.route(`**/projects/${pid}/threads/${first.annotation_id}/comments?*`, async route => {
    const after = Number(new URL(route.request().url()).searchParams.get('after')),
      end = Math.min(after + 50, 205);
    const entries = Array.from({length: end - after}, (_, index) => ({
      ...first,
      annotation_id: `reply-${after + index + 1}`,
      parent_annotation_id: first.annotation_id,
      body: `Reply ${after + index + 1}`,
      reply_count: 0
    }));
    await route.fulfill({json: {thread: first, entries, next_after: end < 205 ? end : null}});
  });
  await page.route(`**/projects/${pid}/threads/${second.annotation_id}/comments?*`, async route => {
    started();
    await held;
    try {
      await route.fulfill({
        json: {
          thread: second,
          entries: [
            {
              ...second,
              annotation_id: 'other-reply',
              parent_annotation_id: second.annotation_id,
              body: 'Other reply',
              reply_count: 0
            }
          ],
          next_after: null
        }
      });
    } finally {
      completed();
    }
  });
  try {
    await show(page);
    const thread = conversation(page).locator('.conv-thread').filter({hasText: 'Long cached thread.'});
    await expect(thread.getByRole('button', {name: 'Load more replies', exact: true})).toBeVisible();
    phase = 1;
    await requested;
    await thread.getByRole('button', {name: 'Load more replies', exact: true}).click();
    await expect(thread).toContainText('Reply 205');
    release();
    await done;
    await page.waitForTimeout(300);
    await expect(thread).toContainText('Reply 205');
    await expect(thread.getByRole('button', {name: 'Load more replies', exact: true})).toHaveCount(0);
  } finally {
    release();
  }
});

test('a point is answered on its own thread: keep the wording with a reason, reopen it, or ask the translator', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  // The rows read the review on load; the fixture wrote it after.
  await page.reload();
  await expect(row(page)).not.toHaveAttribute('data-findings', '0');
  await show(page);
  const point = conversation(page).locator('.conv-thread', {
    hasText: 'Review the proposed wording in this retained fixture.'
  });
  await expect(point.locator('.conv-state')).toHaveText('Your turn');
  // Inside a point the suggestion offers only its wording: keeping the current one is the point's own answer.
  await expect(point.getByRole('button', {name: 'Use this wording', exact: true})).toBeVisible();
  await expect(point.getByRole('button', {name: 'Keep the current one', exact: true})).toHaveCount(0);
  // Keep the wording, with what is written as the reason: the point closes, attributed to you, and its suggestion is declined.
  await point.getByRole('textbox').fill('The established rendering.');
  await point.getByRole('button', {name: 'Keep the wording', exact: true}).click();
  await expect(point.locator('.conv-state')).toHaveText('Kept');
  // A kept point folds to its line among the resolved threads, like any other; opened, it tells who kept it and why.
  await point.locator('.conv-thread-line').click();
  const told = point.locator('.conv-thread-body');
  await expect(told).toBeVisible();
  await expect(told).toContainText('kept the wording');
  await expect(told).toContainText('The established rendering.');
  await expect(told).toContainText('You kept the current wording instead.');
  // Nothing is open on the passage now: the gutter and the foot follow.
  await expect(row(page)).toHaveAttribute('data-findings', '0');
  await expect(foot(page).locator('.inspector-sentence')).toHaveText('Nothing is open.');
  // Reopen withdraws the answer, and the suggestion is undecided again.
  await point.getByRole('button', {name: 'Reopen', exact: true}).click();
  await expect(point.locator('.conv-state')).toHaveText('Your turn');
  await expect(point.getByRole('button', {name: 'Use this wording', exact: true})).toBeVisible();
  await expect(row(page)).not.toHaveAttribute('data-findings', '0');
  // Ask the translator with nothing written sends the point itself as the question; the point then waits for the translator.
  await point.getByRole('button', {name: 'Ask the translator', exact: true}).click();
  await expect(point).toContainText('Please look at this point again.');
  await expect(conversation(page).locator('.conv-chip[data-turn=translator]')).toHaveText(
    '1 point with the translator'
  );
  await expect(foot(page).locator('.inspector-sentence')).toHaveText(
    'One point waits for the translator. Mark Ready keeps the wording and records it as kept.'
  );
  // Withdraw the queued translator work, so no later test's fixture run picks it up.
  const entries = (await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json())
    .entries;
  const asked = entries.find((n: any) => n.tags?.some((tag: string) => tag.startsWith('point:')));
  expect(
    (
      await page.request.patch(`/api/projects/${pid}/threads/${asked.annotation_id}`, {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          edition_id: eid,
          expected_revision: asked.entity_version,
          assigned_to: 'reviewer'
        }
      })
    ).ok()
  ).toBeTruthy();
});

test('a later passing review settles superseded findings, and Ready covers only what was open when it was decided', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
  await show(page);
  // #330: the earlier review's finding is history, not your turn: History tells it as round one, and Review leaves it out.
  // (Its suggestion stays decidable on its own.)
  await expect(conversation(page).locator('.conv-thread', {hasText: 'asks for a change'})).toHaveCount(0);
  await page.getByRole('tab', {name: /^History/}).click();
  await expect(
    page.locator('#translation-versions .history-event').filter({hasText: 'round one'})
  ).toContainText('asked for changes');
  await page.getByRole('tab', {name: /^Review/}).click();
  await foot(page).getByRole('button', {name: 'Mark Ready', exact: true}).click();
  await expect(row(page)).toHaveAttribute('data-ready', 'true');
  await row(page).getByRole('button', {name: 'Select passage 1', exact: true}).click();
  const colophon = conversation(page).locator('.conv-colophon');
  // The colophon counts the points and notes Ready acknowledged; its other words follow the history as it loads.
  const said = /\S+ open (?:points?|notes?)(?: and \S+ open notes?)? acknowledged\./;
  await expect(colophon).toContainText(said);
  const acknowledged = said.exec((await colophon.textContent())!)![0];
  // #332: an agent's question asked after Ready stays open, and Ready's acknowledged count leaves it out.
  const asked = await page.request.post(`/api/projects/${pid}/threads`, {
    headers: {'X-Kanava-Client': 'agent-cli'},
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      body: 'An agent question after Ready.',
      assigned_to: 'reviewer'
    }
  });
  expect(asked.ok(), await asked.text()).toBeTruthy();
  const question = conversation(page).locator('.conv-thread', {hasText: 'An agent question after Ready.'});
  await expect(question.locator('.conv-state')).toHaveText('Your turn', {timeout: 10000});
  await expect(question).toHaveAttribute('data-state', 'open');
  await expect(colophon).toContainText(acknowledged);
});

test('a suggestion with no recorded taker is never yours, and one with no arrival time stays open after Ready (#373)', async ({
  page
}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/final-edit/${eid}/1`, {headers})).ok()).toBeTruthy();
  const path = `/api/editions/${eid}/segments/1`;
  await page.route(
    url => url.pathname === path,
    async route => {
      if (route.request().method() !== 'GET') return route.fallback();
      const state = await (await route.fetch()).json(),
        [proposal] = state.proposals;
      const {created_at: _, ...untimed} = proposal;
      state.ready = true;
      state.ready_at = new Date().toISOString();
      state.proposals = [
        {...proposal, state: 'accepted', decided_by: null},
        {...untimed, proposal_id: 'untimed', state: 'pending'}
      ];
      await route.fulfill({json: state});
    }
  );
  await show(page);
  const untimed = conversation(page).locator('.conv-thread', {
    has: page.locator('.conv-proposal[data-proposal="untimed"]')
  });
  await expect(untimed.locator('.conv-state')).toHaveText('Your turn');
  await expect(untimed).toHaveAttribute('data-state', 'open');
  // The taken wording is settled, so History tells it, and never names you as the one who took it.
  await page.getByRole('tab', {name: /^History/}).click();
  const taken = page
    .locator('#translation-versions .history-event')
    .filter({hasText: 'suggested a final wording'});
  await expect(taken).toContainText('It was taken; who took it was not recorded.');
  await expect(taken).not.toContainText('You took it');
});

test('Check word links asks about the draft the flush saved, not the one shown before it (#374)', async ({
  page
}) => {
  const {eid} = await open(page);
  const path = `/api/editions/${eid}/segments/1`,
    box = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await box.fill('Tibetan writing.');
  await expect(row(page).locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  await page.route(
    url => url.pathname === path,
    async route => {
      if (route.request().method() !== 'GET') return route.fallback();
      const state = await (await route.fetch()).json();
      await route.fulfill({
        json: {...state, ready_draft: {status: 'needs_links', alignment_request_id: null}}
      });
    }
  );
  await show(page);
  const check = foot(page).getByRole('button', {name: 'Check word links', exact: true});
  await expect(check).toBeEnabled();
  // An edit still waiting to be saved when Check word links is pressed: the flush saves it first.
  await box.press('End');
  await box.pressSequentially(' Again');
  const proposed = page.waitForResponse(
    response =>
      response.url().endsWith(`${path}/alignment-proposals`) && response.request().method() === 'POST'
  );
  await check.click();
  const response = await proposed;
  expect(response.ok(), await response.text()).toBeTruthy();
  const saved = (await (await page.request.get(path)).json()).draft;
  expect(saved.text).toBe('Tibetan writing. Again');
  expect(response.request().postDataJSON().expected_sequence).toBe(saved.sequence);
});
