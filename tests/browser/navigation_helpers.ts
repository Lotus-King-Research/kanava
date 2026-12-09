import {expect, type Locator, type Page} from '@playwright/test';

/** The text is on screen: the editor or the Reader has mounted its passages, or source editing is open. */
export async function textReady(page: Page, timeout = 15000) {
  await expect
    .poll(
      async () =>
        (await page.locator('.source-edit-workspace').isVisible()) ||
        (await page.locator('.text-scroll[data-mounted="true"]').count()) > 0,
      {timeout}
    )
    .toBe(true);
}
export async function chooseProject(page: Page, name: string | RegExp, timeout = 5000) {
  const search = page.getByRole('searchbox', {name: 'Search projects', exact: true});
  // The bar's title opens the Library; on the Library screen its search is already there. Whichever shows first decides.
  const title = page.locator('.bar-title');
  await expect(search.or(title).first()).toBeVisible();
  if (!(await search.isVisible())) await title.click();
  await expect(search).toBeVisible();
  const query = typeof name === 'string' ? name : name.source.replace(/\\(.)/g, '$1').replace(/^\^|\$$/g, '');
  await search.fill(query);
  const choice = page
    .locator('.library-texts')
    .getByRole('button', {name, exact: typeof name === 'string'})
    .and(page.locator('.project-link'));
  await expect(choice).toBeVisible();
  await expect(page.locator('.library-browser[aria-busy="true"]')).toHaveCount(0);
  const id = await choice.getAttribute('data-project');
  await choice.click();
  await expect(page.locator('#app')).toHaveAttribute('data-project', id!);
  await expect(page.locator('.fullscreen-view[data-view=library]')).toHaveCount(0, {timeout});
  await textReady(page);
}
/** Goes to a passage as a translator does, with ⌘P and its number; source editing keeps its own go-to field. */
export async function goToPassage(page: Page, id: number) {
  // After a reload the text must be there before ⌘P can offer its passages.
  await textReady(page);
  if (await page.locator('.source-edit-workspace').isVisible()) {
    await page.getByLabel('Go to passage', {exact: true}).fill(String(id));
    await page.getByRole('button', {name: 'Go', exact: true}).click();
    return;
  }
  await page.keyboard.press('ControlOrMeta+p');
  const field = page.getByRole('combobox', {name: 'Search', exact: true});
  await expect(field).toBeFocused();
  await field.fill(String(id));
  await expect(page.getByRole('option', {name: new RegExp(`^Passage ${id}\\b`)})).toBeVisible();
  await field.press('Enter');
  await expect(field).toHaveCount(0);
  await expect(page.locator(`.text-scroll [data-segment="${id}"]`).first()).toBeVisible();
}
/** The outline rail, open: a column where there is room, otherwise the strip opened over the text. */
export async function showRail(page: Page) {
  const rail = page.getByRole('complementary', {name: 'Contents', exact: true});
  await expect(rail).toBeVisible();
  const toggle = rail.getByRole('button', {name: 'Contents', exact: true});
  if ((await toggle.isVisible()) && (await toggle.getAttribute('aria-expanded')) !== 'true')
    await toggle.click();
  await expect(rail.locator('.rail-legend')).toBeVisible();
  return rail;
}
export async function menuCommand(page: Page, name: string) {
  const toggle = page.getByRole('button', {name: 'Application menu', exact: true});
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  const menu = page.getByRole('menu', {name: 'Application menu', exact: true});
  // Places and commands are menu items; Read's options, Focus mode and the theme are checkable items.
  await menu
    .getByRole('menuitem', {name, exact: true})
    .or(menu.getByRole('menuitemradio', {name, exact: true}))
    .or(menu.getByRole('menuitemcheckbox', {name, exact: true}))
    .click();
  await expect(menu).toBeHidden();
}
/** One of Read's options, from the Reading control in the bar: a reading layout or Show review state (coherence
 * review W8, out of the menu). */
export async function readingCommand(page: Page, name: string) {
  await page.getByRole('button', {name: 'Reading layout', exact: true}).click();
  await page
    .getByRole('menuitemradio', {name, exact: true})
    .or(page.getByRole('menuitemcheckbox', {name, exact: true}))
    .click();
}
/** New project, started one of its three ways: from the Library's New project when it is on screen, otherwise from the menu.
 * Returns the dialog. */
export async function newProject(
  page: Page,
  way: 'Tibetan text' | 'Golden Edition' | 'Completed work' = 'Tibetan text'
) {
  const create = page.getByRole('button', {name: 'New project', exact: true}).first();
  // The Library has its own button; with a project open, the menu has the command. Wait until the app shows which.
  await expect(create.or(page.locator('#app[data-project]:not([data-project=""])')).first()).toBeVisible();
  if (await create.isVisible()) await create.click();
  else await menuCommand(page, 'New project…');
  const modal = page.getByRole('dialog', {name: 'New project', exact: true});
  await expect(modal).toBeVisible();
  const choice = modal
    .getByRole('group', {name: 'Start from', exact: true})
    .getByRole('button', {name: way, exact: true});
  if ((await choice.getAttribute('aria-pressed')) !== 'true') await choice.click();
  await expect(choice).toHaveAttribute('aria-pressed', 'true');
  return modal;
}
/** A new note's full details, for a research reference or Pedurma apparatus, from the composer in Notes. Returns the dialog. */
export async function newNoteDetails(
  page: Page,
  kind: 'Research reference' | 'Pedurma apparatus' = 'Research reference'
) {
  await menuCommand(page, 'Notes');
  const notes = page.getByRole('region', {name: 'Notes', exact: true});
  await expect(notes).toBeVisible();
  // The composer opens as you write in it; its + Reference and + Apparatus go on to the note's details (weak spots T11).
  await notes.getByRole('textbox', {name: 'New note', exact: true}).click();
  await notes
    .getByRole('button', {
      name: kind === 'Research reference' ? 'Add a research reference' : 'Add a Pedurma apparatus',
      exact: true
    })
    .click();
  const modal = page.getByRole('dialog', {name: 'New note', exact: true});
  await expect(modal).toBeVisible();
  return modal;
}
/** Settings, open at one of its sections; returns the Settings place. Project sections (General, Access, Processing,
 * Sources, Editions) show the open project; Library and Personal sections apply beyond it. */
