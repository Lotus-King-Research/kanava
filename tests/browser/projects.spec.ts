import {test, expect, type Locator, type Page} from '@playwright/test';
import {chooseProject, menuCommand} from './navigation_helpers';

const headers = {'X-Kanava-Client': 'projects-test'};
test.describe.configure({timeout: 60000});
async function loaded(view: Locator) {
  await expect(view.locator('.library-browser')).not.toHaveAttribute('aria-busy', 'true', {timeout: 30000});
}
/** Keeps the Library's pages to these projects, so projects other specs left behind stay out of the way. */
async function only(page: Page, projectIds: string[]) {
  await page.route(
    url => url.pathname === '/api/library',
    async route => {
      const url = new URL(route.request().url());
      url.searchParams.set('offset', '0');
      url.searchParams.set('limit', '100');
      // A read the page has moved past (or a test that has ended) may drop its response; let it go.
      const response = await route.fetch({url: url.toString()}).catch(() => null);
      if (!response) return;
      if (!response.ok()) {
        await route.fulfill({response}).catch(() => {});
        return;
      }
      const body: {entries: {project_id: string}[]} | null = await response.json().catch(() => null);
      if (!body) return;
      const entries = body.entries.filter(entry => projectIds.includes(entry.project_id));
      // The Show counts stay the backend's: they count the whole library, whatever the page shows.
      await route
        .fulfill({response, json: {...body, entries, total: entries.length, next_offset: null}})
        .catch(() => {});
    }
  );
}
/** The Library place, showing only these projects. */
async function library(page: Page, projectIds: string[]) {
  await only(page, projectIds);
  await menuCommand(page, 'Library');
  const view = page.getByRole('region', {name: 'Library', exact: true});
  await expect(view).toBeVisible();
  await loaded(view);
  return view;
}
const row = (view: Locator, id: string) => view.locator(`tr.ledger-row[data-project="${id}"]`);
const details = (view: Locator, id: string) => view.locator('#project-detail-' + id);
async function expand(view: Locator, id: string, title: string) {
  await row(view, id)
    .getByRole('button', {name: `Details of ${title}`, exact: true})
    .click();
  return details(view, id);
}
async function open(page: Page) {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  return p;
}
async function create(page: Page, title: string) {
  const created = await page.request.post('/api/projects', {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {title, text: 'བོད།', auto_process: false}
  });
  expect(created.ok()).toBeTruthy();
  return (await created.json()).project as {project_id: string; title: string};
}

