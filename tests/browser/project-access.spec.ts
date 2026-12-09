import {expect, test, type Page} from '@playwright/test';
import {chooseProject, menuCommand, openProjectSettings} from './navigation_helpers';

type Editor = {id: string; username: string; enabled: number};
const headers = {'X-Kanava-Client': 'project-access-tests'};

/** Opens a project as hosted Kanava shows it. The access roster is answered here: each read returns the roster as it
 * stood when the request arrived, and a read or a grant can be held until the test releases it. */
async function hostedAccess(page: Page, editors: Editor[]) {
  const p = await (await page.request.post('/__test/source/project', {headers})).json();
  const id = p.project.project_id,
    path = `/api/projects/${id}/access`;
  await page.route(
    url => url.pathname === '/',
    async route => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        body: (await response.text()).replace(
          '<head>',
          '<head><meta name="kanava-account" content="access-test">'
        )
      });
    }
  );
  await page.route('**/api/account/recovery', route =>
    route.fulfill({json: route.request().method() === 'GET' ? {entries: []} : {saved: true}})
  );
  const roster = {
    editors: [...editors],
    reads: 0,
    grants: [] as string[],
    holdRead: null as Promise<void> | null,
    failRead: false,
    dropRead: false,
    holdGrant: null as Promise<void> | null
  };
  await page.route(
    url => url.pathname === path || url.pathname.startsWith(path + '/'),
    async route => {
      const request = route.request();
      if (request.method() === 'GET') {
        const snapshot = roster.editors.map(editor => ({...editor})),
          hold = roster.holdRead,
          failed = hold !== null && roster.failRead;
        const dropped = hold !== null && roster.dropRead;
        roster.reads++;
        roster.holdRead = null;
        if (hold) await hold;
        // A held read that drops its connection; the page may have cancelled it already.
        if (dropped) {
          try {
            await route.abort('failed');
          } catch {
            /* already cancelled */
          }
          return;
        }
        if (failed)
          return route.fulfill({
            status: 503,
            json: {code: 'UNAVAILABLE', message: 'The roster could not be read.'}
          });
        return route.fulfill({json: {owner: 'first', editors: snapshot}});
      }
      if (request.method() === 'PUT') {
        const {username} = request.postDataJSON(),
          hold = roster.holdGrant;
        roster.grants.push(username);
        roster.holdGrant = null;
        if (hold) await hold;
        if (!roster.editors.some(editor => editor.username === username))
          roster.editors.push({id: `account_${roster.grants.length}`, username, enabled: 1});
        return route.fulfill({json: {granted: true}});
      }
      const member = decodeURIComponent(new URL(request.url()).pathname.split('/').pop()!);
      roster.editors = roster.editors.filter(editor => editor.id !== member);
      return route.fulfill({json: {removed: true}});
    }
  );
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  const access = (await openProjectSettings(page, 'Access')).getByRole('region', {
    name: 'Access',
    exact: true
  });
  return {
    access,
    roster,
    path,
    username: access.getByLabel('Username', {exact: true}),
    status: access.getByRole('status')
  };
}

function gate() {
  let release!: () => void;
  return {
    held: new Promise<void>(resolve => {
      release = resolve;
    }),
    release: () => release()
  };
}

/** Removes an editor while the refresh after the removal is held, and returns a check that the removal has finished:
 * its button is enabled again only after the handler has handled that refresh. */
async function removeWithHeldRefresh(
  access: Awaited<ReturnType<typeof hostedAccess>>['access'],
  roster: Awaited<ReturnType<typeof hostedAccess>>['roster'],
  name: string
) {
  const held = gate();
  roster.holdRead = held.held;
  const reads = roster.reads,
    remove = await access
      .getByRole('button', {name: `Remove access for ${name}`, exact: true})
      .elementHandle();
  await remove!.click();
  await expect.poll(() => roster.reads).toBe(reads + 1);
  return {
    release: held.release,
    finished: () =>
      expect.poll(() => remove!.evaluate(node => (node as HTMLButtonElement).disabled)).toBe(false)
  };
}

