import {dialog, el} from './client';
import {groups, mac, type Commands} from './commands';
const mod = mac ? '⌘' : 'Ctrl+';
/** Keys that belong to a surface rather than to a command. */
const surfaces: [string, [string, string][]][] = [
  ['Writing a translation', [
    ['Enter / ⇧Enter', 'Next passage / a line break'], ['↑ / ↓ at the first or last line', 'Previous / next passage'],
    [`${mod}Z / ${mod}⇧Z`, 'Undo / redo'], [`${mod}B / ${mod}I`, 'Bold / italic'], [`${mod}K with a selection`, 'Link'], ['Esc', 'Leave the text for passage level'],
  ]],
  ['Word boundaries (on the Tibetan line)', [['Space / Backspace', 'Split / join words'], [`${mod}↵`, 'Save'], ['Esc', 'Close']]],
  ['Lists, tabs and chips', [['← / →', 'Previous / next tab, chip or tool'], ['↑ / ↓ in the palette or a result list', 'Previous / next item'], ['Esc', 'Close the dialog, view or inspector']]],
];

/** Every command with its keys, from the same registry the palette lists. */
export function keyboardHelp(commands: Commands) {
  const modal = dialog('Keyboard shortcuts', true); modal.classList.add('shortcut-help');
  modal.append(el('p', 'muted', `${mod}K lists every command. Shortcuts wait for composition to finish, and Ready is always your own decision.`));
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
