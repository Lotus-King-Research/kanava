import {test, expect, type Page} from '@playwright/test';
import {chooseProject, goToPassage, textReady} from './navigation_helpers';
import {selectView} from './view_helpers';
import {readProjectLink, projectURL} from '../../frontend/src/project_links';

// Match the existing local test client's explicit mutation identification.
test.use({extraHTTPHeaders: {'X-Kanava-Client': 'completed-ui-tests'}});

test('project link syntax rejects ambiguous or unsafe identifiers and unsupported views', () => {
  const origin = 'http://127.0.0.1:8754/';
  expect(readProjectLink(origin)).toBeNull();
  expect(readProjectLink(origin + '?project=project_one')).toEqual({project: 'project_one'});
  expect(readProjectLink(origin + '?project=project_one&edition=edition_two&view=reader')).toEqual({
    project: 'project_one',
    edition: 'edition_two',
    view: 'reader'
  });
  // Publish is a mode beside Translate and Read, so it has a link of its own.
  expect(readProjectLink(origin + '?project=project_one&view=publish')).toEqual({
    project: 'project_one',
    view: 'publish'
  });
  for (const query of [
    'project=',
    'edition=edition_one',
    'project=../path',
    'project=a%2Fb',
    'project=a&edition=',
    'project=a&view=',
    'project=a&view=print',
    'project=a&project=b',
    'project=a&edition=b&edition=c',
    'project=a&view=reader&view=editor',
    'project=' + 'x'.repeat(161)
  ])
    expect(() => readProjectLink(origin + '?' + query)).toThrow('Invalid project link');
});

test('project link serialization preserves unrelated query and fragment state', () => {
  const prior = Object.getOwnPropertyDescriptor(globalThis, 'location');
  Object.defineProperty(globalThis, 'location', {
    configurable: true,
    value: {href: 'http://127.0.0.1:8754/?owner-check=1&project=old&edition=old&view=reader#retained'}
  });
  try {
    expect(projectURL({project: 'project_next', edition: 'edition_next', view: 'editor'})).toBe(
      '/?owner-check=1&project=project_next&edition=edition_next&view=editor#retained'
    );
    expect(projectURL(null)).toBe('/?owner-check=1#retained');
  } finally {
    if (prior) Object.defineProperty(globalThis, 'location', prior);
    else Reflect.deleteProperty(globalThis, 'location');
  }
});

async function fixture(page: Page, kind = 'alignment') {
  const result = await page.request.post(
    `/__test/${kind}/project${kind === 'appearance' ? '?unique=true' : ''}`
  );
  expect(result.ok()).toBeTruthy();
  return result.json();
}
const link = (p: any, edition = p.editions[0].translation_edition_id, view = 'reader') =>
  '/?' + new URLSearchParams({project: p.project.project_id, edition, view});
const editionMenu = (page: Page) => page.getByRole('combobox', {name: 'Translation edition', exact: true});
async function at(page: Page, p: any, edition: string, view: string) {
  await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
  await expect(editionMenu(page)).toHaveValue(edition);
  await expect(page.locator('#app')).toHaveAttribute('data-view', view);
  await textReady(page);
  await expect.poll(() => new URL(page.url()).searchParams.get('edition')).toBe(edition);
  await expect.poll(() => new URL(page.url()).searchParams.get('view')).toBe(view);
}

test('a bookmark opens its exact edition and view in a fresh window, ahead of the remembered project', async ({
  page,
  context
}) => {
  const first = await fixture(page),
    second = await fixture(page),
    eid = second.editions[0].translation_edition_id;
  await page.goto('/');
  await chooseProject(page, new RegExp(first.project.title));
  await page.goto(link(second) + '&owner-check=1#retained');
  await at(page, second, eid, 'reader');
  expect(new URL(page.url()).searchParams.get('owner-check')).toBe('1');
  expect(new URL(page.url()).hash).toBe('#retained');
  const tab = await context.newPage();
  await tab.goto(page.url());
  await at(tab, second, eid, 'reader');
  await tab.close();
});

test('view and edition URLs preserve autosave and Back/Forward through native controls', async ({page}) => {
  const p = await fixture(page),
    word = p.editions[0].translation_edition_id,
    readable = p.editions[1].translation_edition_id;
  await page.goto(link(p));
  await at(page, p, word, 'reader');
  await selectView(page, 'editor');
  await at(page, p, word, 'editor');
  const target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('Bookmark autosave fixture.');
  await editionMenu(page).selectOption(readable);
  await at(page, p, readable, 'editor');
  await page.goBack();
  await at(page, p, word, 'editor');
  await expect(target).toHaveText('Bookmark autosave fixture.');
  // Mode buttons update the current bookmark; edition changes retain their native Back/Forward entries.
  await page.goForward();
  await at(page, p, readable, 'editor');
  await page.goBack();
  await at(page, p, word, 'editor');
  await page.reload();
  await at(page, p, word, 'editor');
  await expect(target).toHaveText('Bookmark autosave fixture.');
});

