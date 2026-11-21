import {el} from './client';
import {groups, mac, type Commands} from './commands';
const mod = mac ? '⌘' : 'Ctrl+';
/** Keys that belong to a surface rather than to a command. */
const surfaces: [string, [string, string][]][] = [
  ['Writing a translation', [
    ['Enter / ⇧Enter', 'Next passage / a line break'], ['↑ / ↓ at the first or last line', 'Previous / next passage'],
    [`${mod}Z / ${mod}⇧Z`, 'Undo / redo'], [`${mod}B / ${mod}I`, 'Bold / italic'], [`${mod}K with a selection`, 'Link'], ['Esc', 'Leave the text for passage level'],
  ]],
  ['Word boundaries (on the Tibetan line)', [['Space / Backspace', 'Split / join words'], [`${mod}↵`, 'Save'], ['Esc', 'Close']]],
  ['Lists, tabs and chips', [['← / →', 'Previous / next tab, chip or tool'], ['↑ / ↓ in Search or a result list', 'Previous / next item'], ['Esc', 'Close the dialog, view or inspector']]],
];

/** Every command with its keys, from the same registry the palette lists. */
export function keyboardHelp(commands: Commands, modal: HTMLElement) {
  modal.classList.add('shortcut-help');
  // How search fits together: one Search (⌘P puts places first), Find in this text, and the whole project in its own place.
  const model = el('dl', 'shortcut-list search-model');
  for (const [keys, text] of [
    [`${mod}K`, 'Search: this text’s passages, projects, glossary terms, notes and every command'],
    [`${mod}P`, 'Search, with passages and projects before commands'],
    [`${mod}F`, 'Find in text: show only this text’s passages that contain the words'],
    [`${mod}⇧F`, 'Search the whole project: exact text in every edition, earlier Tibetan text and note'],
  ]) model.append(el('dt', '', keys), el('dd', '', text));
  const intro = el('section', 'shortcut-section'); intro.setAttribute('aria-label', 'Searching'); intro.append(el('h3', 'pane-section-label', 'Searching'), model);
  modal.append(intro, el('p', 'muted', 'Shortcuts wait for text composition to finish.'));
  const table = (title: string, rows: [string, string][]) => {
    const section = el('section', 'shortcut-section'), list = el('dl', 'shortcut-list');
    for (const [keys, description] of rows) list.append(el('dt', '', keys), el('dd', '', description));
    section.append(el('h3', 'pane-section-label', title), list); modal.append(section);
  };
  for (const group of groups) {
    const rows = commands.every().filter(command => command.group === group && commands.keysOf(command.id)).map(command => [commands.keysOf(command.id), command.title] as [string, string]);
    if (rows.length) table(group, rows);
  }
  for (const [title, rows] of surfaces) table(title, rows);
}
