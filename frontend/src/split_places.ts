import {scalars} from './text';

/** Signs that close what stands before them: the marks between syllables and after clauses, and closing brackets. */
const closing = /[་༌།༎༏༐༑༒༔༴༻༽)\]}〕〉》」』】’”»]/u,
  clause = /[།༎༏༐༑༔]/u,
  letter = /[\p{L}\p{N}]/u,
  space = /\s/u,
  joined = /\p{M}/u;

/** Where a passage can divide: before each syllable that has text on both sides of it, as offsets in the passage's
 * characters. The library looks at the place again and keeps the signs that close the first part with it
 * (passage_changes.py, `cut`). */
export function splitPlaces(text: string): number[] {
  const chars = scalars(text),
    places: number[] = [];
  let last = chars.length - 1;
  while (last > 0 && !letter.test(chars[last])) last--;
  for (let at = chars.findIndex(char => letter.test(char)) + 1; at > 0 && at <= last; at++) {
    const here = chars[at],
      before = chars[at - 1];
    if (space.test(here) || closing.test(here) || joined.test(here)) continue;
    if (space.test(before) || closing.test(before)) places.push(at);
  }
  return places;
}
/** Where a selection divides its passage: after it, at the end of the syllable it ends in, or before it when no text
 * follows. Null where that leaves nothing on one side. */
export function splitPlace(text: string, {start, end}: {start: number; end: number}): number | null {
  const places = splitPlaces(text);
  return places.find(at => at >= end) ?? places.filter(at => at <= start).at(-1) ?? null;
}
/** The place to offer first: the end of the clause nearest the middle, or the syllable nearest it. */
export function likelyPlace(text: string, places = splitPlaces(text)): number | null {
  const chars = scalars(text),
    ends = places.filter(at => {
      let before = at - 1;
      while (before > 0 && space.test(chars[before])) before--;
      return clause.test(chars[before]);
    });
  return (
    [...(ends.length ? ends : places)].sort(
      (a, b) => Math.abs(a - chars.length / 2) - Math.abs(b - chars.length / 2)
    )[0] ?? null
  );
}

/** Where a text's divisions are after an edit: one in what was replaced is gone, one after it moves along. */
export function moveCuts(before: string, after: string, cuts: number[]): number[] {
  const a = Array.from(before),
    b = Array.from(after),
    most = Math.min(a.length, b.length);
  let start = 0,
    end = 0;
  while (start < most && a[start] === b[start]) start++;
  while (end < most - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  return cuts.flatMap(cut =>
    cut <= start ? [cut] : cut >= a.length - end ? [cut + b.length - a.length] : []
  );
}