test('URL-only history entries use the same project open pathway', async ({page}) => {
  const first = await fixture(page),
    second = await fixture(page),
    eid = second.editions[0].translation_edition_id;
  await page.goto(link(first));
  await textReady(page);
  await page.evaluate(url => {
    history.pushState(null, '', url);
    dispatchEvent(new PopStateEvent('popstate', {state: null}));
  }, link(second));
  await at(page, second, eid, 'reader');
  await page.goBack();
  await at(page, first, first.editions[0].translation_edition_id, 'reader');
});

test('invalid syntax, unavailable projects and cross-project or archived editions cannot select an unrelated edition', async ({
  page
}) => {
  const first = await fixture(page),
    second = await fixture(page),
    eid = first.editions[0].translation_edition_id;
  await page.goto(link(first));
  await at(page, first, eid, 'reader');
  // Explicit links do not rewrite saved workspace preferences. Establish the fallback through native controls.
  await selectView(page, 'editor');
  await selectView(page, 'reader');
  for (const query of [
    '?project=../outside&view=reader',
    `?project=${first.project.project_id}&view=print`,
    `?project=${first.project.project_id}&view=reader&view=editor`,
    '?project=project_unavailable&view=reader',
    `?project=${first.project.project_id}&edition=${second.editions[0].translation_edition_id}&view=reader`
  ]) {
    await page.evaluate(url => {
      history.pushState(null, '', url);
      dispatchEvent(new PopStateEvent('popstate', {state: null}));
    }, '/' + query);
    await expect(page.locator('#notifications')).toContainText(
      /Invalid project link|linked project is unavailable|linked edition is unavailable/
    );
    await at(page, first, eid, 'reader');
    await page.locator('#notifications').evaluate(node => node.replaceChildren());
  }
  // Cold links validate membership before installing a project or loading its editions.
  await page.goto(link(second, eid));
  await expect(page.locator('#notifications')).toContainText('linked project or edition is unavailable');
  await at(page, first, eid, 'reader');
  const archived = second.editions[0];
  const archivedResult = await page.request.patch(`/api/editions/${archived.translation_edition_id}`, {
    data: {operation_id: crypto.randomUUID(), expected_version: 1, name: archived.name, archived: true}
  });
  expect(archivedResult.ok(), await archivedResult.text()).toBeTruthy();
  await page.goto(link(second));
  await expect(page.locator('#notifications')).toContainText('linked project or edition is unavailable');
  await at(page, first, eid, 'reader');
});

test('opening a bookmark leaves another edition’s reading position and project appearance intact', async ({
  page
}) => {
  const p = await fixture(page, 'appearance'),
    other = await fixture(page),
    eid = p.editions[0].translation_edition_id;
  await page.goto(link(p));
  await at(page, p, eid, 'reader');
  await goToPassage(page, 18);
  await expect
    .poll(
      async () =>
        (await (await page.request.get(`/api/editions/${eid}/reading-position`)).json()).position?.segment_id
    )
    .toBe(18);
  await chooseProject(page, new RegExp(other.project.title));
  const before = await (await page.request.get(`/api/editions/${eid}/reading-position`)).json();
  const appearance = await (
    await page.request.get(`/api/appearance/context?project_id=${p.project.project_id}`)
  ).json();
  await page.goto(link(other));
  await textReady(page);
  expect(await (await page.request.get(`/api/editions/${eid}/reading-position`)).json()).toEqual(before);
  expect(
    (await (await page.request.get(`/api/appearance/context?project_id=${p.project.project_id}`)).json())
      .layers
  ).toEqual(appearance.layers);
  await page.goto(link(p));
  await at(page, p, eid, 'reader');
  await expect(page.locator('.reading-unit[data-segment="18"]')).toBeVisible();
});

test('same-window reload preserves active source draft recovery despite the shareable URL', async ({
  page
}) => {
  const p = await fixture(page, 'source');
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await page.keyboard.press('ControlOrMeta+k');
  await page.keyboard.type('Source editions');
  await page.keyboard.press('Enter');
  await page.getByRole('button', {name: 'Edit source', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Source draft passage 1', exact: true})).toBeVisible();
  await expect(page.locator('.bar-save')).toHaveText('Saved');
  await page.reload();
  await expect(page.getByRole('textbox', {name: 'Source draft passage 1', exact: true})).toBeVisible();
});