test('a superseded roster refresh does not report its removal over a newer grant', async ({page}) => {
  const {access, roster, username, status} = await hostedAccess(page, [
    {id: 'account_x', username: 'xeditor', enabled: 1}
  ]);
  await expect(access.getByText('xeditor · Collaborator', {exact: true})).toBeVisible();
  // The refresh after the removal reads the roster without the editor, then arrives last.
  const removal = await removeWithHeldRefresh(access, roster, 'xeditor');
  await username.fill('xeditor');
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect(status).toHaveText('Granted access to xeditor.');
  removal.release();
  await removal.finished();
  await expect(status).toHaveText('Granted access to xeditor.');
  await expect(access.getByText('xeditor · Collaborator', {exact: true})).toBeVisible();
});

test('a superseded roster refresh that fails is not reported over a newer one', async ({page}) => {
  const {access, roster, username, status} = await hostedAccess(page, [
    {id: 'account_x', username: 'xeditor', enabled: 1}
  ]);
  await expect(access.getByText('xeditor · Collaborator', {exact: true})).toBeVisible();
  roster.failRead = true;
  const removal = await removeWithHeldRefresh(access, roster, 'xeditor');
  roster.failRead = false;
  await username.fill('yeditor');
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect(status).toHaveText('Granted access to yeditor.');
  removal.release();
  await removal.finished();
  await expect(page.locator('#notifications .notice.error')).toHaveCount(0);
  await expect(status).toHaveText('Granted access to yeditor.');
});

test('usernames up to 100 characters are accepted however the browser counts them', async ({page}) => {
  const {access, roster, username, status} = await hostedAccess(page, []);
  // Each of these characters is two UTF-16 units; the server counts it as one.
  const longest = '𝔞'.repeat(100);
  await username.fill(longest);
  await expect(username).toHaveValue(longest);
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect(status).toHaveText(`Granted access to ${longest}.`);
  expect(roster.grants).toEqual([longest]);
  await username.fill('a'.repeat(101));
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect
    .poll(() => username.evaluate((input: HTMLInputElement) => input.validationMessage))
    .toBe('Use a username of up to 100 characters.');
  expect(roster.grants).toEqual([longest]);
});

test('a username typed while a grant is pending stays for the next grant', async ({page}) => {
  const {access, roster, username, status} = await hostedAccess(page, []);
  const pending = gate();
  roster.holdGrant = pending.held;
  await username.fill('firsteditor');
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect.poll(() => roster.grants).toEqual(['firsteditor']);
  await username.fill('secondeditor');
  pending.release();
  await expect(status).toHaveText('Granted access to firsteditor.');
  await expect(username).toHaveValue('secondeditor');
});

