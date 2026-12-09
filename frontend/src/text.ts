import type {Mark} from './types';
export const scalars = (text: string) => Array.from(text);
export function scalarToUtf16(text: string, offset: number) {
  return scalars(text).slice(0, offset).join('').length;
}
export function utf16ToScalar(text: string, offset: number) {
  return scalars(text.slice(0, offset)).length;
}
type Point = [Node, number];
interface Run {
  text: string;
  start: Point;
  end: Point;
  owner: Node;
}
const isBlock = (node: Node) => node instanceof HTMLElement && ['DIV', 'P'].includes(node.tagName);
// One canonical stream for storage, formatting and selections. Native contenteditable
// uses block wrappers and a trailing placeholder BR; neither is literal source text.
function textRuns(root: Node): Run[] {
  const runs: Run[] = [];
  function walk(node: Node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.textContent ?? '';
      if (text) runs.push({text, start: [node, 0], end: [node, text.length], owner: node});
      return;
    }
    if (node instanceof HTMLBRElement) {
      let last: Node = node;
      while (last !== root && !last.nextSibling && last.parentNode && !isBlock(last.parentNode))
        last = last.parentNode;
      if (
        node !== root &&
        !last.nextSibling &&
        (last.parentNode === root || (last.parentNode && isBlock(last.parentNode)))
      )
        return;
      const parent = node.parentNode;
      const index = parent ? [...parent.childNodes].indexOf(node) : 0;
      runs.push({
        text: '\n',
        start: parent ? [parent, index] : [node, 0],
        end: parent ? [parent, index + 1] : [node, 0],
        owner: node
      });
      return;
    }
    [...node.childNodes].forEach((child, index, children) => {
      if (index && (isBlock(child) || isBlock(children[index - 1])))
        runs.push({text: '\n', start: [node, index], end: [child, 0], owner: node});
      walk(child);
    });
  }
  walk(root);
  return runs;
}
export function readText(root: Node): string {
  return textRuns(root)
    .map(run => run.text)
    .join('');
}
export function textOffset(root: Node, node: Node, offset: number): number {
  const end = document.createRange();
  end.setStart(node, offset);
  end.collapse(true);
  let cursor = 0;
  for (const run of textRuns(root)) {
    if (run.owner === node && node.nodeType === Node.TEXT_NODE)
      return cursor + utf16ToScalar(run.text, offset);
    if (end.comparePoint(...run.end) > 0) break;
    cursor += scalars(run.text).length;
  }
  return cursor;
}
export function textPoint(root: Node, offset: number): Point {
  const runs = textRuns(root);
  offset = Math.max(0, offset);
  for (const run of runs) {
    const length = scalars(run.text).length;
    if (offset < length)
      return run.owner.nodeType === Node.TEXT_NODE ? [run.owner, scalarToUtf16(run.text, offset)] : run.start;
    offset -= length;
  }
  return runs.at(-1)?.end ?? [root, root.childNodes.length];
}
export interface TextSelection {
  start: number;
  end: number;
  text: string;
}
export function capture(root: HTMLElement): TextSelection | null {
  const selection = window.getSelection();
  if (!selection?.rangeCount || !root.contains(selection.anchorNode) || !root.contains(selection.focusNode))
    return null;
  const range = selection.getRangeAt(0);
  const start = textOffset(root, range.startContainer, range.startOffset),
    end = textOffset(root, range.endContainer, range.endOffset);
  return {start, end, text: scalars(readText(root)).slice(start, end).join('')};
}
export function restoreSelection(root: HTMLElement, selected: TextSelection) {
  const range = document.createRange();
  range.setStart(...textPoint(root, selected.start));
  range.setEnd(...textPoint(root, selected.end));
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
}
// Insert the clipboard string itself: execCommand normalizes CR/LF and may
// discard trailing empty paragraphs before the original source is retained.
export function insertPlainText(root: HTMLElement, text: string) {
  const selection = getSelection();
  const range = selection?.rangeCount ? selection.getRangeAt(0).cloneRange() : document.createRange();
  if (!selection?.rangeCount || !root.contains(range.startContainer) || !root.contains(range.endContainer)) {
    range.selectNodeContents(root);
    range.collapse(false);
  }
  range.deleteContents();
  const inserted = document.createTextNode(text);
  range.insertNode(inserted);
  range.setStart(inserted, text.length);
  range.collapse(true);
  selection?.removeAllRanges();
  selection?.addRange(range);
  root.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertFromPaste', data: text}));
}
export function renderText(root: HTMLElement, text: string, marks: Mark[] = []) {
  const chars = scalars(text),
    cuts = new Set([0, chars.length]);
  marks.forEach(m => {
    cuts.add(m.start);
    cuts.add(m.end);
  });
  const points = [...cuts].sort((a, b) => a - b);
  const fragment = document.createDocumentFragment();
  for (let i = 1; i < points.length; i++) {
    const start = points[i - 1],
      end = points[i];
    let node: Node = document.createTextNode(chars.slice(start, end).join(''));
    for (const mark of marks.filter(m => m.start <= start && m.end >= end)) {
      const wrapper = document.createElement(
        mark.kind === 'bold' ? 'strong' : mark.kind === 'italic' ? 'em' : 'a'
      );
      if (wrapper instanceof HTMLAnchorElement && mark.href && /^(https?:|mailto:)/i.test(mark.href)) {
        wrapper.href = mark.href;
        wrapper.rel = 'noopener noreferrer';
      }
      wrapper.append(node);
      node = wrapper;
    }
    fragment.append(node);
  }
  root.replaceChildren(fragment);
}
export function extractMarks(root: HTMLElement): Mark[] {
  const groups = new Map<string, Mark[]>();
  let cursor = 0;
  for (const run of textRuns(root)) {
    const end = cursor + scalars(run.text).length;
    const seen = new Set<string>();
    for (let node: Node | null = run.owner; node; node = node.parentNode) {
      if (node instanceof HTMLElement) {
        const kind = ['STRONG', 'B'].includes(node.tagName)
          ? 'bold'
          : ['EM', 'I'].includes(node.tagName)
            ? 'italic'
            : node.tagName === 'A'
              ? 'link'
              : null;
        if (kind) {
          const href = node instanceof HTMLAnchorElement ? node.getAttribute('href') : null;
          const key = JSON.stringify([kind, href]);
          if (!seen.has(key)) {
            seen.add(key);
            const group = groups.get(key) ?? [];
            const last = group.at(-1);
            if (last?.end === cursor) last.end = end;
            else group.push({start: cursor, end, kind, href});
            groups.set(key, group);
          }
        }
      }
      if (node === root) break;
    }
    cursor = end;
  }
  return [...groups.values()]
    .flat()
    .sort((a, b) => a.start - b.start || a.end - b.end || a.kind.localeCompare(b.kind));
}
