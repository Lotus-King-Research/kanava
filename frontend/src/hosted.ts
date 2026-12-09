import {saveState} from './save_state';
import {accountDatabase, hostedAccount} from './account';
import {ApiError, forgetPlace, retryRead, sessionEnded} from './client';

const nativeStorage = window.localStorage;
const prefix = `kanava-account:${hostedAccount}:`;
const browserKey = prefix + 'kanava-browser';
const browser = nativeStorage.getItem(browserKey) ?? crypto.randomUUID();
if (hostedAccount) nativeStorage.setItem(browserKey, browser);
const recoveryKey = `kanava-browser:${browser}`;
const databases = [
  'kanava-drafts',
  'kanava-source-drafts',
  'kanava-policy-drafts',
  'kanava-glossary-tables',
  'kanava-policy-worker'
];
interface Store {
  keyPath: string | string[] | null;
  autoIncrement: boolean;
  rows: unknown[];
}
interface Database {
  name: string;
  version: number;
  stores: Record<string, Store>;
}
interface Snapshot {
  local: Record<string, string>;
  databases: Database[];
}
/* The server copy holds one entry per record of this browser, a local value or a database row, keyed
 * `${recoveryKey}:${digest}` and holding a snapshot of that record alone, so a change sends only what changed (#445).
 * An empty snapshot is a removed record. The whole snapshot that sat under recoveryKey before is restored, then emptied.
 * Records compare in the server's form, keys sorted at every level, so a record read back is not sent again. */
