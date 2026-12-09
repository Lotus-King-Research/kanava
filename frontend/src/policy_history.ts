import type {Policy} from './types';

export type PolicyPath = string[];
export interface PolicyFocus {
  path: PolicyPath;
  start?: number;
  end?: number;
  direction?: 'forward' | 'backward' | 'none';
}
export interface PolicyPatch {
  path: PolicyPath;
  before: unknown;
  after: unknown;
  index?: number;
}
export interface PolicyAction {
  label: string;
  patches: PolicyPatch[];
  beforeFocus?: PolicyFocus;
  afterFocus?: PolicyFocus;
  at: number;
  group?: string;
}
export interface PolicyHistory {
  undo: PolicyAction[];
  redo: PolicyAction[];
  focus?: PolicyFocus;
}
export const emptyPolicyHistory = (): PolicyHistory => ({undo: [], redo: []});
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

const entryIndexes = new WeakMap<
  Policy,
  {array: Policy['entries']; length: number; entries: Map<string, Policy['entries'][number]>}
>();
const dirtyEntries = new WeakMap<Policy, Set<string>>();
export function indexPolicyEntries(policy: Policy) {
  let cached = entryIndexes.get(policy);
  if (!cached || cached.array !== policy.entries || cached.length !== policy.entries.length) {
    cached = {
      array: policy.entries,
      length: policy.entries.length,
      entries: new Map(policy.entries.map(e => [e.entry_id, e]))
    };
    entryIndexes.set(policy, cached);
  }
  return cached.entries;
}
export function drainPolicyEntries(policy: Policy) {
  const dirty = dirtyEntries.get(policy) ?? new Set<string>(),
    entries = indexPolicyEntries(policy);
  const changes = [...dirty].map(id => ({
    id,
    entry: entries.get(id) ?? null,
    index: entries.has(id) ? policy.entries.indexOf(entries.get(id)!) : -1
  }));
  dirty.clear();
  return changes;
}
function changedEntry(policy: Policy, id: string) {
  let dirty = dirtyEntries.get(policy);
  if (!dirty) dirtyEntries.set(policy, (dirty = new Set()));
  dirty.add(id);
}

