import type {Mark} from './types';
export const scalars = (text: string) => Array.from(text);
export function scalarToUtf16(text: string, offset: number) { return scalars(text).slice(0, offset).join('').length; }
export function utf16ToScalar(text: string, offset: number) { return scalars(text.slice(0, offset)).length; }
// One flat text stream: browsers' visual wrapping never becomes stored line breaks.
export function readText(root: Node): string {
  if (root.nodeType === Node.TEXT_NODE) return root.textContent ?? '';
  if (root instanceof HTMLBRElement) return '\n';
  let text = '';
  root.childNodes.forEach((child, index) => {
    const block = child instanceof HTMLElement && ['DIV', 'P'].includes(child.tagName);
    if (block && index > 0 && !text.endsWith('\n')) text += '\n';
    text += readText(child);
  });
  return text;
}
export interface TextSelection { start: number; end: number; text: string }
export function capture(root: HTMLElement): TextSelection | null {
  const selection = window.getSelection(); if (!selection?.rangeCount || !root.contains(selection.anchorNode) || !root.contains(selection.focusNode)) return null;
  const range = selection.getRangeAt(0); const before = document.createRange(); before.selectNodeContents(root); before.setEnd(range.startContainer, range.startOffset);
  const start = scalars(readText(before.cloneContents())).length;
  const content = readText(range.cloneContents()); return {start, end: start + scalars(content).length, text: content};
}
export function restoreSelection(root: HTMLElement, selected: TextSelection) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); const nodes: Text[] = []; while (walker.nextNode()) nodes.push(walker.currentNode as Text);
  const locate = (index: number): [Node, number] => { let cursor = 0; for (const n of nodes) { const length = scalars(n.data).length; if (cursor + length >= index) return [n, scalarToUtf16(n.data, index - cursor)]; cursor += length; } return [root, root.childNodes.length]; };
  const [a, ao] = locate(selected.start), [b, bo] = locate(selected.end); const range = document.createRange(); range.setStart(a, ao); range.setEnd(b, bo); const selection = window.getSelection(); selection?.removeAllRanges(); selection?.addRange(range);
}
export function renderText(root: HTMLElement, text: string, marks: Mark[] = []) {
  const chars = scalars(text), cuts = new Set([0, chars.length]); marks.forEach(m => { cuts.add(m.start); cuts.add(m.end); });
  const points = [...cuts].sort((a, b) => a - b); const fragment = document.createDocumentFragment();
  for (let i = 1; i < points.length; i++) {
    const start = points[i - 1], end = points[i]; let node: Node = document.createTextNode(chars.slice(start, end).join(''));
    for (const mark of marks.filter(m => m.start <= start && m.end >= end)) {
      const wrapper = document.createElement(mark.kind === 'bold' ? 'strong' : mark.kind === 'italic' ? 'em' : 'a');
      if (wrapper instanceof HTMLAnchorElement && mark.href && /^(https?:|mailto:)/i.test(mark.href)) { wrapper.href = mark.href; wrapper.rel = 'noopener noreferrer'; }
      wrapper.append(node); node = wrapper;
    }
    fragment.append(node);
  }
  root.replaceChildren(fragment);
}
export function extractMarks(root: HTMLElement): Mark[] {
  const marks: Mark[] = []; let cursor = 0;
  function walk(node: Node) {
    if (node.nodeType === Node.TEXT_NODE) { cursor += scalars(node.textContent ?? '').length; return; }
    if (!(node instanceof HTMLElement)) { node.childNodes.forEach(walk); return; }
    if (node.tagName === 'BR') { cursor++; return; }
    const start = cursor; node.childNodes.forEach(walk);
    const kind = ['STRONG', 'B'].includes(node.tagName) ? 'bold' : ['EM', 'I'].includes(node.tagName) ? 'italic' : node.tagName === 'A' ? 'link' : null;
    if (kind && cursor > start) marks.push({start, end: cursor, kind, href: node instanceof HTMLAnchorElement ? node.getAttribute('href') : null});
  }
  walk(root); return marks;
}
