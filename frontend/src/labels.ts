/** One way to write what people read again and again: counts with their unit, passages and editions. */
const numbers = new Intl.NumberFormat();

/** A count with its unit, singular at one: count(1, 'passage') is "1 passage", count(3, 'passage') "3 passages". */
export function count(value: number, one: string, many = one + 's'): string {
  return `${numbers.format(value)} ${value === 1 ? one : many}`;
}
