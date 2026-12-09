import {el} from './client';
import {policyFormatting} from './policy_formatting';
import type {Mark} from './types';
import {beginPolicyComposition, endPolicyComposition} from './policy_drafts';
import {
  capture,
  extractMarks,
  insertPlainText,
  readText,
  renderText,
  restoreSelection,
  scalarToUtf16,
  textOffset,
  textPoint,
  utf16ToScalar
} from './text';
import type {PolicyFocus, PolicyPath} from './policy_history';

export function policyFocus(node: HTMLElement, path: PolicyPath): PolicyFocus {
  if (node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement)
    return {
      path,
      start: node.selectionStart === null ? undefined : utf16ToScalar(node.value, node.selectionStart),
      end: node.selectionEnd === null ? undefined : utf16ToScalar(node.value, node.selectionEnd),
      direction: node.selectionDirection ?? undefined
    };
  const selection = capture(node),
    native = getSelection();
  return {
    path,
    start: selection?.start,
    end: selection?.end,
    direction:
      selection &&
      native?.anchorNode &&
      native.focusNode &&
      textOffset(node, native.anchorNode, native.anchorOffset) >
        textOffset(node, native.focusNode, native.focusOffset)
        ? 'backward'
        : 'forward'
  };
}
export function restorePolicyFocus(root: HTMLElement, focus: PolicyFocus) {
  let node = [...root.querySelectorAll<HTMLElement>('[data-policy-field]')].find(
    n => n.dataset.policyField === JSON.stringify(focus.path)
  );
  if (!node && focus.path[0] === 'entries')
    node = [...root.querySelectorAll<HTMLElement>('[data-policy-field]')].find(
      n => n.dataset.policyField === JSON.stringify(['entries'])
    );
  if (!node) return;
  for (let parent = node.parentElement; parent && parent !== root; parent = parent.parentElement)
    if (parent instanceof HTMLDetailsElement) parent.open = true;
  node.focus();
  if (focus.start !== undefined && focus.end !== undefined) {
    if (node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement) {
      if (node.selectionStart !== null)
        node.setSelectionRange(
          scalarToUtf16(node.value, focus.start),
          scalarToUtf16(node.value, focus.end),
          focus.direction
        );
    } else if (node.isContentEditable) {
      restoreSelection(node, {start: focus.start, end: focus.end, text: ''});
      if (focus.direction === 'backward')
        getSelection()?.setBaseAndExtent(...textPoint(node, focus.end), ...textPoint(node, focus.start));
    }
  }
  node.scrollIntoView({block: 'nearest'});
}
function insertPolicyText(node: HTMLElement, text: string) {
  const current = readText(node),
    end = Array.from(current).length;
  const selection = capture(node) ?? {start: end, end, text: ''};
  // Keep a trailing rendering BR outside the canonical selection. Inserting
  // after it would turn a placeholder into an extra literal newline.
  if (!current) node.replaceChildren();
  restoreSelection(node, selection);
  insertPlainText(node, text);
}
function retainTrailingLine(node: HTMLElement, text: string) {
  const last = node.lastChild;
  // Native rich editing can end in a block with its own caret placeholder.
  // Adding a sibling BR after that block would become a canonical newline.
  if (
    node.isContentEditable &&
    /[\r\n]$/.test(text) &&
    !(last instanceof HTMLElement && ['BR', 'DIV', 'P'].includes(last.tagName))
  )
    node.append(el('br'));
}
export function policyProse(text: string, placeholder = '', marks: Mark[] = []) {
  const node = el('div', 'guideline-editor policy-prose editable');
  node.contentEditable = 'true';
  node.role = 'textbox';
  node.ariaMultiLine = 'true';
  renderText(node, text, marks);
  if (/[\r\n]$/.test(text)) node.append(el('br'));
  node.dataset.placeholder = placeholder;
  return node;
}
export function bindPolicyText(
  node: HTMLElement,
  path: PolicyPath,
  update: (text: string, before: PolicyFocus, after: PolicyFocus, group?: string, marks?: Mark[]) => void,
  flush: () => void,
  richLabel?: string
) {
  node.dataset.policyField = JSON.stringify(path);
  const binding = crypto.randomUUID();
  let composing = false,
    before = policyFocus(node, path),
    burst = 0,
    inputType = '';
  const changed = () => {
    const text =
      node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement ? node.value : readText(node);
    retainTrailingLine(node, text);
    update(
      text,
      before,
      policyFocus(node, path),
      ['insertText', 'deleteContentBackward', 'deleteContentForward'].includes(inputType)
        ? `${binding}:${burst}:${inputType}`
        : undefined,
      richLabel ? extractMarks(node) : undefined
    );
  };
  node.addEventListener('beforeinput', event => {
    if (!composing) {
      before = policyFocus(node, path);
      inputType = (event as InputEvent).inputType;
      if (node.isContentEditable && ['insertParagraph', 'insertLineBreak'].includes(inputType)) {
        event.preventDefault();
        insertPolicyText(node, '\n');
      }
    }
  });
  node.addEventListener('compositionstart', () => {
    before = policyFocus(node, path);
    composing = true;
    inputType = '';
    burst++;
    beginPolicyComposition(node);
  });
  node.addEventListener('compositionend', () => {
    composing = false;
    try {
      changed();
    } finally {
      endPolicyComposition(node);
    }
  });
  node.addEventListener('input', event => {
    if (!composing && !(event as InputEvent).isComposing) changed();
  });
  if (richLabel) {
    const controls = policyFormatting(
      node,
      richLabel,
      () => {
        before = policyFocus(node, path);
        inputType = '';
        burst++;
      },
      changed,
      () => composing
    );
    queueMicrotask(() => {
      if (node.isConnected) node.after(controls);
    });
  }
  node.addEventListener('drop', event => {
    if (!richLabel) return;
    event.preventDefault();
    if (composing) return;
    before = policyFocus(node, path);
    inputType = 'insertFromDrop';
    insertPolicyText(node, (event as DragEvent).dataTransfer?.getData('text/plain') ?? '');
  });
  node.addEventListener('pointerdown', () => {
    burst++;
  });
  node.addEventListener('keydown', event => {
    if (
      ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'].includes(
        event.key
      )
    )
      burst++;
  });
  node.addEventListener('focus', () => {
    burst++;
    before = policyFocus(node, path);
  });
  node.addEventListener('blur', () => {
    burst++;
    if (!composing) flush();
  });
  if (!(node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement))
    node.addEventListener('paste', event => {
      event.preventDefault();
      if (composing) return;
      before = policyFocus(node, path);
      inputType = 'insertFromPaste';
      insertPolicyText(node, (event as ClipboardEvent).clipboardData?.getData('text/plain') ?? '');
    });
}
