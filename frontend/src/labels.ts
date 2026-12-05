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

const origins: Record<string, string> = {
  ai: 'Translator · AI', human: 'You', agent: 'Agent', imported: 'Imported English',
  accepted_suggestion: 'Accepted suggestion', research: 'Research suggestion',
};
/** Who made a revision, as History names its versions: never the stored code. */
export function originLabel(origin: string): string {
  return origins[origin] ?? origin.replaceAll('_', ' ');
}
