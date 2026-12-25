import type {TextSelection} from './text';
import type {Mark} from './types';

/** What ⌘Z takes back in a translation, in the order it was done: changes to the text of a passage, and the splits and
 * merges between them. A split or a merge puts the text under another edition with other passage numbers
 * (workbench_passages.ts); what was typed before it can still be undone there. */
export interface EditState {
  text: string;
  marks: Mark[];
  source: string | null;
  selection: TextSelection | null;
}
export interface Change {
  before: EditState;
  after: EditState;
  kind: string;
  at: number;
}
export interface History {
  undo: Change[];
  redo: Change[];
  /** Taken over from another edition: its passage's word grouping has another id there. */
  moved?: boolean;
}
/** A split or a merge, by the request that makes it again. */
export type PassageStep =
  | {kind: 'split'; segment_id: number; offset: number}
  | {kind: 'merge'; segment_ids: number[]};
interface Entry {
  key: string;
  segment: number;
  history: History;
  change: Change;
  /** The split or merge that took this passage away: it comes back when that is undone. Null when nothing here can
   * bring it back. */
  gone?: PassageStep | null;
}
interface Stacks {
  undo: (Entry | PassageStep)[];
  redo: (Entry | PassageStep)[];
}
/** Passages named before a split, a merge or an undo, and what they are after it. */
export interface Renumbering {
  before: number[];
  after: number[];
}
export const histories = new Map<string, History>();
const editions = new Map<string, Stacks>();
const isStep = (entry: Entry | PassageStep | undefined): entry is PassageStep => !!entry && 'kind' in entry;
export const content = (state: EditState) =>
  JSON.stringify([
    state.text,
    state.marks.map(m => JSON.stringify([m.start, m.end, m.kind, m.href ?? null])).sort(),
    state.source
  ]);
function stacks(edition: string) {
  let found = editions.get(edition);
  if (!found) {
    found = {undo: [], redo: []};
    editions.set(edition, found);
  }
  return found;
}

/** The history of a passage whose text now reads `text`. One that ends in other words starts again. */
export function historyOf(edition: string, key: string, now: EditState): History {
  stacks(edition);
  let history = histories.get(key) ?? {undo: [], redo: []};
  if (history.moved) {
    for (const change of [...history.undo, ...history.redo])
      change.before.source = change.after.source = now.source;
    delete history.moved;
  }
  const last = history.undo.at(-1)?.after;
  if (last && content(last) !== content(now)) history = {undo: [], redo: []};
  histories.set(key, history);
  if (histories.size > 500) histories.delete(histories.keys().next().value!);
  return history;
}
/** Records a change to a passage's text. Typing goes on in the last change while nothing came between. */
export function recordChange(
  edition: string,
  key: string,
  segment: number,
  history: History,
  before: EditState,
  after: EditState,
  kind: string
) {
  if (content(before) === content(after)) return;
  const last = history.undo.at(-1),
    time = Date.now(),
    own = stacks(edition),
    top = own.undo.at(-1);
  if (
    last &&
    !isStep(top) &&
    top?.change === last &&
    ['insertText', 'deleteContentBackward', 'deleteContentForward'].includes(kind) &&
    last.kind === kind &&
    time - last.at < 750 &&
    last.after.selection?.end === before.selection?.start &&
    content(last.after) === content(before)
  ) {
    last.after = structuredClone(after);
    last.at = time;
  } else {
    const change = {before: structuredClone(before), after: structuredClone(after), kind, at: time};
    history.undo.push(change);
    own.undo.push({key, segment, history, change});
    if (own.undo.length > 500) own.undo.shift();
  }
  if (history.undo.length > 200) history.undo.shift();
  history.redo = [];
  own.redo = [];
}
/** Moves a passage's last change between what can be undone and what can be done again. */
export function takeChange(edition: string, history: History, redo: boolean): Change | undefined {
  const change = (redo ? history.redo : history.undo).pop();
  if (!change) return;
  const own = stacks(edition),
    stack = redo ? own.redo : own.undo,
    entry = stack.at(-1);
  if (entry && !isStep(entry) && entry.change === change) {
    stack.pop();
    (redo ? own.undo : own.redo).push(entry);
  }
  (redo ? history.undo : history.redo).push(change);
  return change;
}
/** What undo, or redo, takes next: the passage whose text it changes, or the split or merge. */
export function nextUndo(edition: string, redo = false): number | PassageStep | null {
  const stack = editions.get(edition)?.[redo ? 'redo' : 'undo'];
  for (let at = (stack?.length ?? 0) - 1; stack && at >= 0; at--) {
    const entry = stack[at];
    if (isStep(entry)) return entry;
    if (entry.gone !== undefined) continue;
    if (
      histories.get(entry.key) === entry.history &&
      entry.history[redo ? 'redo' : 'undo'].includes(entry.change)
    )
      return entry.segment;
    stack.splice(at, 1);
  }
  return null;
}
/** The split or merge this window made last and has not taken back, if that is what an undo takes back next. */
export function lastStep(edition: string): PassageStep | null {
  const done = editions.get(edition)?.undo.filter(isStep) ?? [];
  return done[done.length - 1] ?? null;
}
/** Goes on with an edition's history in the edition that a split, a merge or an undo of one put in its place. A passage
 * that was split or merged leaves its own aside until that is undone. Without a step it was done elsewhere: the steps
 * of this window are then no longer the last, so only its typing can still be undone. */
export function moveHistory(
  from: string,
  to: string,
  {before, after}: Renumbering,
  way: 'do' | 'undo' | 'redo',
  step: PassageStep | null
) {
  const old = editions.get(from) ?? {undo: [], redo: []},
    shift = after.length - before.length;
  editions.delete(from);
  for (const key of [...histories.keys()]) if (key.startsWith(from + ':')) histories.delete(key);
  for (const entry of [...old.undo, ...old.redo]) {
    if (isStep(entry)) continue;
    if (entry.gone !== undefined) {
      if (!step || way !== 'undo' || entry.gone !== step) continue;
      delete entry.gone;
    } else if (before.includes(entry.segment)) {
      // What was typed in the parts of a split, or in the passage a merge made, stays a draft and ends here.
      entry.gone = way === 'undo' ? null : step;
      continue;
    } else if (entry.segment > before[0]) entry.segment += shift;
    entry.key = `${to}:${entry.segment}`;
    entry.history.moved = true;
    histories.set(entry.key, entry.history);
  }
  const rest = (list: Stacks['undo']) => list.filter(entry => (step ? entry !== step : !isStep(entry)));
  const next = {undo: rest(old.undo), redo: way === 'do' ? [] : rest(old.redo)};
  if (step) (way === 'undo' ? next.redo : next.undo).push(step);
  editions.set(to, next);
}
