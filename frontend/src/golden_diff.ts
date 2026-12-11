/** Where readings at a variant differ: the syllables each reading does not share with the others. The Choose view's
 * tiles and the Text view's reading cards mark the same syllables. */

/** A reading's syllables, each with the tsheg that closes it. */
export const syllables = (text: string) => text.match(/[^་]+་?|་/gu) ?? [];
const bare = (part: string) => part.replace('་', '');

/** Which syllables of each reading differ from the others. Readings of one length compare syllable by syllable; readings
 * of different lengths share what they open and close with, and everything between is marked, added syllables too. */
export function differing(split: string[][]): boolean[][] {
  if (split.every(item => item.length === split[0].length))
    return split.map(item =>
      item.map((part, index) => !split.every(other => bare(other[index]) === bare(part)))
    );
  const shortest = Math.min(...split.map(item => item.length));
  let head = 0,
    tail = 0;
  while (head < shortest && split.every(item => bare(item[head]) === bare(split[0][head]))) head++;
  const at = (item: string[], back: number) => bare(item[item.length - 1 - back]);
  while (tail < shortest - head && split.every(item => at(item, tail) === at(split[0], tail))) tail++;
  return split.map(item => item.map((_, index) => index >= head && index < item.length - tail));
}

/** The readings split into syllables, which of them differ, and whether marking says anything: only when the readings
 * share some syllables (readings with nothing in common are simply different). */
export function readingDifferences(texts: string[]) {
  const split = texts.map(text => syllables(text.replace(/\s+/gu, ' ').trim()));
  const differs = differing(split);
  return {split, differs, partial: differs.some(row => row.some(on => !on))};
}
