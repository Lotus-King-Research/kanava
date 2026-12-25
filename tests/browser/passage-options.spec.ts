import {test, expect, type Page} from '@playwright/test';
import {chooseProject} from './navigation_helpers';

// Options, the passage inspector's first tab: the complete wordings the translator and the reviewer offer for a
// passage, one card each. Resting on a card shows it in the passage; choosing one makes it the working draft, which
// undo steps back from; besides the cards the tab holds only Mark Ready. Fixtures are synthetic; nothing calls a model.
const headers = {'X-Kanava-Client': 'passage-options'};
async function open(page: Page) {
  const p = await (await page.request.post('/__test/options/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return {eid: await page.getByLabel('Translation edition', {exact: true}).inputValue()};
}
const row = (page: Page, id = 1) => page.locator(`.pair-row[data-segment="${id}"]`);
const target = (page: Page, id = 1) =>
  page.getByRole('textbox', {name: `Translation passage ${id}`, exact: true});
const wordings = (page: Page) => page.getByRole('radiogroup', {name: 'Wordings', exact: true});
const wordingNamed = (page: Page, name: string) => wordings(page).getByRole('radio', {name, exact: true});
const foot = (page: Page) => page.locator('#passage-inspector .inspector-footer');
async function showOptions(page: Page, id = 1) {
  await row(page, id).hover();
  await row(page, id).locator('.ready-action').click();
  await expect(page.getByRole('tab', {name: /^Options/})).toHaveAttribute('aria-selected', 'true');
}

test('the inspector opens on Options: one card per wording, shown in the passage while pointed at, Mark Ready below', async ({
  page
}) => {
  await open(page);
  await showOptions(page);
  // The tabs: Options first, counting the other wordings; the reviewer's repeat of the translator's is not added.
  await expect(page.getByRole('tablist', {name: 'Passage inspector'}).getByRole('tab')).toHaveText([
    /^Options/,
    /^Review/,
    /^Words/,
    /^History/
  ]);
  await expect(page.getByRole('tab', {name: /^Options/}).locator('.tab-count')).toHaveText('3');
  await expect(wordings(page).getByRole('radio')).toHaveText([
    'Tibetan text.',
    'Tibetan script.',
    'The Tibetan letters.',
    'Tibetan writing.'
  ]);
  await expect(wordingNamed(page, 'Tibetan text.')).toHaveAttribute('aria-checked', 'true');
  const cards = page.locator('#passage-inspector .option-card');
  await expect(cards.locator('.option-source')).toHaveText([
    'As it stands',
    'Translator · AI',
    'Translator · AI',
    'Reviewer · AI'
  ]);
  // The words a wording changes are marked.
  await expect(cards.nth(2).locator('.option-differs')).toHaveText(['The', 'letters.']);
  await expect(cards.nth(3).locator('.option-differs')).toHaveText(['writing.']);
  // Only Mark Ready is in the foot.
  await expect(foot(page).getByRole('button', {name: 'Mark Ready', exact: true})).toBeVisible();
  await expect(foot(page).locator('.inspector-standing')).toBeHidden();
  await expect(foot(page).locator('.inspector-sentence')).toBeHidden();
  await expect(foot(page).getByRole('button', {name: /revise|round/})).toBeHidden();

  // Resting on a card shows its wording in the passage, its changes marked, and unfolds why it is offered.
  await cards.nth(2).hover();
  const preview = row(page).locator('.option-preview');
  await expect(preview).toHaveText('The Tibetan letters.');
  await expect(preview.locator('.option-preview-changed')).toHaveText(['The', 'letters.']);
  await expect(target(page)).toHaveText('Tibetan text.');
  await expect(cards.nth(2).locator('.option-reason')).toHaveText([
    'Retained source uncertainty from the initial translation fixture.',
    'Whether the word names the script or the language.'
  ]);
  await cards.nth(3).hover();
  await expect(preview).toHaveText('Tibetan writing.');
  // Leaving the cards shows the passage as it is again.
  await row(page).locator('.source-text').hover();
  await expect(row(page).locator('.option-preview')).toHaveCount(0);
  await expect(target(page)).toBeVisible();
  await expect(target(page)).toHaveText('Tibetan text.');
});

test('the note tool opens the inspector on Options, and closes it from there or from Review', async ({
  page
}) => {
  await open(page);
  const inspector = page.locator('#passage-inspector'),
    note = row(page).getByRole('button', {name: 'Options', exact: true}),
    options = inspector.getByRole('tab', {name: /^Options/}),
    review = inspector.getByRole('tab', {name: /^Review/});
  await row(page).hover();
  await note.click();
  await expect(options).toHaveAttribute('aria-selected', 'true');
  await expect(wordings(page)).toBeVisible();
  await expect(note).toHaveAttribute('aria-pressed', 'true');
  await row(page).hover();
  await note.click();
  await expect(inspector).toBeHidden();
  await expect(note).toHaveAttribute('aria-pressed', 'false');
  // Review has no tool of its own: the note tool stands for it too, and the next opening is on Options again.
  await note.click();
  await review.click();
  await expect(inspector.locator('.conversation')).toBeVisible();
  await expect(note).toHaveAttribute('aria-pressed', 'true');
  await row(page).hover();
  await note.click();
  await expect(inspector).toBeHidden();
  await note.click();
  await expect(options).toHaveAttribute('aria-selected', 'true');
  // Another passage's note tool opens Options there, from Review here.
  await review.click();
  await expect(review).toHaveAttribute('aria-selected', 'true');
  await row(page, 2).hover();
  await row(page, 2).getByRole('button', {name: 'Options', exact: true}).click();
  await expect(inspector.locator('.inspector-header .pane-title')).toHaveText('Passage 2');
  await expect(options).toHaveAttribute('aria-selected', 'true');
  await expect(row(page, 2).locator('.ready-action')).toHaveAttribute('data-tooltip', 'Not Ready · Options');
});

test('choosing a wording makes it the working draft, undo steps back, and the keyboard chooses too', async ({
  page
}) => {
  const {eid} = await open(page);
  await showOptions(page);
  await wordingNamed(page, 'Tibetan writing.').click();
  await expect(target(page)).toHaveText('Tibetan writing.');
  await expect(wordingNamed(page, 'Tibetan writing.')).toHaveAttribute('aria-checked', 'true');
  await expect(wordingNamed(page, 'Tibetan text.')).toHaveAttribute('aria-checked', 'false');
  const state = await (await page.request.get(`/api/editions/${eid}/segments/1`)).json();
  expect([state.draft.text, state.draft.origin, state.head.target_text]).toEqual([
    'Tibetan writing.',
    'accepted_suggestion',
    'Tibetan text.'
  ]);
  // A chosen wording is a draft like any other edit: Mark Ready accepts it as it stands.
  await expect(foot(page).getByRole('button', {name: 'Mark Ready', exact: true})).toBeEnabled();
  // A card the pointer chose shows nothing more once the pointer leaves the cards.
  await page.locator('#passage-inspector .option-card').nth(1).hover();
  await expect(row(page).locator('.option-preview')).toHaveText('Tibetan script.');
  await row(page).locator('.source-text').hover();
  await expect(row(page).locator('.option-preview')).toHaveCount(0);
  // The options stay with the accepted wording, so another can be taken in turn, and the wording as it stands again.
  await wordingNamed(page, 'Tibetan script.').click();
  await expect(target(page)).toHaveText('Tibetan script.');
  // A choice is an edit like any other: undo steps back to the wording before it.
  await target(page).click();
  await target(page).press('ControlOrMeta+z');
  await expect(target(page)).toHaveText('Tibetan writing.');
  await expect(wordingNamed(page, 'Tibetan writing.')).toHaveAttribute('aria-checked', 'true');
  // Arrows move between the cards and show each in the passage; Space chooses.
  await wordingNamed(page, 'Tibetan writing.').focus();
  await page.keyboard.press('Home');
  await expect(wordingNamed(page, 'Tibetan text.')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(wordingNamed(page, 'Tibetan script.')).toBeFocused();
  await expect(row(page).locator('.option-preview')).toHaveText('Tibetan script.');
  await page.keyboard.press('ArrowUp');
  await expect(row(page).locator('.option-preview')).toHaveText('Tibetan text.');
  await page.keyboard.press('Space');
  await expect(target(page)).toHaveText('Tibetan text.');
  await expect(wordingNamed(page, 'Tibetan text.')).toHaveAttribute('aria-checked', 'true');
  await expect(row(page).locator('.option-preview')).toHaveCount(0);
  // Its number chooses a card from the keyboard.
  await page.keyboard.press('3');
  await expect(target(page)).toHaveText('The Tibetan letters.');
});

test('typing a wording of your own shows it as your draft, and a passage with no options says so', async ({
  page
}) => {
  await open(page);
  await showOptions(page);
  await target(page).fill('Tibetan characters.');
  await expect(row(page).locator('.save-status')).toHaveAttribute('data-activity', 'saved');
  const draft = wordings(page).getByRole('radio', {name: 'Tibetan characters.', exact: true});
  await expect(draft).toHaveAttribute('aria-checked', 'true');
  await expect(page.locator('#passage-inspector .option-card[data-by=draft] .option-source')).toHaveText(
    'Your draft'
  );
  // The other tabs are where they were.
  await page.getByRole('tab', {name: /^Review/}).click();
  await expect(page.locator('#passage-inspector .conversation')).toBeVisible();
  await page.getByRole('tab', {name: /^Options/}).click();
  await expect(draft).toHaveAttribute('aria-checked', 'true');
  // O opens Options from a passage; one with nothing offered says so.
  await target(page, 2).click();
  await page.keyboard.press('Escape');
  await expect(row(page, 2)).toBeFocused();
  await page.keyboard.press('o');
  await expect(page.locator('#passage-inspector .passage-options')).toHaveText(
    'No other wording is offered for this passage.'
  );
  await expect(page.getByRole('tab', {name: /^Options/}).locator('.tab-count')).toHaveText('');
});
