import {expect, test, type Page} from '@playwright/test';

// The hosted recovery copy keeps each record of a browser on its own, so a change sends only that record (#445).
const account = 'recovery-records';
const browserKey = `kanava-account:${account}:kanava-browser`;
const journals = `kanava-glossary-tables:${account}`;
type Row = {key: string; text: string};
type Snapshot = {
  local: Record<string, string>;
  databases: {
    name: string;
    version: number;
    stores: Record<string, {keyPath: string | string[] | null; autoIncrement: boolean; rows: Row[]}>;
  }[];
};
type Sent = {key: string; value: Snapshot};
const empty: Snapshot = {local: {}, databases: []};
/** The server keeps JSON with its keys sorted (kanava/integrity.py json_bytes). */
const sorted = (value: unknown): unknown =>
  Array.isArray(value)
    ? value.map(sorted)
    : value && typeof value === 'object'
      ? Object.fromEntries(
          Object.entries(value)
            .sort(([a], [b]) => (a < b ? -1 : 1))
            .map(([key, item]) => [key, sorted(item)])
        )
      : value;

const present = (value: Snapshot | undefined) =>
  !!value && (Object.keys(value.local).length > 0 || value.databases.length > 0);

/** Serves the app as a hosted account, with the recovery copy kept as the server keeps it. Saves under `refused` fail. */
async function hosted(page: Page, server: Map<string, Snapshot>, sent: Sent[], refused = new Set<string>()) {
  await page.route(
    url => url.pathname === '/',
    async route => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        body: (await response.text()).replace(
          '<head>',
          `<head><meta name="kanava-account" content="${account}">`
        )
      });
    }
  );
  await page.route('**/api/account/recovery', async route => {
    if (route.request().method() === 'GET') {
      // As kanava/routes/hosted_account.py answers: what holds something, and removals while the whole copy from before does.
      const entries = [...server]
        .filter(([key, value]) => present(value) || present(server.get(key.slice(0, key.lastIndexOf(':')))))
        .map(([key, value]) => ({key, value}));
      return route.fulfill({json: {entries}});
    }
    const body = route.request().postDataJSON() as Sent;
    if (refused.has(body.key)) return route.fulfill({status: 503, json: {message: 'Unavailable.'}});
    sent.push(body);
    server.set(body.key, sorted(body.value) as Snapshot);
    await route.fulfill({json: {saved: true}});
  });
  await page.goto('/');
  await expect(page.getByRole('searchbox', {name: 'Search projects'})).toBeVisible();
}
/** Changes the glossary table journals as the app's own store does. */
const change = (page: Page, rows: Row[], removed: string[] = []) =>
  page.evaluate(
    async ({name, rows, removed}) => {
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open(name, 1);
        request.onupgradeneeded = () => request.result.createObjectStore('journals', {keyPath: 'key'});
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      await new Promise<void>((resolve, reject) => {
        const tx = db.transaction('journals', 'readwrite'),
          store = tx.objectStore('journals');
        for (const row of rows) store.put(row);
        for (const key of removed) store.delete(key);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      db.close();
    },
    {name: journals, rows, removed}
  );
const stored = (page: Page) =>
  page.evaluate(
    name =>
      new Promise<Row[]>((resolve, reject) => {
        const request = indexedDB.open(name);
        request.onsuccess = () => {
          const read = request.result.transaction('journals').objectStore('journals').getAll();
          read.onsuccess = () => {
            request.result.close();
            resolve(read.result);
          };
        };
        request.onerror = () => reject(request.error);
      }),
    journals
  );
const rows = (sent: Sent[]) =>
  sent.flatMap(body =>
    body.value.databases.flatMap(database => Object.values(database.stores).flatMap(store => store.rows))
  );
const holding = (server: Map<string, Snapshot>, key: string) =>
  [...server].find(([, value]) => rows([{key: '', value}]).some(row => row.key === key))?.[0];

test('one change in a large store sends that record alone, and a reload sends none', async ({page}) => {
  const server = new Map<string, Snapshot>(),
    sent: Sent[] = [];
  await hosted(page, server, sent);
  const large = Array.from({length: 400}, (_, index) => ({
    key: `journal-${index}`,
    text: 'ཡེ་ཤེས་ '.repeat(40)
  }));
  await change(page, large);
  await expect.poll(() => rows(sent).length, {timeout: 20_000}).toBe(400);
  // One more turn of the mirror, so the first copy is complete.
  await page.waitForTimeout(2_500);

  sent.length = 0;
  await change(page, [{key: 'journal-7', text: 'Changed'}]);
  await expect.poll(() => sent.length).toBe(1);
  await page.waitForTimeout(2_500);
  expect(sent).toEqual([{key: holding(server, 'journal-7'), value: expect.anything()}]);
  expect(rows(sent)).toEqual([{key: 'journal-7', text: 'Changed'}]);

  sent.length = 0;
  const removed = holding(server, 'journal-8');
  await change(page, [], ['journal-8']);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent).toEqual([{key: removed, value: empty}]);

  sent.length = 0;
  await page.reload();
  await expect(page.getByRole('searchbox', {name: 'Search projects'})).toBeVisible();
  await page.waitForTimeout(2_500);
  expect(sent).toEqual([]);
});

test('a browser that lost its stores gets its records back, and a whole copy from before gives way to records', async ({
  page,
  browser
}) => {
  const id = crypto.randomUUID(),
    server = new Map<string, Snapshot>(),
    sent: Sent[] = [];
  const row = (key: string) => ({key, text: `Unsaved ${key}`});
  server.set(`kanava-browser:${id}`, {
    local: {'kanava-recovery-note': 'Kept'},
    databases: [
      {
        name: journals,
        version: 1,
        stores: {journals: {keyPath: 'key', autoIncrement: false, rows: [row('a'), row('b')]}}
      }
    ]
  });
  await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [browserKey, id]);
  await hosted(page, server, sent);
  expect(await stored(page)).toEqual([row('a'), row('b')]);
  expect(
    await page.evaluate(key => localStorage.getItem(key), `kanava-account:${account}:kanava-recovery-note`)
  ).toBe('Kept');
  await expect.poll(() => server.get(`kanava-browser:${id}`)).toEqual(empty);
  expect(rows(sent).sort((left, right) => left.key.localeCompare(right.key))).toEqual([row('a'), row('b')]);

  // Another browser profile with the same identity restores from the records alone.
  const {baseURL, viewport} = test.info().project.use;
  const context = await browser.newContext({baseURL, viewport, serviceWorkers: 'block'}),
    other = await context.newPage();
  await other.addInitScript(([key, value]) => localStorage.setItem(key, value), [browserKey, id]);
  sent.length = 0;
  await hosted(other, server, sent);
  expect(await stored(other)).toEqual([row('a'), row('b')]);
  await other.waitForTimeout(2_500);
  expect(rows(sent)).toEqual([]);
  await context.close();
});