export async function openSettings(page: Page, section: string) {
  await menuCommand(page, 'Settings');
  const settings = page.getByRole('region', {name: 'Settings', exact: true});
  await expect(settings).toBeVisible();
  await settings
    .getByRole('navigation', {name: 'Settings sections', exact: true})
    .getByRole('button', {name: section, exact: true})
    .click();
  await expect(settings.getByRole('region', {name: section, exact: true})).toBeVisible();
  return settings;
}
/** Another section of the open Settings place. */
export async function settingsSection(settings: Locator, name: string) {
  await settings
    .getByRole('navigation', {name: 'Settings sections', exact: true})
    .getByRole('button', {name, exact: true})
    .click();
  await expect(settings.getByRole('region', {name, exact: true}).first()).toBeVisible();
}
/** Project settings: Settings at one of the open project's sections, from the menu's Project settings. Returns the Settings place. */
export async function openProjectSettings(page: Page, section = 'General') {
  await menuCommand(page, 'Project settings');
  const settings = page.getByRole('region', {name: 'Settings', exact: true});
  await expect(settings).toBeVisible();
  if (section !== 'General')
    await settings
      .getByRole('navigation', {name: 'Settings sections', exact: true})
      .getByRole('button', {name: section, exact: true})
      .click();
  await expect(settings.getByRole('region', {name: section, exact: true})).toBeVisible();
  await expect(settings.locator('.project-settings')).toBeVisible();
  return settings;
}

/** The Glossary's Advanced, open: each collection action once, Collection settings, and Shared collections for this project. */
export async function glossaryAdvanced(page: Page) {
  const advanced = page.locator('.glossary-pane').getByRole('button', {name: 'Advanced', exact: true});
  await expect(advanced).toBeVisible();
  if ((await advanced.getAttribute('aria-expanded')) !== 'true') await advanced.click();
  await expect(advanced).toHaveAttribute('aria-expanded', 'true');
}
/** Collection settings of the collection the Glossary shows: its name, scope and state, its terms, and their draft. */
export async function collectionSettings(page: Page, timeout = 5000) {
  await glossaryAdvanced(page);
  const settings = page.locator('.glossary-settings');
  await expect(settings).toBeVisible();
  if ((await settings.getAttribute('open')) === null) await settings.locator(':scope > summary').click();
  await expect(settings.locator('.policy-editor')).toBeVisible({timeout});
}
/** All term fields, in Collection settings: every field of each term, aliases and references among them. */
export async function glossaryTerms(page: Page, timeout = 5000) {
  await collectionSettings(page, timeout);
  const terms = page.locator('.glossary-term-fields');
  await expect(terms).toBeVisible({timeout});
  if ((await terms.getAttribute('open')) === null) await terms.locator(':scope > summary').click();
}
/** Guidelines with its Advanced open: the collection's management, history and recovery, and settings (coherence
 * review A4, Guidelines in the Glossary's frame). Returns the Guidelines place. */
export async function openGuidelines(page: Page) {
  await menuCommand(page, 'Guidelines');
  const place = page.getByRole('region', {name: 'Guidelines', exact: true});
  // The collection is drawn first: one not applied yet opens Advanced by itself, which a click here would close.
  await expect(place.getByRole('textbox', {name: 'Style and voice', exact: true})).toBeVisible();
  const advanced = place.getByRole('button', {name: 'Advanced', exact: true});
  if ((await advanced.getAttribute('aria-expanded')) !== 'true') await advanced.click();
  await expect(advanced).toHaveAttribute('aria-expanded', 'true');
  return place;
}

/** Counts, per path, the JSON answers the page has read, so a test can wait until an answer released late has been taken
 * in, not for a fixed time (#271). Call it before the page loads. */
export async function countAnswers(page: Page) {
  await page.addInitScript(() => {
    const read = Response.prototype.json,
      counts: Record<string, number> = {};
    (window as unknown as {kanavaAnswers: Record<string, number>}).kanavaAnswers = counts;
    Response.prototype.json = function (this: Response) {
      const path = new URL(this.url).pathname;
      return read.call(this).finally(() => {
        counts[path] = (counts[path] ?? 0) + 1;
      });
    };
  });
}
/** How many JSON answers from `path` the page has read so far. */
export function answersRead(page: Page, path: string) {
  return page.evaluate(
    path => (window as unknown as {kanavaAnswers?: Record<string, number>}).kanavaAnswers?.[path] ?? 0,
    path
  );
}
/** Resolves once the page has read `count` JSON answers from `path` and run everything they set off before its next task:
 * what follows a read in the page continues in microtasks, which all run before a timer does. */
export async function answersTaken(page: Page, path: string, count: number) {
  await page.waitForFunction(
    ([path, count]) =>
      ((window as unknown as {kanavaAnswers?: Record<string, number>}).kanavaAnswers?.[path] ?? 0) >= count,
    [path, count] as const
  );
  await page.evaluate(() => new Promise(resolve => setTimeout(resolve, 0)));
}
