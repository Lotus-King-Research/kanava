import {test, expect, type Page, type Locator} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';
const headers = {'X-Kanava-Client': 'assignment-test'};
// The passage conversation's new thread and the project notes' composer are one composer: whom a note is for is its To choice.
const to = (root: Locator) => root.getByRole('combobox', {name: 'Send to', exact: true});
const pane = (page: Page) => page.locator('#passage-inspector .conversation');
const start = (page: Page) => pane(page).locator('.conv-start');
const notesComposer = (page: Page) =>
  page.getByRole('region', {name: 'Notes', exact: true}).locator('.thread-pane > .thread-composer');
async function annotations(page: Page) {
  await page.locator('.pair-row[data-segment="1"]').hover();
  await page
    .locator('.pair-row[data-segment="1"]')
    .getByRole('button', {name: 'Review', exact: true})
    .click();
  await expect(start(page)).toBeVisible();
}
async function open(page: Page) {
  const project = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(project.project.title));
  await annotations(page);
  return {
    pid: project.project.project_id,
    eid: await page.getByLabel('Translation edition', {exact: true}).inputValue()
  };
}
async function submit(page: Page, body: string) {
  await start(page).getByRole('textbox', {name: 'New note', exact: true}).fill(body);
  await start(page).getByRole('button', {name: 'Add note', exact: true}).click();
  const card = pane(page).locator('.conv-thread[data-status]');
  await expect(card).toHaveCount(1);
  return card;
}

test('a new note asks no one until you choose the translator, in a passage and in the project notes alike', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  const choice = to(start(page));
  await start(page).getByRole('textbox', {name: 'New note', exact: true}).focus();
  await expect(choice).toHaveValue('reviewer');
  await expect(choice.locator('option:checked')).toHaveText('No one');
  await choice.selectOption('translator');
  await expect(start(page).getByRole('button', {name: 'Add note', exact: true})).toBeVisible();
  await expect(
    start(page).getByText('The translator replies here, and any change it makes is saved as a draft.', {
      exact: true
    })
  ).toBeVisible();
  // The choice is kept on this device with the unsent note.
  await page.reload();
  await annotations(page);
  await expect(choice).toHaveValue('translator');
  await choice.selectOption('reviewer');
  const card = await submit(page, 'A note for review.');
  await expect(card).toHaveAttribute('data-assigned', 'reviewer');
  const data = await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();
  expect(data.entries[0].task).toBeNull();
  // After sending, the next note asks no one again.
  await choice.selectOption('translator');
  await start(page).getByRole('textbox', {name: 'New note', exact: true}).fill('For the translator.');
  await start(page).getByRole('button', {name: 'Add note', exact: true}).click();
  await expect(pane(page).locator('.conv-thread[data-status]')).toHaveCount(2);
  await expect(choice).toHaveValue('reviewer');
  // The project notes' composer is the same one, with the same default.
  await menuCommand(page, 'Notes');
  const notes = to(notesComposer(page));
  await notesComposer(page).getByRole('textbox', {name: 'New note', exact: true}).focus();
  await expect(notes).toHaveValue('reviewer');
  await expect(notesComposer(page).getByRole('textbox', {name: 'New note', exact: true})).toHaveAttribute(
    'placeholder',
    'New note on the whole project…'
  );
  await notes.selectOption('translator');
  await expect(notesComposer(page).getByText('The translator replies here.', {exact: true})).toBeVisible();
  // Withdraw the translator work this test queued, so no later test's fixture run picks it up.
  const queued = (
    await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json()
  ).entries.find((n: any) => n.body === 'For the translator.');
  expect(
    (
      await page.request.patch(`/api/projects/${pid}/threads/${queued.annotation_id}`, {
        headers,
        data: {
          operation_id: crypto.randomUUID(),
          edition_id: eid,
          expected_revision: queued.entity_version,
          assigned_to: 'reviewer'
        }
      })
    ).ok()
  ).toBeTruthy();
});

test('saved assignments change without editing the post, and Unassign cancels pending translator work', async ({
  page
}) => {
  const {pid, eid} = await open(page);
  const card = await submit(page, 'Assignment may change without editing this post.');
  const ask = card.getByRole('button', {name: 'Ask the translator', exact: true}),
    more = card.getByRole('button', {name: 'More', exact: true});
  await expect(ask).toHaveAttribute('aria-pressed', 'false');
  await more.click();
  await card.getByRole('button', {name: 'Unassign', exact: true}).click();
  await expect(card).toHaveAttribute('data-assigned', 'unassigned');
  await ask.click();
  await expect(card).toHaveAttribute('data-assigned', 'translator');
  await expect(ask).toHaveAttribute('aria-pressed', 'true');
  await expect(card.locator('.conv-state')).toHaveText('Translator writing…');
  await card.getByRole('button', {name: 'Unassign', exact: true}).click();
  await expect(card).toHaveAttribute('data-assigned', 'unassigned');
  await expect(ask).toHaveAttribute('aria-pressed', 'false');
  const data = await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();
  expect(data.entries[0].task.state).toBe('cancelled');
  expect(data.entries[0].state).toBe('open');
  await card.getByRole('button', {name: 'Note history', exact: true}).click();
  const history = page.getByRole('dialog', {name: 'Note history', exact: true});
  await expect(history.locator('.thread-card')).toHaveCount(4);
  await expect(history.locator('.thread-card').first()).toContainText('Unassigned');
  await history.getByRole('button', {name: 'Close', exact: true}).click();
  await page.reload();
  await annotations(page);
  await expect(pane(page).locator('.conv-thread[data-status]')).toHaveAttribute(
    'data-assigned',
    'unassigned'
  );
});

test('asking the translator queues once and keyboard withdrawal survives comments', async ({page}) => {
  const {pid, eid} = await open(page);
  await start(page).getByRole('textbox', {name: 'New note', exact: true}).focus();
  await to(start(page)).selectOption('translator');
  const card = await submit(page, 'Ask the translator about this passage.');
  await expect(card).toHaveAttribute('data-assigned', 'translator');
  const ask = card.getByRole('button', {name: 'Ask the translator', exact: true});
  await ask.focus();
  await ask.press('Space');
  await expect(card).toHaveAttribute('data-assigned', 'reviewer');
  await card
    .getByRole('textbox', {name: 'Reply to this note', exact: true})
    .fill('This comment does not assign anyone.');
  await card.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(card.locator('.conv-message')).toHaveCount(2);
  await expect(card).toHaveAttribute('data-assigned', 'reviewer');
  const data = await (await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}`)).json();
  expect(data.entries[0].task.state).toBe('cancelled');
  expect(data.entries[0].assigned_to).toBe('reviewer');
  expect(data.entries[0].actor).toBe('local-user');
});
