import {el} from './client';
import {groups, mac, type Commands} from './commands';
const mod = mac ? '⌘' : 'Ctrl+';
/** Keys that belong to a surface rather than to a command. */
const surfaces: [string, [string, string][]][] = [
  [
    'Writing a translation',
    [
      ['Enter / ⇧Enter', 'Next passage / a line break'],
      ['↑ / ↓ at the first or last line', 'Previous / next passage'],
      [`${mod}Z / ${mod}⇧Z`, 'Undo / redo'],
      [`${mod}B / ${mod}I`, 'Bold / italic'],
      [`${mod}K with a selection`, 'Link'],
      ['Esc', 'Leave the text for passage level']
    ]
  ],
  [
    'Word boundaries (on the Tibetan line)',
    [
      ['Space / Backspace', 'Split / join words'],
      [`${mod}↵`, 'Save'],
      ['Esc', 'Close']
    ]
  ],
  [
    'Golden Edition text',
    [
      ['← / →', 'Previous / next page'],
      ['J / K', 'Next / previous variant'],
      ['] / [', 'Next / previous variant to review'],
      [`${mod}↵`, 'Record the reading'],
      ['Esc in the inspector', 'Back to the text'],
      ['The page number', 'Go to a page or variant']
    ]
  ],
  [
    'Golden Edition choosing',
    [
      ['1 – 9', 'Choose that reading'],
      [`${mod}↵`, 'Record the reading and show the next']
    ]
  ],
  [
    'Lists, tabs and chips',
    [
      ['← / →', 'Previous / next tab, chip or tool'],
      ['↑ / ↓ in Search or a result list', 'Previous / next item'],
      ['Esc', 'Close the dialog, view or inspector']
    ]
  ]
];

/** Every command with its keys, from the same registry the palette lists. */
export function keyboardHelp(commands: Commands, modal: HTMLElement) {
  modal.classList.add('shortcut-help');
  // Each group once, from the registry: Search (⌘K, ⌘P, ⌘F, ⌘⇧F) is one of them.
  modal.append(el('p', 'muted', 'Shortcuts wait for text composition to finish.'));
  const table = (title: string, rows: [string, string][]) => {
    const section = el('section', 'shortcut-section'),
      list = el('dl', 'shortcut-list');
    for (const [keys, description] of rows) list.append(el('dt', '', keys), el('dd', '', description));
    section.setAttribute('aria-label', title);
    section.append(el('h3', 'pane-section-label', title), list);
    modal.append(section);
  };
  for (const group of groups) {
    const rows = commands
      .every()
      .filter(command => command.group === group && commands.keysOf(command.id))
      .map(command => [commands.keysOf(command.id), command.title] as [string, string]);
    if (rows.length) table(group, rows);
  }
  for (const [title, rows] of surfaces) table(title, rows);
}