export function policyAt(policy: Policy, path: PolicyPath): unknown {
  // biome-ignore lint/suspicious/noExplicitAny: a policy path can lead to any field of the policy.
  let node: any = policy;
  let keys = path;
  if (keys[0] === 'entries' && keys.length > 1) {
    node = indexPolicyEntries(policy).get(keys[1]);
    keys = keys.slice(2);
  }
  for (const key of keys) node = node?.[key];
  return node ?? null;
}
function assign(policy: Policy, patch: PolicyPatch, value: unknown) {
  const path = patch.path;
  if (path[0] === 'entries' && path.length > 1) changedEntry(policy, path[1]);
  if (path[0] === 'entries' && path.length === 2) {
    const index = policy.entries.findIndex(e => e.entry_id === path[1]);
    if (index >= 0) {
      if (value === null) policy.entries.splice(index, 1);
      else policy.entries[index] = structuredClone(value) as Policy['entries'][number];
    } else if (value !== null)
      policy.entries.splice(
        Math.min(patch.index ?? policy.entries.length, policy.entries.length),
        0,
        structuredClone(value) as Policy['entries'][number]
      );
    entryIndexes.delete(policy);
    return;
  }
  // biome-ignore lint/suspicious/noExplicitAny: a policy path can lead to any field of the policy.
  let node: any = policy;
  let keys = path;
  if (keys[0] === 'entries') {
    node = indexPolicyEntries(policy).get(keys[1]);
    keys = keys.slice(2);
  }
  for (const key of keys.slice(0, -1)) node = node[key] ??= {};
  const last = keys.at(-1)!;
  if (value === null && (path.includes('prose_marks') || last === 'passage_marks')) delete node[last];
  else node[last] = structuredClone(value);
}
export function recordPolicy(history: PolicyHistory, action: PolicyAction) {
  action.patches = action.patches.filter(p => !equal(p.before, p.after));
  if (!action.patches.length) return false;
  const last = history.undo.at(-1);
  if (
    action.group &&
    last?.group === action.group &&
    action.at - last.at < 800 &&
    !history.redo.length &&
    last.patches.length === action.patches.length &&
    last.patches.every(
      (p, i) => equal(p.path, action.patches[i].path) && equal(p.after, action.patches[i].before)
    )
  ) {
    last.patches.forEach((p, i) => {
      p.after = structuredClone(action.patches[i].after);
    });
    last.afterFocus = action.afterFocus;
    last.at = action.at;
    if (last.patches.every(p => equal(p.before, p.after))) history.undo.pop();
  } else history.undo.push(structuredClone(action));
  history.redo = [];
  delete history.focus;
  return true;
}
export function changePolicy(
  policy: Policy,
  history: PolicyHistory,
  path: PolicyPath,
  after: unknown,
  label: string,
  options: Partial<PolicyAction> = {}
) {
  const patch = {
    path,
    before: structuredClone(policyAt(policy, path)),
    after: structuredClone(after),
    index: path[0] === 'entries' && path.length === 2 ? policy.entries.length : undefined
  };
  if (equal(patch.before, patch.after)) return false;
  recordPolicy(history, {label, patches: [patch], at: Date.now(), ...options});
  assign(policy, patch, after);
  return true;
}
export function changePolicyFields(
  policy: Policy,
  history: PolicyHistory,
  fields: {path: PolicyPath; after: unknown}[],
  label: string,
  options: Partial<PolicyAction> = {}
) {
  const patches = fields.map(({path, after}) => ({
    path,
    before: structuredClone(policyAt(policy, path)),
    after: structuredClone(after)
  }));
  const action = {label, patches, at: Date.now(), ...options};
  if (!recordPolicy(history, action)) return false;
  for (const patch of action.patches) assign(policy, patch, patch.after);
  return true;
}
export function movePolicyHistory(policy: Policy, history: PolicyHistory, direction: 'undo' | 'redo') {
  const from = history[direction],
    action = from.at(-1);
  if (!action) return false;
  const undo = direction === 'undo';
  const patches = undo ? [...action.patches].reverse() : action.patches;
  // Check the entire action before changing anything. External or merged values
  // must never be silently overwritten by a stale local undo stack.
  for (const patch of patches)
    if (!equal(policyAt(policy, patch.path), undo ? patch.after : patch.before))
      throw new Error('Undo conflicts with saved changes. Compare versions or open revision history.');
  for (const patch of patches) assign(policy, patch, undo ? patch.before : patch.after);
  from.pop();
  history[undo ? 'redo' : 'undo'].push(action);
  delete action.group;
  history.focus = undo ? action.beforeFocus : action.afterFocus;
  return true;
}
export function mergedPolicyPatches(before: Policy, after: Policy): PolicyPatch[] {
  const patches: PolicyPatch[] = [];
  const add = (path: PolicyPath, a: unknown, b: unknown, index?: number) => {
    if (!equal(a, b)) patches.push({path, before: structuredClone(a), after: structuredClone(b), index});
  };
  for (const key of ['name', 'scope', 'scope_id', 'active'] as const) add([key], before[key], after[key]);
  for (const key of ['translation', 'terminology', 'style', 'context'] as const)
    add(['guidelines', key], before.guidelines[key], after.guidelines[key]);
  add(
    ['guidelines', 'prose_marks'],
    before.guidelines.prose_marks ?? null,
    after.guidelines.prose_marks ?? null
  );
  const old = new Map(before.entries.map((e, i) => [e.entry_id, {entry: e, index: i}]));
  for (const [index, entry] of after.entries.entries()) {
    add(['entries', entry.entry_id], old.get(entry.entry_id)?.entry ?? null, entry, index);
    old.delete(entry.entry_id);
  }
  for (const {entry, index} of old.values()) add(['entries', entry.entry_id], entry, null, index);
  return patches;
}

export function applyPolicyProseChoice(
  policy: Policy,
  path: PolicyPath,
  chosen: {text: string; marks: unknown[]}
) {
  // biome-ignore lint/suspicious/noExplicitAny: the guidelines and an entry both keep prose and marks by field name.
  const container: any =
    path[0] === 'guidelines' ? policy.guidelines : policy.entries.find(entry => entry.entry_id === path[1]);
  if (!container) throw new Error('The prose field no longer exists in this comparison.');
  const field = path.at(-2)!;
  container[field] = chosen.text;
  const marks = (container.prose_marks ??= {});
  if (chosen.marks.length) marks[field] = structuredClone(chosen.marks);
  else delete marks[field];
  if (!Object.keys(marks).length) delete container.prose_marks;
}
