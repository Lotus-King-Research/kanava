import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// The passage conversation: the Review tab tells a passage's review rounds, the editor's final pass and its notes as
// threads, and the inspector's foot says what is open and whose turn it is. Fixtures are synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'passage-conversation'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/'); await chooseProject(page, new RegExp(p.project.title));
  return {pid: p.project.project_id as string, eid: await page.getByLabel('Translation edition', {exact: true}).inputValue()};
}
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
const foot = (page: Page) => page.locator('#passage-inspector .inspector-footer');
async function show(page: Page, id = 1) {
  await row(page, id).hover(); await row(page, id).getByRole('button', {name: 'Annotations', exact: true}).click(); await expect(conversation(page)).toBeVisible();
}
async function note(page: Page, pid: string, eid: string, body: string, assigned_to = 'reviewer') {
  const response = await page.request.post(`/api/projects/${pid}/threads`, {headers, data: {operation_id: crypto.randomUUID(), note_id: crypto.randomUUID(),
    edition_id: eid, segment_id: 1, body, assigned_to}});
  expect(response.ok(), await response.text()).toBeTruthy(); return response.json();
}

test('a review round is told as one thread: the finding, the revision and the next review', async ({page}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  const path = `/api/editions/${eid}/segments/1`, state = await (await page.request.get(path)).json();
  const saved = await page.request.put(`${path}/draft`, {headers, data: {client_id: 'conversation-fixture', operation_id: crypto.randomUUID(),
    expected_sequence: state.draft?.sequence ?? 0, expected_parent_revision: state.head.revision, text: 'Written text.',
    source_token_snapshot_id: state.head.source_token_snapshot_id, alignment: state.head.alignment, marks: []}});
  expect(saved.ok(), await saved.text()).toBeTruthy();
  const committed = await page.request.post(`${path}/commit`, {headers, data: {operation_id: crypto.randomUUID(), expected_sequence: (await saved.json()).sequence,
    expected_parent_revision: state.head.revision, reason: 'Conversation round fixture'}});
  expect(committed.ok(), await committed.text()).toBeTruthy();
  expect((await page.request.post(`/__test/review/${eid}/1?outcome=pass`, {headers})).ok()).toBeTruthy();
  await page.reload(); await show(page);
  await expect(conversation(page).locator('.conv-overview')).toContainText('the reviewer reviewed it in two rounds');
  await expect(conversation(page).locator('.conv-overview')).toContainText('The latest review passed.');
  const round = conversation(page).locator('.conv-thread[data-state=done]').filter({hasText: 'Round one'});
  await expect(round.locator('.conv-state')).toHaveText('You changed it');
  await round.locator('.conv-thread-line').click();
  const messages = round.locator('.conv-message'); await expect(messages).toHaveCount(3);
  await expect(messages.nth(0)).toContainText('asked for changes'); await expect(messages.nth(0)).toContainText('round one');
  await expect(messages.nth(0)).toContainText('Review the proposed wording in this retained fixture.');
  await expect(messages.nth(1).locator('del')).toHaveText('Tibetan'); await expect(messages.nth(1).locator('ins')).toHaveText('Written');
  await expect(messages.nth(2)).toContainText('passed it'); await expect(messages.nth(2)).toContainText('round two');
  await expect(foot(page).locator('.inspector-standing')).toHaveText('Ready for your review');
  await expect(foot(page).locator('.inspector-sentence')).toHaveText('Nothing is open.');
});

