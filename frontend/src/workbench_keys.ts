import {dialog, el, report} from './client';

export interface WorkbenchCommands {
  research: () => Promise<void>; alignment: () => Promise<void>;
  appearance: () => Promise<void>; ready: () => Promise<void>; tools: () => Promise<void>;
  unresolved: (direction: number) => Promise<void>;
  mapping: (direction: number) => void;
}
const rows = [
  ['Ctrl/⌘ + Alt + R', 'Open Words, with its AI commands, for the selection'],
  ['Ctrl/⌘ + Alt + M', 'Open the active passage’s alignment in Words'],
  ['Ctrl/⌘ + Alt + ,', 'Open appearance settings'],
  ['Ctrl/⌘ + Alt + Enter', 'Mark the active passage Ready or reopen its review'],
  ['← / → on the inspector’s tabs', 'Previous / next tab: Review, Words, Notes, History'],
  ['← / → on the inspector’s edge', 'Widen / narrow the inspector; Shift for larger steps, Home / End for the limits'],
  ['Esc', 'Close the inspector, or leave the Glossary or Guidelines view for the same place in the text'],
  ['Ctrl/⌘ + Alt + P', 'Move to the active passage’s tools; ← / → between them, Esc back to the text'],
  ['Space / Backspace', 'Split / join Tibetan words while editing word boundaries; Ctrl/⌘ + Enter saves, Esc closes'],
  ['Ctrl/⌘ + Alt + ↑ / ↓', 'Previous / next unresolved passage'],
  ['Ctrl/⌘ + Alt + ← / →', 'Previous / next relationship while Alignment is open'],
  ['Ctrl/⌘ + Alt + Y / N', 'Accept / decline the focused suggestion card'],
  ['Ctrl/⌘ + Z / Shift + Z', 'Undo / redo in the active editing surface'],
  ['Ctrl/⌘ + B / I / K', 'Bold / italic / link in supported prose editors'],
  ['Ctrl/⌘ + S', 'Flush durable drafts and appearance preferences'],
  ['Enter / Shift + Enter', 'Next translation passage / insert a line break'],
];
export function keyboardHelp() {
  const modal = dialog('Keyboard shortcuts');
  modal.append(el('p', 'muted', 'Commands wait for composition to finish. Suggestion decisions require a focused card; Ready remains your explicit editorial action.'));
  for (const [keys, description] of rows) {const item = el('p');item.append(el('strong', '', keys), document.createTextNode(` — ${description}`));modal.append(item);}
}

export function workbenchKey(event: KeyboardEvent, commands: WorkbenchCommands) {
  if (event.defaultPrevented || event.isComposing || !(event.metaKey || event.ctrlKey) || !event.altKey) return false;
  const target = event.target instanceof HTMLElement ? event.target : null, key = event.key.toLowerCase();
  if (target?.closest('[data-policy-field], .phonetic-editing, .glossary-pane, .thread-pane, .version-inspector, .words-lookup, dialog') && key !== ',') return false;
  const decisions: Record<string, string> = {y: 'Accept', n: 'Decline'};
  if (key in decisions) {
    const card = target?.closest('.suggestion');
    const button = [...(card?.querySelectorAll('button') ?? [])].find(node => node.textContent === decisions[key]);
    if (!button || button.disabled || button.closest('[hidden], [inert]')) return false;
    event.preventDefault(); if (!event.repeat) button.click(); return true;
  }
  const action = key === 'r' ? commands.research : key === 'm' ? commands.alignment : key === ',' ? commands.appearance : key === 'enter' ? commands.ready : key === 'p' ? commands.tools : null;
  if (action) {event.preventDefault(); if (!event.repeat) void action().catch(report); return true;}
  if (key === 'arrowup' || key === 'arrowdown') {
    event.preventDefault(); void commands.unresolved(key === 'arrowdown' ? 1 : -1).catch(report); return true;
  }
  if (key === 'arrowleft' || key === 'arrowright') {
    event.preventDefault(); commands.mapping(key === 'arrowright' ? 1 : -1); return true;
  }
  return false;
}
