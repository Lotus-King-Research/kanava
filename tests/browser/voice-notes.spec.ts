import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// Voice notes: a person records on a passage, another listens. Chromium's fake microphone plays a tone, so the
// recording is real audio; nothing transcribes it, and the translator is never offered a recording.
test.use({
  launchOptions: {args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream']},
  permissions: ['microphone']
});
const headers = {'X-Kanava-Client': 'voice-notes'};
const conversation = (page: Page) => page.locator('#passage-inspector .conversation');
const start = (page: Page) => conversation(page).locator('.conv-start');
const thread = (page: Page, text: string | RegExp) =>
  conversation(page).locator('.conv-thread').filter({hasText: text});
async function open(page: Page) {
  const p = await (await page.request.post('/__test/pairs/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const eid = await page.getByLabel('Translation edition', {exact: true}).inputValue();
  return {pid: p.project.project_id as string, eid};
}
async function show(page: Page) {
  const row = page.locator('.pair-row[data-segment="1"]');
  await row.hover();
  await row.getByRole('button', {name: 'Review', exact: true}).click();
  await expect(conversation(page)).toBeVisible();
}
/** After a reload the inspector comes back on the tab it was on. */
async function reopened(page: Page) {
  await page.reload();
  await expect(page.locator('.pair-row[data-segment="1"]')).toBeVisible();
  await expect(conversation(page)).toBeVisible();
}
async function record(page: Page, field: ReturnType<Page['locator']>, ms = 1500) {
  await field.getByRole('button', {name: 'Record a voice note', exact: true}).click();
  const stop = field.getByRole('button', {name: 'Stop recording', exact: true});
  await expect(stop).toBeFocused();
  await page.waitForTimeout(ms);
  await stop.click();
  await expect(field.getByRole('button', {name: /^Play your recording/})).toBeVisible();
}

test('a voice note is recorded, kept through a reload, sent to no one and listened to', async ({page}) => {
  const {pid, eid} = await open(page);
  await show(page);
  const field = start(page);
  // Esc lets the microphone go without keeping anything.
  await field.getByRole('button', {name: 'Record a voice note', exact: true}).click();
  await expect(field.getByRole('button', {name: 'Stop recording', exact: true})).toBeFocused();
  await expect(field.getByText('Up to 5:00')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(field.getByRole('button', {name: 'Stop recording', exact: true})).toHaveCount(0);
  await expect(field.getByRole('button', {name: 'Record a voice note', exact: true})).toBeVisible();

  await record(page, field);
  // The translator can't listen, so it isn't offered under To while a recording is held.
  const to = field.getByRole('combobox', {name: 'Send to', exact: true});
  await expect(to).toHaveValue('reviewer');
  await expect(to.locator('option[value=translator]')).toHaveAttribute('disabled', '');
  await expect(field.getByText(/Voice notes are for people/)).toBeVisible();
  await expect(field.getByText('Recording kept on this device until you send it.')).toBeVisible();
  await reopened(page);
  await expect(start(page).getByText('Recovered unsent recording')).toBeVisible();
  await start(page)
    .getByRole('textbox', {name: 'New note', exact: true})
    .fill('Listen to the commentary’s reading.');
  await start(page).getByRole('button', {name: 'Add note', exact: true}).click();

  const posted = thread(page, 'Listen to the commentary’s reading.');
  await expect(posted.getByRole('button', {name: /^Play voice note/})).toBeVisible();
  // A thread with a voice note stays with people.
  await expect(posted.getByRole('button', {name: 'Ask the translator', exact: true})).toHaveCount(0);
  const page1 = await (
    await page.request.get(`/api/projects/${pid}/threads?edition_id=${eid}&scope=pair&segment_id=1`)
  ).json();
  const note = page1.entries.find(
    (entry: {body: string}) => entry.body === 'Listen to the commentary’s reading.'
  );
  expect(note.voice.ref).toMatch(/^[0-9a-f]{64}$/);
  expect(note.voice.duration_ms).toBeGreaterThan(1000);
  expect(note.voice.peaks.length).toBeGreaterThan(0);
  const audio = await page.request.get(`/api/projects/${pid}/threads/${note.annotation_id}/voice`);
  expect(audio.status()).toBe(200);
  expect(audio.headers()['content-type']).toMatch(/^audio\/(mp4|webm|ogg)/);
  expect((await audio.body()).length).toBeGreaterThan(100);
  // Sent: the recording is no longer kept on this device.
  await reopened(page);
  await expect(start(page).getByRole('button', {name: /^Play your recording/})).toHaveCount(0);

  // A reply in voice alone.
  const reply = thread(page, 'Listen to the commentary’s reading.').locator('.thread-composer');
  await record(page, reply, 1200);
  await reply.getByRole('button', {name: 'Reply', exact: true}).click();
  await expect(
    thread(page, 'Listen to the commentary’s reading.').getByRole('button', {name: /^Play voice note/})
  ).toHaveCount(2);

  // Listening: one clip at a time, the time played, and the speed.
  const player = thread(page, 'Listen to the commentary’s reading.')
    .getByRole('group', {name: /^Voice note,/})
    .first();
  await player.getByRole('button', {name: /^Play voice note/}).click();
  await expect(player).toHaveAttribute('data-playing', '');
  await expect(player.locator('.voice-time')).toHaveText(/^0:0\d \/ 0:0\d$/);
  await player.getByRole('button', {name: /^Playback speed/}).click();
  await expect(player.getByRole('button', {name: /^Playback speed/})).toHaveText('1.5×');
});

test('a note with the translator offers no microphone in its reply', async ({page}) => {
  const {pid, eid} = await open(page);
  const response = await page.request.post(`/api/projects/${pid}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: eid,
      segment_id: 1,
      body: 'Please tighten this wording.',
      assigned_to: 'translator'
    }
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  await show(page);
  const asked = thread(page, 'Please tighten this wording.');
  await expect(asked.getByRole('textbox', {name: 'Reply to this note', exact: true})).toBeVisible();
  await expect(asked.getByRole('button', {name: 'Record a voice note', exact: true})).toBeHidden();
  await expect(start(page).getByRole('button', {name: 'Record a voice note', exact: true})).toBeVisible();
});