test('the editor’s final pass arrives as a question and a wording, each its own thread', async ({page}) => {
  const {eid} = await open(page);
  expect((await page.request.post(`/__test/final-edit/${eid}/1`, {headers})).ok()).toBeTruthy();
  await show(page);
  const query = conversation(page).locator('.conv-thread').filter({hasText: 'Keep the language name'});
  await expect(query.locator('.conv-anchor')).toHaveText('“Tibetan”');
  await expect(query.locator('.conv-message-head').first()).toContainText('Editor'); await expect(query.locator('.conv-message-head').first()).toContainText('asks before the final pass');
  await expect(query.locator('.conv-state')).toHaveText('Your turn');
  const wording = conversation(page).locator('.conv-thread').filter({hasText: 'Let the line land on its noun.'});
  await expect(wording.locator('.conv-message-head')).toContainText('suggests a final wording');
  await expect(wording.locator('.conv-proposal-label')).toHaveText('The editor’s wording');
  await expect(conversation(page).locator('.conv-overview')).toContainText('The editor suggests a final wording.');
  await wording.getByRole('button', {name: 'Use this wording', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Translation passage 1', exact: true})).toHaveText('Tibetan, plainly said.');
  await expect(conversation(page).locator('.conv-thread[data-state=done]').filter({hasText: 'The editor’s final pass'}).locator('.conv-state')).toHaveText('Wording taken');
  // Answering the editor is a reply; resolving the question settles it.
  await query.getByRole('textbox', {name: 'Reply in this thread', exact: true}).fill('Keep the name; it is the established term.');
  await query.getByRole('button', {name: 'Reply', exact: true}).click(); await expect(query.locator('.conv-message')).toHaveCount(2);
  await query.getByRole('button', {name: 'Resolve', exact: true}).click(); await expect(query).toHaveAttribute('data-status', 'completed');
});

test('the foot names what is open by whose turn it is, and Ready acknowledges it', async ({page}) => {
  const {pid, eid} = await open(page);
  expect((await page.request.post(`/__test/review/${eid}/1`, {headers})).ok()).toBeTruthy();
  const asked = await note(page, pid, eid, 'Ask about the verb.', 'translator'); await note(page, pid, eid, 'A note to come back to.');
  await show(page);
  await expect(foot(page).locator('.inspector-standing')).toHaveText('The translator is writing a reply');
  await expect(foot(page).locator('.inspector-sentence')).toHaveText('One thread is yours to settle, one waits for the translator, and one is open. Ready acknowledges them.');
  await expect(page.getByRole('tab', {name: /^Review/})).toHaveText('Review3');
  await foot(page).getByRole('button', {name: 'Mark Ready', exact: true}).click();
  await expect(row(page)).toHaveAttribute('data-ready', 'true'); await expect(foot(page).locator('.inspector-standing')).toHaveText('Ready');
  await expect(conversation(page).locator('.conv-colophon')).toContainText('You marked it Ready.');
  await expect(conversation(page).locator('.conv-thread[data-state=open] .conv-state').first()).toHaveText('Acknowledged at Ready');
  // Withdraw the queued translator work, so no later test's fixture run picks it up.
  const current = (await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()).entries.find((n: any) => n.annotation_id === asked.annotation_id);
  expect((await page.request.patch(`/api/projects/${pid}/threads/${asked.annotation_id}`, {headers, data: {operation_id: crypto.randomUUID(), edition_id: eid,
    expected_revision: current.entity_version, assigned_to: 'reviewer'}})).ok()).toBeTruthy();
});

test('what arrived since you last looked is marked, and your own words never are', async ({page}) => {
  const {pid, eid} = await open(page);
  const asked = await note(page, pid, eid, 'Please tighten this line.', 'translator');
  await show(page); await expect(conversation(page).locator('.conv-new')).toHaveCount(0);
  await row(page).hover(); await row(page).getByRole('button', {name: 'Annotations', exact: true}).click(); await expect(page.locator('.inspector')).toBeHidden();
  // The fixture worker takes the oldest queued job first, so run it until this thread's answer arrives.
  await expect.poll(async () => {
    await page.request.post('/__test/annotations/run', {headers});
    return (await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()).entries.find((n: any) => n.annotation_id === asked.annotation_id).state;
  }, {timeout: 20000}).toBe('completed');
  await show(page);
  const card = conversation(page).locator('.conv-thread[data-status=completed]'); await card.locator('.conv-thread-line').click();
  await expect(card.locator('.conv-new')).toHaveCount(1); await expect(card.locator('.conv-new + .conv-message')).toContainText('Translator');
});