test('the Library sums a project, opens its details, and returns to the exact working draft', async ({
  page
}) => {
  const p = await open(page),
    target = page.getByRole('textbox', {name: 'Translation passage 1', exact: true});
  await target.fill('A preserved working draft.');
  await expect(page.locator('.pair-row[data-segment="1"] .save-status')).toHaveAttribute(
    'data-activity',
    'saved'
  );
  await target.evaluate(node => {
    getSelection()!.setBaseAndExtent(node.firstChild!, 2, node.firstChild!, 11);
    document.dispatchEvent(new Event('selectionchange'));
  });
  const posted = await page.request.post(`/api/projects/${p.project.project_id}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: p.editions[0].translation_edition_id,
      body: 'A reviewer question.',
      assigned_to: 'reviewer',
      segment_id: 1
    }
  });
  expect(posted.ok()).toBeTruthy();
  const note = await posted.json();
  const reply = await page.request.post(`/api/projects/${p.project.project_id}/threads`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      note_id: crypto.randomUUID(),
      edition_id: p.editions[0].translation_edition_id,
      body: 'A reply.',
      assigned_to: 'reviewer',
      parent_id: note.annotation_id
    }
  });
  expect(reply.ok()).toBeTruthy();
  const view = await library(page, [p.project.project_id]),
    line = row(view, p.project.project_id);
  await expect(line.locator('.col-text')).toHaveText('8 / 8');
  await expect(line.locator('.col-accepted')).toHaveText('8');
  await expect(line.locator('.col-ready .ledger-ready')).toHaveText('0');
  await expect(line.locator('.col-notes')).toHaveText('1');
  // The project open behind the Library is marked.
  await expect(line.locator('.library-text')).toHaveAttribute('aria-current', 'page');
  const detail = await expand(view, p.project.project_id, p.project.title);
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  // Runs and the tokens they used are Processing's, inside the text, not the Library's (weak spots E5).
  await expect(detail).not.toContainText('tokens');
  await expect(view.locator('.ledger-caption')).toHaveCount(0);
  await expect(view.locator('th.col-text')).toHaveAttribute('data-tooltip', /^Translations written/);
  await page.screenshot({path: 'test-results/projects-wide.png'});
  // Settings opened from the Library is its child: Close returns to the Library, and the Library's Close to the text. The
  // row's settings icon opens them; the details do not repeat it (cohesion C3).
  await expect(detail.getByRole('button', {name: 'Project settings', exact: true})).toHaveCount(0);
  await line.getByRole('button', {name: 'Project settings', exact: true}).click();
  const settings = page.getByRole('region', {name: 'Settings', exact: true});
  await expect(settings).toBeVisible();
  await expect(view).toHaveCount(0);
  await expect(settings.getByRole('button', {name: 'Back to Library', exact: true})).toBeVisible();
  await settings.getByRole('button', {name: 'Close Settings', exact: true}).click();
  await expect(settings).toHaveCount(0);
  await expect(view).toBeVisible();
  await view.getByRole('button', {name: 'Close Library', exact: true}).click();
  await expect(view).toHaveCount(0);
  await expect(target).toHaveText('A preserved working draft.');
  await expect.poll(() => page.evaluate(() => getSelection()?.toString())).toBe('preserved');
  await menuCommand(page, 'Project settings');
  await expect(settings).toBeVisible();
});

test('the Library is one view at home and over an open project, and forgets the old layout choice', async ({
  page
}) => {
  await page.goto('/');
  await page.evaluate(() => localStorage.setItem('kanava-library-layout', 'table'));
  await page.reload();
  const home = page.locator('.library-home');
  await expect(home.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await expect(home.getByRole('group', {name: 'Show', exact: true})).toBeVisible();
  await expect(page.getByRole('group', {name: 'Library layout', exact: true})).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => localStorage.getItem('kanava-library-layout'))).toBeNull();
  const p = await open(page);
  await page.locator('.bar-title').click();
  const view = page.getByRole('region', {name: 'Library', exact: true});
  await expect(view.getByRole('table', {name: 'Projects', exact: true})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(view).toHaveCount(0);
  await page.locator('.bar-title').click();
  await loaded(view);
  // The row's title opens the project; the details do not repeat it (cohesion C3).
  const detail = await expand(view, p.project.project_id, p.project.title);
  await expect(detail.getByRole('button', {name: 'Open project', exact: true})).toHaveCount(0);
  await row(view, p.project.project_id).locator('.project-link').click();
  await expect(view).toHaveCount(0);
  await expect(page.locator('#app')).toHaveAttribute('data-project', p.project.project_id);
});

test('Show chooses active, archived or all projects, and an archived project says so', async ({page}) => {
  const p = await open(page),
    shelved = await create(page, 'Shelved fixture ' + crypto.randomUUID());
  const current = await (await page.request.get(`/api/projects/${shelved.project_id}`)).json();
  const archived = await page.request.patch(`/api/projects/${shelved.project_id}/management`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      expected_version: current.project.entity_version,
      title: current.project.title,
      archived: true
    }
  });
  expect(archived.ok()).toBeTruthy();
  const view = await library(page, [p.project.project_id, shelved.project_id]),
    show = view.getByRole('group', {name: 'Show', exact: true});
  await expect(show.getByRole('button', {name: /^Active/})).toHaveAttribute('aria-pressed', 'true');
  // The labels carry the backend's counts for the whole library.
  const real = await (await page.request.get('/api/library')).json();
  for (const [label, key] of [
    ['Active', 'active'],
    ['Archived', 'archived'],
    ['All', 'all']
  ] as const)
    await expect(
      show.getByRole('button', {name: new RegExp('^' + label)}).locator('.library-show-count')
    ).toHaveText(String(real.counts[key]));
  await expect(row(view, p.project.project_id)).toBeVisible();
  await expect(row(view, shelved.project_id)).toHaveCount(0);
  const asked = page.waitForRequest(
    request =>
      new URL(request.url()).pathname === '/api/library' &&
      new URL(request.url()).searchParams.get('show') === 'archived'
  );
  await show.getByRole('button', {name: /^Archived/}).click();
  await asked;
  await loaded(view);
  await expect(row(view, shelved.project_id).locator('.ledger-archived')).toHaveText('Archived');
  await expect(row(view, p.project.project_id)).toHaveCount(0);
  await show.getByRole('button', {name: /^All/}).click();
  await loaded(view);
  await expect(view.locator('tr.ledger-row')).toHaveCount(2);
});

test("the order is the backend's: last activity first, or title, or open notes", async ({page}) => {
  const p = await open(page),
    view = await library(page, [p.project.project_id]);
  const order = view.getByRole('combobox', {name: 'Order', exact: true});
  await expect(order).toHaveValue('activity');
  await expect(view.locator('thead th[aria-sort]')).toHaveText('Last activity');
  const ordered = (value: string) =>
    page.waitForRequest(
      request =>
        new URL(request.url()).pathname === '/api/library' &&
        new URL(request.url()).searchParams.get('order') === value
    );
  let asked = ordered('title');
  await order.selectOption('title');
  await asked;
  await expect(view.locator('thead th[aria-sort]')).toHaveText('Project');
  asked = ordered('notes');
  await view.getByRole('button', {name: 'Open notes', exact: true}).click();
  await asked;
  await expect(order).toHaveValue('notes');
});

test('keys move to a project, open its details with → and show its editions with +', async ({page}) => {
  const p = await open(page),
    view = await library(page, [p.project.project_id]);
  await expect(view.getByRole('searchbox', {name: 'Search projects', exact: true})).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(row(view, p.project.project_id).locator('.library-text')).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(
    details(view, p.project.project_id).getByRole('heading', {name: 'Project settings', exact: true})
  ).toBeVisible();
  await page.keyboard.press('+');
  await expect(view.locator('tr.ledger-edition:visible')).toHaveCount(p.editions.length);
  // One row for each edition, by name: the editions are listed in name order.
  await expect(view.locator('tr.ledger-edition:visible .ledger-edition-name')).toHaveText(
    [...(p.editions as {name: string; target_language: string}[])]
      .sort((a, b) => (a.name < b.name ? -1 : 1))
      .map(edition => `${edition.name} · ${edition.target_language}`)
  );
  await page.keyboard.press('ArrowLeft');
  await expect(details(view, p.project.project_id)).toBeHidden();
});

test('refresh keeps expanded rows, exposes failures, and narrow windows fold columns instead of scrolling', async ({
  page
}) => {
  const p = await open(page);
  const view = await library(page, [p.project.project_id]);
  const detail = await expand(view, p.project.project_id, p.project.title),
    chevron = row(view, p.project.project_id).locator('.ledger-chevron');
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await loaded(view);
  await expect(chevron).toHaveAttribute('aria-expanded', 'true');
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  const current = await (await page.request.get(`/api/projects/${p.project.project_id}`)).json();
  const saved = await page.request.patch(`/api/projects/${p.project.project_id}/management`, {
    headers,
    data: {
      operation_id: crypto.randomUUID(),
      expected_version: current.project.entity_version,
      title: current.project.title,
      author: current.project.author,
      description: current.project.description,
      archived: false,
      // A client from before translation groups: its batch is saved as a group.
      processing: {mode: 'batch', batch_size: 11}
    }
  });
  expect(saved.ok()).toBeTruthy();
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  expect((await saved.json()).processing).toEqual({mode: 'group'});
  await expect(detail).toContainText('Processing: By translation group');
  // The Library also reads its numbers on its own every 15 s, and a read that succeeds clears the alert with its Retry.
  // So once the outage ends, reads wait until Retry is pressed: the Library's own read cannot take Retry away first.
  const desk = (url: string) =>
    new URL(url).pathname === '/api/library/desk' && new URL(url).searchParams.get('overview') === 'true';
  let outage = true,
    press!: () => void;
  const pressed = new Promise<void>(resolve => (press = resolve));
  await page.route(
    url => desk(url.href),
    async route => {
      if (outage) {
        await route
          .fulfill({status: 503, json: {code: 'OFFLINE', message: 'Temporary outage'}})
          .catch(() => {});
        return;
      }
      await pressed;
      // A test that has ended may drop the read; let it go.
      await route.continue().catch(() => {});
    }
  );
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect(view.getByRole('alert').filter({hasText: 'Could not refresh projects'})).toBeVisible();
  await expect(chevron).toBeVisible();
  outage = false;
  const reread = page.waitForResponse(response => desk(response.url()) && response.ok());
  await view.getByRole('button', {name: 'Retry', exact: true}).click();
  press();
  await reread;
  await expect(view.locator('.library-error')).toBeEmpty();
  // Down to a phone, neither the page nor the Library's own body scrolls sideways (cohesion C25).
  // The layout settles once the bar and panes have measured the new width.
  for (const width of [900, 740, 390, 360]) {
    await page.setViewportSize({width, height: 950});
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
      .toBeLessThanOrEqual(0);
    await expect
      .poll(() => view.locator('.fullscreen-body').evaluate(node => node.scrollWidth - node.clientWidth))
      .toBeLessThanOrEqual(0);
    await expect(row(view, p.project.project_id).locator('.col-accepted')).toBeHidden();
    await expect(row(view, p.project.project_id).locator('.col-ready')).toContainText('8 accepted');
  }
  await page.screenshot({path: 'test-results/projects-narrow.png'});
  await view.getByRole('button', {name: 'Close Library', exact: true}).click();
  await expect(view).toHaveCount(0);
});

test('a pending details read finishes after Refresh rebuilds the rows', async ({page}) => {
  const p = await open(page),
    id = p.project.project_id,
    view = await library(page, [id]);
  let entered!: () => void, release!: () => void;
  const sent = new Promise<void>(resolve => (entered = resolve)),
    held = new Promise<void>(resolve => (release = resolve));
  let reads = 0;
  await page.route('**/api/projects/' + id, async route => {
    const response = await route.fetch();
    if (++reads === 1) {
      entered();
      await held;
    }
    await route.fulfill({response});
  });
  await row(view, id)
    .getByRole('button', {name: `Details of ${p.project.title}`, exact: true})
    .click();
  await sent;
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await loaded(view);
  release();
  await expect(details(view, id).getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  await expect(details(view, id).getByRole('alert')).toHaveCount(0);
});

test('background refresh preserves a focused details retry until focus moves away', async ({page}) => {
  const p = await open(page);
  await page.clock.install();
  const view = await library(page, [p.project.project_id]);
  let reads = 0;
  await page.route('**/api/projects/' + p.project.project_id, route => {
    reads++;
    return reads === 1
      ? route.fulfill({status: 503, json: {code: 'OFFLINE', message: 'Temporary outage'}})
      : route.continue();
  });
  const detail = await expand(view, p.project.project_id, p.project.title),
    retry = detail.getByRole('button', {name: 'Retry details', exact: true});
  await retry.focus();
  const refreshed = page.waitForResponse(
    response => response.url().includes('/library/desk?') && response.url().includes('overview=true')
  );
  await page.clock.fastForward(15000);
  await refreshed;
  await loaded(view);
  await expect(retry).toBeFocused();
  expect(reads).toBe(1);
  await view.getByRole('button', {name: 'Refresh', exact: true}).focus();
  await page.clock.fastForward(15000);
  await expect(detail.getByRole('heading', {name: 'Project settings', exact: true})).toBeVisible();
  expect(reads).toBe(2);
});

test('background refresh preserves a selection spanning two project details', async ({page}) => {
  const another = await page.request.post('/__test/alignment/project', {headers});
  expect(another.ok()).toBeTruthy();
  const other = await another.json();
  const p = await open(page);
  const projects = [p, other];
  await page.clock.install();
  const view = await library(
    page,
    projects.map(item => item.project.project_id)
  );
  async function describe(id: string, description: string) {
    const current = await (await page.request.get('/api/projects/' + id)).json();
    const saved = await page.request.patch(`/api/projects/${id}/management`, {
      headers,
      data: {
        operation_id: crypto.randomUUID(),
        expected_version: current.project.entity_version,
        title: current.project.title,
        author: current.project.author,
        description,
        archived: current.project.archived
      }
    });
    expect(saved.ok()).toBeTruthy();
  }
  for (let index = 0; index < projects.length; index++) {
    const {project} = projects[index];
    await describe(project.project_id, `Selected project description ${index}`);
    await expect(await expand(view, project.project_id, project.title)).toContainText(
      `Selected project description ${index}`
    );
  }
  await view.getByRole('button', {name: 'Refresh', exact: true}).focus();
  const selected = await page.evaluate(() => {
    const paragraphs = [...document.querySelectorAll('.projects-details p')];
    const first = paragraphs.find(p => p.textContent === 'Selected project description 0')!.firstChild!;
    const last = paragraphs.find(p => p.textContent === 'Selected project description 1')!.firstChild!;
    const range = document.createRange();
    range.setStart(first, 0);
    range.setEnd(last, last.textContent!.length);
    const selection = getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    return selection.toString();
  });
  for (let index = 0; index < projects.length; index++)
    await describe(projects[index].project.project_id, `Updated project description ${index}`);
  const refreshed = page.waitForResponse(
    response => response.url().includes('/library/desk?') && response.url().includes('overview=true')
  );
  await page.clock.fastForward(15000);
  await refreshed;
  await loaded(view);
  await expect(view.locator('.ledger-details [aria-busy="true"]')).toHaveCount(0);
  expect(await page.evaluate(() => getSelection()!.toString())).toBe(selected);
  for (let index = 0; index < projects.length; index++)
    await expect(details(view, projects[index].project.project_id)).toContainText(
      `Selected project description ${index}`
    );
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  for (let index = 0; index < projects.length; index++)
    await expect(details(view, projects[index].project.project_id)).toContainText(
      `Updated project description ${index}`
    );
});

test('refresh replaces the empty state when projects become available', async ({page}) => {
  const p = await open(page);
  const projectIds: string[] = [];
  const view = await library(page, projectIds);
  await expect(view).toContainText('No projects yet.');
  projectIds.push(p.project.project_id);
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await loaded(view);
  await expect(view.locator('tr.ledger-row').first()).toBeVisible();
  await expect(view.locator('.library-empty')).toHaveCount(0);
});

test("Waiting for you: the strip, the Show choice and each row's column open what waits", async ({page}) => {
  const r = await (await page.request.post('/__test/rhythm/project', {headers})).json();
  const quiet = await create(page, 'Nothing waits ' + crypto.randomUUID());
  await only(page, [r.project.project_id, quiet.project_id]);
  await page.goto('/');
  const view = page.getByRole('region', {name: 'Library', exact: true});
  await loaded(view);
  const line = row(view, r.project.project_id);
  await expect(line.locator('.col-waiting')).toHaveText('2');
  await expect(row(view, quiet.project_id).locator('.col-waiting')).toHaveText('0');
  const band = view.getByRole('region', {name: 'Waiting for you', exact: true});
  await expect(
    band.getByRole('button', {name: /^Waiting for you: \d+ translations? in \d+ projects?/})
  ).toBeVisible();
  const show = view.getByRole('group', {name: 'Show', exact: true});
  await show.getByRole('button', {name: /^Waiting for you/}).click();
  await loaded(view);
  await expect(line).toBeVisible();
  await expect(row(view, quiet.project_id)).toHaveCount(0);
  await line
    .getByRole('button', {name: `${r.project.title}: 2 translations wait for you`, exact: true})
    .click();
  await expect(page.locator('#app')).toHaveAttribute('data-project', r.project.project_id);
  await expect(page.locator('.pair-row.active[data-segment="9"]')).toBeVisible();
});

test('a refresh keeps editions and project sign-off reachable at any width', async ({page}) => {
  const p = await open(page);
  const optedIn = await page.request.patch(`/api/projects/${p.project.project_id}/pipeline`, {
    headers,
    data: {operation_id: crypto.randomUUID(), stage: 'prepare_signoff', enabled: true}
  });
  expect(optedIn.ok()).toBeTruthy();
  await page.clock.install();
  const view = await library(page, [p.project.project_id]);
  const line = row(view, p.project.project_id),
    plus = line.getByRole('button', {name: `Editions of ${p.project.title}`, exact: true});
  await plus.click();
  await expect(plus).toHaveAttribute('aria-expanded', 'true');
  await view.getByRole('button', {name: 'Refresh', exact: true}).click();
  await loaded(view);
  await expect(plus).toHaveAttribute('aria-expanded', 'true');
  await expect(plus).toHaveText('−');
  await expect(view.locator('tr.ledger-edition:visible')).toHaveCount(p.editions.length);
  // Ready approval sits with the row's actions; a background refresh leaves it, and the focus on it, in place.
  const ready = line.locator('.ledger-actions .project-ready');
  await expect(ready).toBeVisible();
  const control = ready.locator('button, summary').first();
  await control.focus();
  const refreshed = page.waitForResponse(
    response => response.url().includes('/library/desk?') && response.url().includes('overview=true')
  );
  await page.clock.fastForward(15000);
  await refreshed;
  await loaded(view);
  await expect(control).toBeFocused();
  // Where processing and attention fold away, the approval stays on the row.
  await page.setViewportSize({width: 600, height: 900});
  await expect(line.locator('.col-status')).toBeHidden();
  await expect(ready).toBeVisible();
  await control.click();
  const signoff = page.getByRole('dialog', {name: 'Project sign-off'});
  await expect(signoff.getByText('Still to do', {exact: true})).toBeVisible();
  await expect(signoff.getByRole('button', {name: 'Mark project Ready'})).toHaveCount(0);
  await expect(signoff.getByRole('link', {name: 'Processing'})).toBeVisible();
  await signoff.getByRole('button', {name: 'Close', exact: true}).click();
  await expect(control).toBeFocused();
});

test('one project approval signs off retained agent findings from the Library', async ({page}) => {
  const p = await (await page.request.post('/__test/search/uncertain', {headers})).json();
  const id = p.project.project_id,
    project = '/api/projects/' + id;
  const source = p.source_edition.source_edition_id;
  for (const segment of [1, 2, 3, 4]) {
    expect(
      (
        await page.request.post('/api/source-editions/' + source + '/phonetics/' + segment + '/generate', {
          headers
        })
      ).ok()
    ).toBe(true);
    for (const edition of p.editions) {
      expect(
        (
          await page.request.post(
            '/__test/review/' + edition.translation_edition_id + '/' + segment + '?outcome=pass',
            {headers}
          )
        ).ok()
      ).toBe(true);
    }
  }
  const jobs = await (await page.request.get(project + '/jobs')).json();
  for (const job of jobs.filter((job: {state: string}) => job.state === 'queued')) {
    expect(
      (await page.request.post('/api/jobs/' + job.id + '/control', {headers, data: {action: 'cancel'}})).ok()
    ).toBe(true);
  }
  expect(
    (
      await page.request.patch(project + '/pipeline', {
        headers,
        data: {operation_id: crypto.randomUUID(), stage: 'prepare_signoff', enabled: true}
      })
    ).ok()
  ).toBe(true);
  const pending = await (await page.request.get(project + '/ready')).json();
  const reason = 'The current wording preserves the source reading in context.';
  const decisions = pending.findings.map((item: {input_ref: string}) => ({
    input_ref: item.input_ref,
    outcome: 'keep',
    reason
  }));
  expect(decisions).toHaveLength(2);
  expect(
    (
      await page.request.put(project + '/ready-decisions', {
        headers: {'X-Kanava-Client': 'agent-cli'},
        data: {operation_id: crypto.randomUUID(), decisions}
      })
    ).ok()
  ).toBe(true);
  const preview = await (await page.request.get(project + '/ready')).json();
  expect(preview).toMatchObject({state: 'eligible', ready: 0, total: 8});

  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const view = await library(page, [id]);
  const line = row(view, id);
  await line.getByRole('button', {name: 'Project sign-off', exact: true}).click();
  const signoff = page.getByRole('dialog', {name: 'Project sign-off'});
  await expect(signoff.getByText('Agent work is complete.', {exact: false})).toBeVisible();
  await expect(signoff.getByText(reason, {exact: true}).first()).toBeHidden();
  await signoff.getByText('Editorial decisions · 2', {exact: true}).click();
  await expect(signoff.getByText(reason, {exact: true}).first()).toBeVisible();
  await expect(signoff.getByRole('link', {name: 'Translation · Passage 1'})).toHaveAttribute(
    'href',
    /passage=1/
  );
  const submitted = page.waitForResponse(
    response => response.url().endsWith(project + '/ready') && response.request().method() === 'POST'
  );
  await signoff.getByRole('button', {name: 'Mark project Ready', exact: true}).click();
  expect(await (await submitted).json()).toMatchObject({state: 'ready', ready: 8, total: 8});
  await expect(signoff).toHaveCount(0);
  await expect(line.locator('.project-ready-label')).toHaveText('Ready');
});
