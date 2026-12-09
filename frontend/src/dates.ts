import {el} from './client';

/** One way to say when: "16:03" today, "yesterday", "14 Sep" this year and "14 Sep 2025"
 * before that, in the reader's locale. The exact local time is kept for hover. */
const clock = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit'});
const day = new Intl.DateTimeFormat(undefined, {day: 'numeric', month: 'short'});
const dated = new Intl.DateTimeFormat(undefined, {day: 'numeric', month: 'short', year: 'numeric'});
const precise = new Intl.DateTimeFormat(undefined, {dateStyle: 'long', timeStyle: 'medium'});
const relative = new Intl.RelativeTimeFormat(undefined, {numeric: 'auto'});
const midnight = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();

export function when(value: string | number | Date, now = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const days = Math.round((midnight(now) - midnight(date)) / 86_400_000);
  if (days === 0) return clock.format(date);
  if (days === 1) return relative.format(-1, 'day');
  return (date.getFullYear() === now.getFullYear() ? day : dated).format(date);
}
export function exactly(value: string | number | Date) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : precise.format(date);
}
/** A <time> showing the short form, with the exact time on hover and the original value in datetime. */
export function timestamp(value: string, className = '') {
  const node = el('time', className, when(value));
  node.dateTime = value;
  node.title = exactly(value);
  return node;
}
/** Appends the timestamp to a label, e.g. "AI review · " + "16:03". */
export function stamped<T extends HTMLElement>(node: T, value: string, suffix = '') {
  node.append(timestamp(value));
  if (suffix) node.append(suffix);
  return node;
}
