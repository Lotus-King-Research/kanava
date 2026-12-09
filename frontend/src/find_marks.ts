import {readText, textPoint, utf16ToScalar} from './text';

/** Find's marks (coherence review W2): where the words occur in the passages on screen, in both scripts, drawn with the
 * CSS Custom Highlight API, so nothing in the text changes and no line moves. The current one is drawn on top. */

const sides = (scope: string) =>
  scope === 'source'
    ? ['source']
    : scope === 'target'
      ? ['target']
      : scope === 'annotations'
        ? []
        : ['source', 'target'];

/** Lowercases letters one for one, as the library's searches do (kanava/case_folding.py, #404): a character whose
 * lowercase is not one character of the same width stays, so every offset in the result is the same offset in the text. */
function fold(text: string) {
  let folded = '';
  for (const char of text) {
    const lower = char.toLowerCase();
    folded += lower.length === char.length && Array.from(lower).length === 1 ? lower : char;
  }
  return folded;
}
/** Whether case can matter to a query. Only then are texts folded: English matches in any case, and a Tibetan query,
 * which has no case, matches exactly, tsheg included. */
const cased = (query: string) => query.toLowerCase() !== query.toUpperCase();

/** The ranges of every occurrence in one passage, its Tibetan first and then its translation, as the library counts them. */
export function findRanges(row: Element, query: string, scope: string): Range[] {
  const ranges: Range[] = [];
  if (!query) return ranges;
  const read = cased(query) ? fold : (text: string) => text,
    needle = read(query);
  for (const side of sides(scope)) {
    const node = row.querySelector<HTMLElement>(`[data-side="${side}"], [data-reader-part="${side}"]`);
    if (!node) continue;
    // A match in the folded text is the same span of the text itself.
    const text = readText(node),
      hay = read(text);
    for (let at = hay.indexOf(needle); at >= 0; at = hay.indexOf(needle, at + needle.length)) {
      const range = document.createRange();
      range.setStart(...textPoint(node, utf16ToScalar(text, at)));
      range.setEnd(...textPoint(node, utf16ToScalar(text, at + needle.length)));
      ranges.push(range);
    }
  }
  return ranges;
}

const available = () => typeof Highlight !== 'undefined' && !!CSS.highlights;

/** Marks every occurrence in the passages on screen; none without words. */
export function markFinds(root: Element, query: string, scope: string) {
  if (!available()) return;
  if (!query) {
    CSS.highlights.delete('kanava-find');
    CSS.highlights.delete('kanava-find-current');
    return;
  }
  const ranges = [...root.querySelectorAll('[data-segment]')].flatMap(row => findRanges(row, query, scope));
  CSS.highlights.set('kanava-find', new Highlight(...ranges));
}

/** Marks the occurrence Find stepped to. */
export function markCurrent(range: Range | null) {
  if (!available()) return;
  if (range) CSS.highlights.set('kanava-find-current', new Highlight(range));
  else CSS.highlights.delete('kanava-find-current');
}
