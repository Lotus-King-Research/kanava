import {describe, expect, it, vi} from 'vitest';
import {exactly, when} from '../../frontend/src/dates';

// The short and exact forms need no elements; client.ts builds them for timestamp() alone.
vi.mock('../../frontend/src/client', () => ({el: () => undefined}));

// Each form in the reader's locale, so these tests check which form is chosen, in any locale.
const clock = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit'}),
  day = new Intl.DateTimeFormat(undefined, {day: 'numeric', month: 'short'}),
  dated = new Intl.DateTimeFormat(undefined, {day: 'numeric', month: 'short', year: 'numeric'}),
  yesterday = new Intl.RelativeTimeFormat(undefined, {numeric: 'auto'}).format(-1, 'day');
// 9 December 2026, 18:00 in the local time zone.
const now = new Date(2026, 11, 9, 18, 0);

describe('when', () => {
  it('gives the time of day for today', () => {
    const today = new Date(2026, 11, 9, 16, 3);
    expect(when(today, now)).toBe(clock.format(today));
    expect(when(today.toISOString(), now)).toBe(clock.format(today));
    expect(when(today.getTime(), now)).toBe(clock.format(today));
  });
  it('says yesterday by the calendar, not by 24 hours', () => {
    expect(when(new Date(2026, 11, 8, 9, 0), now)).toBe(yesterday);
    expect(when(new Date(2026, 11, 8, 23, 59), new Date(2026, 11, 9, 0, 1))).toBe(yesterday);
    expect(when(new Date(2026, 11, 8, 0, 1), new Date(2026, 11, 9, 23, 59))).toBe(yesterday);
  });
  it('gives the day this year, and the year before this one', () => {
    const earlier = new Date(2026, 11, 7, 9, 0),
      lastYear = new Date(2025, 11, 9, 16, 3);
    expect(when(earlier, now)).toBe(day.format(earlier));
    expect(when(lastYear, now)).toBe(dated.format(lastYear));
    expect(when(new Date(2025, 8, 14), now)).toBe(dated.format(new Date(2025, 8, 14)));
  });
  it('gives back what is not a date as it came', () => {
    expect(when('not a date', now)).toBe('not a date');
    expect(when(Number.NaN, now)).toBe('NaN');
  });
});

describe('exactly', () => {
  it('gives the full date and time for hover', () => {
    const date = new Date(2026, 11, 9, 16, 3, 27);
    expect(exactly(date)).toBe(
      new Intl.DateTimeFormat(undefined, {dateStyle: 'long', timeStyle: 'medium'}).format(date)
    );
  });
  it('gives back what is not a date as it came', () => {
    expect(exactly('soon')).toBe('soon');
  });
});
