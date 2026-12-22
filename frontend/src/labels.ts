/** One way to write what people read again and again (coherence review V2–V4): counts with their unit, passages,
 * editions and who made a revision. PRODUCT.md's naming table is the list of names; these write them. */
const numbers = new Intl.NumberFormat();

/** A count with its unit, singular at one: count(1, 'passage') is "1 passage", count(3, 'passage') "3 passages". */
export function count(value: number, one: string, many = one + 's'): string {
  return `${numbers.format(value)} ${value === 1 ? one : many}`;
}

/** What is open on a passage, by kind (#420): the review's points, suggested wordings and notes, as the naming table
 * names them. */
export interface OpenKinds {
  points: number;
  suggestions: number;
  notes: number;
}
/** Open items as one phrase with their units: "1 point", "1 suggestion and 2 notes". Empty when nothing is open. */
export function openItems(kinds: OpenKinds): string {
  const parts = (
    [
      [kinds.points, 'point'],
      [kinds.suggestions, 'suggestion'],
      [kinds.notes, 'note']
    ] as const
  )
    .filter(([value]) => value)
    .map(([value, one]) => count(value, one));
  return parts.length < 2 ? (parts[0] ?? '') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`;
}

/** A passage as people refer to it: "Passage 7". The gutter alone pads its numbers, so a column of them aligns. */
export function passageLabel(id: number | string): string {
  return `Passage ${id}`;
}

const runStates: Record<string, string> = {
  running: 'Running',
  queued: 'Waiting',
  paused: 'Paused',
  blocked: 'Blocked',
  failed: 'Failed',
  cancelled: 'Cancelled',
  completed: 'Done'
};
/** A run's state as Processing and Research name it: Waiting, never the stored "queued". */
export function runState(state: string): string {
  return runStates[state] ?? state.replaceAll('_', ' ');
}

/** Whose turn a note is, as every list of notes says it (Q15): the person using Kanava is "you"; the translator is the
 * AI role. Stored as assigned_to reviewer, translator or unassigned. */
export function assignmentLabel(assigned: string | null | undefined): string {
  return assigned === 'translator'
    ? 'with the translator'
    : assigned === 'unassigned'
      ? 'unassigned'
      : 'with you';
}

const instructions: Record<string, string> = {
  glossary: 'the glossary',
  guidelines: 'the guidelines',
  dictionaries: 'the reference dictionaries',
  baseline: 'Kanava’s built-in instructions',
  language: 'the target language'
};
/** What changed in the instructions a review or suggestion was made under (weak spots T6), as one list: "the
 * guidelines and the reference dictionaries". */
export function changedInstructions(parts: readonly string[]): string {
  const names = parts.map(part => instructions[part] ?? part.replaceAll('_', ' '));
  return names.length < 2
    ? (names[0] ?? 'the instructions')
    : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
}
/** Words quoted as a list: “a”, “b” and “c”. */
export function quotedList(words: readonly string[]): string {
  const quoted = words.map(word => `“${word}”`);
  return quoted.length < 2 ? (quoted[0] ?? '') : `${quoted.slice(0, -1).join(', ')} and ${quoted.at(-1)}`;
}
/** Why a review or suggestion may no longer fit its passage, said on the passage only when the passage's own glossary
 * terms changed (weak spots T6); a change for every passage is the edition's to say, once. */
export function termsChanged(
  made: 'Reviewed' | 'Suggested',
  change: {terms: readonly string[]} | null | undefined
): string {
  return change?.terms.length ? `${made} before the glossary changed for ${quotedList(change.terms)}.` : '';
}

/** Someone of a shared project who can no longer open it, where their name would be (#400). A collaborator, never an
 * "editor": Editor names the AI role alone (#425). */
export const FORMER_COLLABORATOR = 'Former collaborator';
/** Another person of a shared project as every list names them: their username, or Former collaborator once they can
 * no longer open the project. */
export function personName(username: string | null | undefined): string {
  return username ?? FORMER_COLLABORATOR;
}

const authors: Record<string, string> = {
  translator: 'Translator · AI',
  ai: 'Translator · AI',
  agent: 'Agent',
  'kanava-automation': 'Kanava',
  imported: 'Imported English',
  accepted_suggestion: 'Accepted suggestion'
};
/** Who made a revision, as History names its versions and PRODUCT.md's naming table lists them: Translator · AI, You
 * (another person's username in a shared project), Agent, Kanava for its own Auto-fix, imported-English acceptance and
 * Final edit (#413), Imported English, Accepted suggestion, or Not recorded where the library holds no record of it.
 * Takes the versions API's codes (the person is "reviewer", an unrecorded author "unknown") and the stored origins;
 * never shows a code. */
export function revisionAuthor(code: string, username?: string | null): string {
  if (code === 'reviewer' || code === 'human') return username === undefined ? 'You' : personName(username);
  return authors[code] ?? 'Not recorded';
}
