/** One way to write what people read again and again (coherence review V2–V4): counts with their unit, passages,
 * editions and who made a revision. PRODUCT.md's naming table is the list of names; these write them. */
const numbers = new Intl.NumberFormat();

/** A count with its unit, singular at one: count(1, 'passage') is "1 passage", count(3, 'passage') "3 passages". */
export function count(value: number, one: string, many = one + 's'): string {
  return `${numbers.format(value)} ${value === 1 ? one : many}`;
}

/** A passage as people refer to it: "Passage 7". The gutter alone pads its numbers, so a column of them aligns. */
export function passageLabel(id: number | string): string {
  return `Passage ${id}`;
}

/** Whose turn a note is, as every list of notes says it (Q15): the person using Kanava is "you"; the translator is the
 * AI role. Stored as assigned_to reviewer, translator or unassigned. */
export function assignmentLabel(assigned: string | null | undefined): string {
  return assigned === 'translator' ? 'with the translator' : assigned === 'unassigned' ? 'unassigned' : 'with you';
}

const instructions: Record<string, string> = {glossary: 'the glossary', guidelines: 'the guidelines', dictionaries: 'the reference dictionaries',
  baseline: 'Kanava’s built-in instructions', language: 'the target language'};
/** What changed in the instructions a review or suggestion was made under (weak spots T6), as one list: "the
 * guidelines and the reference dictionaries". */
export function changedInstructions(parts: readonly string[]): string {
  const names = parts.map(part => instructions[part] ?? part.replaceAll('_', ' '));
  return names.length < 2 ? names[0] ?? 'the instructions' : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
}
/** Words quoted as a list: “a”, “b” and “c”. */
export function quotedList(words: readonly string[]): string {
  const quoted = words.map(word => `“${word}”`);
  return quoted.length < 2 ? quoted[0] ?? '' : `${quoted.slice(0, -1).join(', ')} and ${quoted.at(-1)}`;
}
/** Why a review or suggestion may no longer fit its passage, said on the passage only when the passage's own glossary
 * terms changed (weak spots T6); a change for every passage is the edition's to say, once. */
export function termsChanged(made: 'Reviewed' | 'Suggested', change: {terms: readonly string[]} | null | undefined): string {
  return change?.terms.length ? `${made} before the glossary changed for ${quotedList(change.terms)}.` : '';
}

const origins: Record<string, string> = {
  ai: 'Translator · AI', human: 'You', agent: 'Agent', imported: 'Imported English',
  accepted_suggestion: 'Accepted suggestion', research: 'Research suggestion',
};
/** Who made a revision, as History names its versions: never the stored code. */
export function originLabel(origin: string): string {
  return origins[origin] ?? origin.replaceAll('_', ' ');
}
