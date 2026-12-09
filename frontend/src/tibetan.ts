/** Tibetan inside the interface (stage 6, S6). A run of Tibetan in mixed interface text is wrapped in
 * <span lang="bo">, so it takes the interface's Tibetan face, about 1.3× the Latin around it on a taller line, and
 * is announced as Tibetan: review findings, notes, relationship lists, messages. A field whose value holds Tibetan
 * is marked data-script=bo, so its box grows to fit the stacks, and passage text quoted in the interface (.tibetan)
 * is marked as Tibetan. The passages themselves are marked where they are rendered, and editors are left alone. */
const letter = /[\u0F00-\u0FFF]/u;
// Tibetan letters, and the spaces between them, as one run.
const run = /[\u0F00-\u0FFF]+(?:[\s\u00A0]+[\u0F00-\u0FFF]+)*/gu;
// Already Tibetan, text that owns its own typography, editing surfaces and anything that is not prose.
const skip =
  '[lang=bo], .tibetan, .reading-canvas, [contenteditable], script, style, textarea, input, select, option, code, kbd, svg';
const fields = 'input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=file]), textarea';

function wrap(node: Text) {
  const text = node.data,
    parent = node.parentElement;
  if (!letter.test(text) || !parent || parent.closest(skip)) return;
  const parts = document.createDocumentFragment();
  let last = 0;
  for (const match of text.matchAll(run)) {
    if (match.index > last) parts.append(text.slice(last, match.index));
    const span = document.createElement('span');
    span.lang = 'bo';
    span.textContent = match[0];
    parts.append(span);
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.append(text.slice(last));
  node.replaceWith(parts);
}

/** Marks a field whose value holds Tibetan; passage-text fields (.tibetan) already carry the text's typography. */
export function markField(field: HTMLInputElement | HTMLTextAreaElement) {
  if (field.matches('.tibetan')) return;
  if (letter.test(field.value)) field.dataset.script = 'bo';
  else delete field.dataset.script;
}

/** Passage text quoted in the interface (.tibetan) keeps the text's typography, and is announced as Tibetan. */
function announce(node: Element) {
  if (!node.hasAttribute('lang') && letter.test(node.textContent ?? '')) node.setAttribute('lang', 'bo');
}

/** Wraps the Tibetan runs under a node, and marks its fields and quoted passage text. */
export function markTibetan(root: Node) {
  if (root instanceof Text) {
    wrap(root);
    return;
  }
  if (!(root instanceof Element) && !(root instanceof DocumentFragment)) return;
  if (root instanceof Element && root.matches(fields)) {
    markField(root as HTMLInputElement);
    return;
  }
  root.querySelectorAll('.tibetan:not([lang])').forEach(announce);
  if (root instanceof Element && root.matches('.tibetan')) announce(root);
  if (root instanceof Element && root.closest(skip)) return;
  const texts: Text[] = [],
    walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: node =>
        letter.test((node as Text).data) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT
    });
  while (walker.nextNode()) texts.push(walker.currentNode as Text);
  texts.forEach(wrap);
  root.querySelectorAll<HTMLInputElement>(fields).forEach(markField);
}

/** Keeps the interface marked as it renders, and fields marked as they are typed in. The interface's Tibetan faces
 * load at once, from the file the text already uses, so the first Tibetan in a field or label is never drawn in the
 * system's face first. */
export function watchTibetan(root: HTMLElement = document.body) {
  for (const face of ["13px 'Kanava Tibetan'", "13px 'Kanava Tibetan Inline'"])
    void document.fonts.load(face, 'ཀ').catch(() => {});
  markTibetan(root);
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'characterData') {
        if (record.target instanceof Text && record.target.isConnected) wrap(record.target);
        continue;
      }
      record.addedNodes.forEach(node => {
        if (node.isConnected) markTibetan(node);
      });
    }
  }).observe(root, {childList: true, characterData: true, subtree: true});
  document.addEventListener(
    'input',
    event => {
      if (event.target instanceof HTMLElement && event.target.matches(fields))
        markField(event.target as HTMLInputElement);
    },
    true
  );
}