const canonical = (value: unknown) =>
  JSON.stringify(value, (_, item: unknown) =>
    item && typeof item === 'object' && !Array.isArray(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : item
  );
const empty = canonical({local: {}, databases: []});
/** What the server holds for each record, as last sent or read. */
const acknowledged = new Map<string, string>();
let whole = false;
let flight: Promise<void> | null = null;
let active = true;
let failed = false;
if (hostedAccount) saveState.register(() => (failed ? 'failed' : null));

function open(name: string, version?: number, stores?: Record<string, Store>): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(name, version);
    request.onupgradeneeded = () => {
      for (const [store, definition] of Object.entries(stores ?? {}))
        if (!request.result.objectStoreNames.contains(store))
          request.result.createObjectStore(store, {
            keyPath: definition.keyPath,
            autoIncrement: definition.autoIncrement
          });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
const result = <T>(request: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
const primary = (row: unknown, keyPath: Store['keyPath']): IDBValidKey => {
  const fields = row as Record<string, IDBValidKey>;
  return Array.isArray(keyPath)
    ? keyPath.map(field => fields[field])
    : keyPath
      ? fields[keyPath]
      : fields.key;
};
const local = (key: string, value: string): Snapshot => ({local: {[key]: value}, databases: []});
const row = (
  name: string,
  version: number,
  store: string,
  definition: Omit<Store, 'rows'>,
  value: unknown
): Snapshot => ({
  local: {},
  databases: [
    {
      name,
      version,
      stores: {[store]: {keyPath: definition.keyPath, autoIncrement: definition.autoIncrement, rows: [value]}}
    }
  ]
});
const digests = new Map<string, Promise<string>>();
/** The server key of one record: ['local', key] for a local value, [database, store, primary key] for a row. */
function recordKey(identity: unknown[]): Promise<string> {
  const text = JSON.stringify(identity);
  let key = digests.get(text);
  if (!key)
    digests.set(
      text,
      (key = crypto.subtle
        .digest('SHA-256', new TextEncoder().encode(text))
        .then(
          hash =>
            `${recoveryKey}:${[...new Uint8Array(hash)].map(byte => byte.toString(16).padStart(2, '0')).join('')}`
        ))
    );
  return key;
}
/** Every record now, serialized, by server key. */
async function capture(): Promise<Map<string, string>> {
  const records = new Map<string, string>();
  for (let i = 0; i < nativeStorage.length; i++) {
    const key = nativeStorage.key(i);
    if (key?.startsWith(prefix) && key !== browserKey) {
      const name = key.slice(prefix.length);
      records.set(await recordKey(['local', name]), canonical(local(name, nativeStorage.getItem(key)!)));
    }
  }
  const available = await indexedDB.databases();
  for (const name of databases.map(accountDatabase)) {
    if (!available.some(item => item.name === name)) continue;
    const db = await open(name);
    try {
      const names = [...db.objectStoreNames];
      if (!names.length) continue;
      const tx = db.transaction(names);
      const stores = await Promise.all(
        names.map(async store => {
          const objects = tx.objectStore(store);
          const [keys, rows] = await Promise.all([result(objects.getAllKeys()), result(objects.getAll())]);
          return {
            store,
            definition: {keyPath: objects.keyPath, autoIncrement: objects.autoIncrement},
            keys,
            rows
          };
        })
      );
      for (const {store, definition, keys, rows} of stores)
        for (const [index, value] of rows.entries())
          records.set(
            await recordKey([name, store, keys[index]]),
            canonical(row(name, db.version, store, definition, value))
          );
    } finally {
      db.close();
    }
  }
  return records;
}
/** The records of a whole snapshot, by identity. */
function* split(snapshot: Snapshot): Generator<[unknown[], Snapshot]> {
  for (const [key, value] of Object.entries(snapshot.local)) yield [['local', key], local(key, value)];
  for (const database of snapshot.databases)
    for (const [store, definition] of Object.entries(database.stores))
      for (const value of definition.rows)
        yield [
          [database.name, store, primary(value, definition.keyPath)],
          row(database.name, database.version, store, definition, value)
        ];
}
function combine(records: Iterable<Snapshot>): Snapshot {
  const saved: Snapshot = {local: {}, databases: []};
  for (const record of records) {
    Object.assign(saved.local, record.local);
    for (const database of record.databases) {
      let target = saved.databases.find(item => item.name === database.name);
      if (!target)
        saved.databases.push((target = {name: database.name, version: database.version, stores: {}}));
      target.version = Math.max(target.version, database.version);
      for (const [store, definition] of Object.entries(database.stores))
        (target.stores[store] ??= {
          keyPath: definition.keyPath,
          autoIncrement: definition.autoIncrement,
          rows: []
        }).rows.push(...definition.rows);
    }
  }
  return saved;
}
async function send(key: string, value: string): Promise<void> {
  const response = await fetch('/api/account/recovery', {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: `{"key":${JSON.stringify(key)},"value":${value}}`
  });
  if (response.status === 401) sessionEnded();
  if (!response.ok) throw new Error('Workspace edits are stored on this device only.');
}
export async function flushRecovery(): Promise<void> {
  if (!hostedAccount || !active) return;
  if (flight) {
    await flight;
    return flushRecovery();
  }
  flight = (async () => {
    const records = await capture();
    // Removed records go first, so the server copy never pairs a new row with rows it replaced.
    const changes = [...acknowledged]
      .filter(([key, value]) => value !== empty && !records.has(key))
      .map(([key]): [string, string] => [key, empty]);
    for (const [key, value] of records) if (acknowledged.get(key) !== value) changes.push([key, value]);
    for (const [key, value] of changes) {
      await send(key, value);
      acknowledged.set(key, value);
    }
    if (whole) {
      await send(recoveryKey, empty);
      whole = false;
    }
    failed = false;
    saveState.check();
  })()
    .catch(error => {
      failed = true;
      saveState.check();
      throw error;
    })
    .finally(() => {
      flight = null;
    });
  await flight;
}
export async function startHosted(): Promise<void> {
  if (!hostedAccount) return;
  const {entries} = await retryRead<{entries: {key: string; value: Snapshot}[]}>('/account/recovery').catch(
    error => {
      if (error instanceof ApiError && error.status === 401)
        throw new Error('Sign in to restore workspace drafts.');
      throw error;
    }
  );
  // This browser's records, each replacing its copy in the whole snapshot kept before.
  const records = new Map<string, Snapshot>();
  const before = entries.find(entry => entry.key === recoveryKey)?.value;
  if (before) {
    whole = canonical(before) !== empty;
    for (const [identity, record] of split(before)) records.set(await recordKey(identity), record);
  }
  for (const entry of entries)
    if (entry.key.startsWith(recoveryKey + ':')) {
      records.set(entry.key, entry.value);
      acknowledged.set(entry.key, canonical(entry.value));
    }
  const saved = combine(records.values());
  for (const [key, value] of Object.entries(saved.local))
    if (nativeStorage.getItem(prefix + key) === null) nativeStorage.setItem(prefix + key, value);
  for (const snapshot of saved.databases) {
    if (!databases.map(accountDatabase).includes(snapshot.name)) continue;
    const db = await open(snapshot.name, snapshot.version, snapshot.stores);
    try {
      const names = [...db.objectStoreNames];
      const counts = await Promise.all(
        names.map(name => result(db.transaction(name).objectStore(name).count()))
      );
      if (counts.some(count => count > 0)) continue;
      for (const [name, definition] of Object.entries(snapshot.stores)) {
        if (!db.objectStoreNames.contains(name)) continue;
        const count = await result(db.transaction(name).objectStore(name).count());
        if (count) continue;
        await new Promise<void>((resolve, reject) => {
          const tx = db.transaction(name, 'readwrite'),
            store = tx.objectStore(name);
          for (const row of definition.rows) {
            const existing = store.get(primary(row, definition.keyPath));
            existing.onsuccess = () => {
              if (!existing.result) store.put(row);
            };
          }
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error);
        });
      }
    } finally {
      db.close();
    }
  }
  // Restore first, then let the server copy catch up while the workbench opens.
  void flushRecovery().catch(() => {});
  setInterval(() => void flushRecovery().catch(() => {}), 2000);
}
export async function signOut(): Promise<void> {
  await flushRecovery();
  const response = await fetch('/auth/logout', {method: 'POST'});
  if (!response.ok) throw new Error('Sign out did not complete.');
  active = false;
  forgetPlace();
  location.assign('/login');
}