test('a removal sent while the whole copy from before is still there stays removed', async ({
  page,
  browser
}) => {
  const id = crypto.randomUUID(),
    whole = `kanava-browser:${id}`,
    server = new Map<string, Snapshot>(),
    sent: Sent[] = [];
  const row = (key: string) => ({key, text: `Unsaved ${key}`});
  server.set(whole, {
    local: {},
    databases: [
      {
        name: journals,
        version: 1,
        stores: {journals: {keyPath: 'key', autoIncrement: false, rows: [row('a'), row('b')]}}
      }
    ]
  });
  // The records go up, but emptying the whole copy does not: the flush stops there each time (#468).
  await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [browserKey, id]);
  await hosted(page, server, sent, new Set([whole]));
  await expect.poll(() => rows(sent).length).toBe(2);
  const removed = [...server.keys()].find(
    key =>
      key.startsWith(`${whole}:`) && rows([{key, value: server.get(key)!}]).some(item => item.key === 'b')
  )!;
  await change(page, [], ['b']);
  await expect.poll(() => server.get(removed)).toEqual(empty);
  expect(present(server.get(whole))).toBe(true);

  // A browser that lost its stores gets a back, and not b.
  const {baseURL, viewport} = test.info().project.use;
  const context = await browser.newContext({baseURL, viewport, serviceWorkers: 'block'}),
    other = await context.newPage();
  await other.addInitScript(([key, value]) => localStorage.setItem(key, value), [browserKey, id]);
  await hosted(other, server, [], new Set([whole]));
  expect(await stored(other)).toEqual([row('a')]);
  await context.close();
});