test("a shared project's glossary table names its project", async ({page}) => {
  const p = await (await page.request.post('/__test/alignment/project', {headers})).json();
  const project = p.project.project_id,
    policy = 'glossary-' + crypto.randomUUID();
  await page.request.put(`/api/policies/${policy}`, {
    headers: {...headers, 'X-Operation-Id': crypto.randomUUID()},
    data: {
      name: 'Shared words',
      scope: 'project',
      scope_id: project,
      expected_revision: 0,
      entries: [],
      guidelines: {},
      active: true
    }
  });
  await page.route(
    url => url.pathname === `/api/projects/${project}`,
    async route => {
      if (route.request().method() !== 'GET') return route.continue();
      const response = await route.fetch();
      await route.fulfill({response, json: {...(await response.json()), shared_by: 'first'}});
    }
  );
  const tables: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname === `/api/policies/${policy}/table`)
      tables.push(`${request.method()} ${new URL(request.url()).search}`);
  });
  await page.goto('/');
  await chooseProject(page, new RegExp(p.project.title));
  await menuCommand(page, 'Glossary');
  const pane = page.locator('.glossary-pane');
  await expect(page.getByLabel('Glossary collection', {exact: true})).toHaveValue(policy);
  await pane.getByLabel('Tibetan', {exact: true}).fill('ཀ་དག་');
  await pane.getByLabel('English', {exact: true}).fill('Primordial purity');
  await pane.getByRole('button', {name: 'Add word', exact: true}).click();
  await expect(pane.locator('.glossary-quick-status')).toHaveText('Word added · saved');
  await pane.getByRole('searchbox', {name: 'Search glossary words', exact: true}).fill('purity');
  await pane.getByRole('button', {name: 'Edit word in table', exact: true}).click();
  await expect(page.getByRole('textbox', {name: 'Tibetan row 1', exact: true})).toBeFocused();
  const hint = `?project_id=${project}`,
    quickEntry = tables.length;
  expect(tables).toEqual([`PATCH ${hint}`, `GET ${hint}`]);
  // The table editor's own save names the project too.
  await page.getByRole('textbox', {name: 'English row 1', exact: true}).fill('Primordial purity, revised');
  await expect(page.locator('.glossary-table-status')).toHaveText('All changes saved');
  expect(tables.slice(quickEntry)).toContain(`PATCH ${hint}`);
  expect(tables.every(entry => entry.endsWith(hint))).toBe(true);
});

/** Records whether the bar ever says Offline from now on. The next status poll would clear it at once, so a check
 * made afterwards could miss it. */
async function watchOffline(page: Page) {
  await page.locator('.app-bar .bar-save').evaluate(bar => {
    (window as unknown as {offline: boolean}).offline = false;
    new MutationObserver(() => {
      if (bar.textContent?.includes('Offline')) (window as unknown as {offline: boolean}).offline = true;
    }).observe(bar, {childList: true, characterData: true, subtree: true});
  });
  return async () => page.evaluate(() => (window as unknown as {offline: boolean}).offline);
}

test('a superseded roster refresh that loses its connection never says the library is offline', async ({
  page
}) => {
  const {access, roster, username, status} = await hostedAccess(page, [
    {id: 'account_x', username: 'xeditor', enabled: 1}
  ]);
  await expect(access.getByText('xeditor · Collaborator', {exact: true})).toBeVisible();
  // Watched from before the older refresh starts: its cancellation must not say Offline even for a moment.
  const offline = await watchOffline(page);
  roster.dropRead = true;
  const removal = await removeWithHeldRefresh(access, roster, 'xeditor');
  roster.dropRead = false;
  await username.fill('yeditor');
  await access.getByRole('button', {name: 'Add collaborator', exact: true}).click();
  await expect(status).toHaveText('Granted access to yeditor.');
  // The newer refresh answered; the older one, cut off afterwards, says nothing about the library.
  removal.release();
  await removal.finished();
  expect(await offline()).toBe(false);
  await expect(status).toHaveText('Granted access to yeditor.');
});

test('a roster read still pending when its Access section is replaced never says the library is offline', async ({
  page
}) => {
  const {access, roster} = await hostedAccess(page, [{id: 'account_x', username: 'xeditor', enabled: 1}]);
  await expect(access.getByText('xeditor · Collaborator', {exact: true})).toBeVisible();
  const offline = await watchOffline(page);
  roster.dropRead = true;
  const removal = await removeWithHeldRefresh(access, roster, 'xeditor');
  roster.dropRead = false;
  // Settings is closed and opened again: a new Access section reads the roster while the old read is still held.
  await page.keyboard.press('Escape');
  const reopened = (await openProjectSettings(page, 'Access')).getByRole('region', {
    name: 'Access',
    exact: true
  });
  await expect(reopened.getByText('first · Owner', {exact: true})).toBeVisible();
  removal.release();
  await expect.poll(() => roster.reads).toBeGreaterThanOrEqual(3);
  await page.waitForTimeout(300);
  expect(await offline()).toBe(false);
});
