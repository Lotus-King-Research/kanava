import {button, el, input, notify} from './client';
import {
  capture,
  extractMarks,
  readText,
  renderText,
  restoreSelection,
  textOffset,
  textPoint,
  type TextSelection
} from './text';
import type {Mark} from './types';

/** Formatting never serializes markup into the canonical policy string. */
export function policyFormatting(
  node: HTMLElement,
  label: string,
  before: () => void,
  changed: () => void,
  composing: () => boolean
) {
  const controls = el('div', 'panel-actions policy-formatting');
  controls.role = 'toolbar';
  controls.setAttribute('aria-label', `Format ${label}`);
  let remembered: TextSelection | null = null,
    rememberedText = '';
  const control = (name: string, action: () => void) => {
    const value = button(name, action, 'quiet');
    value.setAttribute('aria-label', `${name} ${label}`);
    return value;
  };
  const apply = (kind: Mark['kind'] | 'clear', href: string | null = null) => {
    if (composing() || !node.isConnected) return;
    const captured = capture(node),
      selected = captured ?? remembered;
    if (!captured && remembered && readText(node) !== rememberedText) {
      notify('The selected prose changed. Select the text again before formatting.');
      return;
    }
    if (!selected || selected.start === selected.end) {
      notify('Select the prose to format.');
      return;
    }
    if (kind === 'link' && (!href || !/^(https?:|mailto:)/i.test(href))) {
      notify('Use an http, https or mailto link.');
      return;
    }
    if (!captured && selected) {
      node.focus();
      restoreSelection(node, selected);
    }
    before();
    const native = getSelection();
    const backwards =
      !!native?.anchorNode &&
      node.contains(native.anchorNode) &&
      !!native.focusNode &&
      textOffset(node, native.anchorNode, native.anchorOffset) >
        textOffset(node, native.focusNode, native.focusOffset);
    const text = readText(node),
      marks = extractMarks(node);
    const covered = marks.some(m => m.kind === kind && m.start <= selected.start && m.end >= selected.end);
    const next = marks.flatMap(mark => {
      if (
        (kind !== 'clear' && mark.kind !== kind) ||
        mark.end <= selected.start ||
        mark.start >= selected.end
      )
        return [mark];
      const pieces: Mark[] = [];
      if (mark.start < selected.start) pieces.push({...mark, end: selected.start});
      if (mark.end > selected.end) pieces.push({...mark, start: selected.end});
      return pieces;
    });
    if (kind !== 'clear' && (kind === 'link' || !covered))
      next.push({start: selected.start, end: selected.end, kind, href});
    renderText(node, text, next);
    if (/[\r\n]$/.test(text)) node.append(el('br'));
    node.focus();
    restoreSelection(node, selected);
    if (backwards)
      getSelection()?.setBaseAndExtent(...textPoint(node, selected.end), ...textPoint(node, selected.start));
    changed();
    remembered = selected;
  };
  const bold = control('Bold', () => apply('bold'));
  const italic = control('Italic', () => apply('italic'));
  const linkBox = el('div', 'panel-actions');
  linkBox.hidden = true;
  const address = input('', 'https://…');
  address.setAttribute('aria-label', `Link URL ${label}`);
  const link = control('Link', () => {
    if (composing()) return;
    remembered = capture(node);
    rememberedText = readText(node);
    linkBox.hidden = false;
    address.focus();
  });
  linkBox.append(
    address,
    button(
      `Apply link ${label}`,
      () => {
        apply('link', address.value);
        linkBox.hidden = true;
      },
      'quiet'
    )
  );
  const clear = control('Clear formatting', () => apply('clear'));
  for (const control of [bold, italic, link, clear])
    control.addEventListener('mousedown', event => event.preventDefault());
  controls.append(bold, italic, link, clear, linkBox);
  node.addEventListener('keydown', event => {
    if (event.isComposing || composing() || !(event.metaKey || event.ctrlKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (!['b', 'i', 'k'].includes(key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (key === 'k') link.click();
    else apply(key === 'b' ? 'bold' : 'italic');
  });
  node.addEventListener('beforeinput', event => {
    const kind = (event as InputEvent).inputType;
    if (kind !== 'formatBold' && kind !== 'formatItalic') return;
    event.preventDefault();
    if (!composing()) apply(kind === 'formatBold' ? 'bold' : 'italic');
  });
  return controls;
}
