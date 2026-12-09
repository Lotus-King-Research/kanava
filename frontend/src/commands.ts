import {report} from './client';

/** Every command Kanava offers, in one registry. The command palette lists it, the keyboard
 * reaches it, tooltips teach its shortcut, and the Keyboard shortcuts dialog is generated from it. */
export const mac = /Mac|iPhone|iPad/.test(navigator.platform);

/** A key chord. `mod` is ⌘ on a Mac and Ctrl elsewhere; with Alt, either is accepted, as before.
 * `key` is a KeyboardEvent key ('ArrowDown', 'Enter', 'F6', a letter) or a code for punctuation ('BracketLeft'). */
export interface Chord {
  key: string;
  mod?: boolean;
  alt?: boolean;
  shift?: boolean;
}
export type Group =
  | 'Go'
  | 'Search'
  | 'Passage'
  | 'Edit'
  | 'View'
  | 'Text'
  | 'Project'
  | 'Library'
  | 'Settings'
  | 'Help';
/** The order groups appear in, in the palette and the shortcuts dialog. */
export const groups: Group[] = [
  'Go',
  'Passage',
  'Search',
  'Edit',
  'Text',
  'View',
  'Project',
  'Library',
  'Settings',
  'Help'
];
export interface Command {
  id: string;
  title: string;
  group: Group;
  /** Chords that run the command anywhere in the text view. */
  chords?: Chord[];
  /** Keys shown for commands bound elsewhere: navigation mode, the focused card or tool bar. */
  keys?: string;
  /** Other words a person might search for. */
  aliases?: string[];
  /** A second line in the palette, such as the source edition in use. */
  detail?: () => string;
  /** Whether the command applies now; unavailable commands are left out of the palette. */
  when?: () => boolean;
  /** Whether a chord also works over a full-screen view. */
  anywhere?: boolean;
  run: (via: {keyboard: boolean}) => unknown;
}

const names: Record<string, string> = {
  ArrowUp: '↑',
  ArrowDown: '↓',
  ArrowLeft: '←',
  ArrowRight: '→',
  Enter: '↵',
  Escape: 'Esc',
  BracketLeft: '[',
  BracketRight: ']',
  Comma: ',',
  Period: '.',
  Slash: '/',
  Equal: '=',
  Minus: '−',
  Digit0: '0',
  Space: 'Space'
};
const characters: Record<string, string> = {
  BracketLeft: '[',
  BracketRight: ']',
  Comma: ',',
  Period: '.',
  Slash: '/',
  Equal: '=',
  Minus: '-',
  Digit0: '0'
};
const label = (key: string) => names[key] ?? (key.length === 1 ? key.toUpperCase() : key);
/** A chord as the platform writes it: ⌘⌥↓ on a Mac, Ctrl+Alt+↓ elsewhere. */
export function display(chord: Chord) {
  if (mac)
    return (chord.mod ? '⌘' : '') + (chord.alt ? '⌥' : '') + (chord.shift ? '⇧' : '') + label(chord.key);
  return [chord.mod && 'Ctrl', chord.alt && 'Alt', chord.shift && 'Shift', label(chord.key)]
    .filter(Boolean)
    .join('+');
}
/** A chord in aria-keyshortcuts form, with both modifier spellings where either works. */
export function aria(chord: Chord) {
  const key = characters[chord.key] ?? (chord.key.length === 1 ? chord.key.toUpperCase() : chord.key);
  const rest = [chord.alt && 'Alt', chord.shift && 'Shift', key].filter(Boolean).join('+');
  if (!chord.mod) return rest;
  return (chord.alt ? ['Control', 'Meta'] : [mac ? 'Meta' : 'Control'])
    .map(mod => `${mod}+${rest}`)
    .join(' ');
}
export function matches(event: KeyboardEvent, chord: Chord) {
  // Without Alt, ⌘ alone on a Mac: Ctrl+F, Ctrl+P and Ctrl+K move the caret there.
  const any = event.metaKey || event.ctrlKey,
    mod = chord.alt ? any : mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  if ((chord.mod ? !mod : any) || !!chord.alt !== event.altKey || !!chord.shift !== event.shiftKey)
    return false;
  if (chord.key.length === 1)
    return (
      event.key.toLowerCase() === chord.key ||
      (event.altKey && event.code === 'Key' + chord.key.toUpperCase())
    );
  return (
    event.key === chord.key ||
    event.code === chord.key ||
    (characters[chord.key] !== undefined && event.key === characters[chord.key])
  );
}

export class Commands {
  private readonly all = new Map<string, Command>();
  add(...commands: Command[]) {
    for (const command of commands) this.all.set(command.id, command);
  }
  get(id: string) {
    return this.all.get(id);
  }
  /** The commands that apply now, in registration order. */
  available() {
    return [...this.all.values()].filter(command => !command.when || command.when());
  }
  every() {
    return [...this.all.values()];
  }
  /** The first way to reach a command from the keyboard, for tooltips and the palette. */
  shortcut(id: string) {
    const command = this.all.get(id);
    return command?.chords?.length ? display(command.chords[0]) : (command?.keys ?? '');
  }
  /** Every way to reach a command from the keyboard, for the palette and the shortcuts dialog. */
  keysOf(id: string) {
    const command = this.all.get(id);
    return [...(command?.chords ?? []).map(display), ...(command?.keys ? [command.keys] : [])].join(' · ');
  }
  async run(id: string, keyboard = false) {
    const command = this.all.get(id);
    if (command && (!command.when || command.when())) await command.run({keyboard});
  }
  /** Runs the command whose chord this is. Returns whether one ran. */
  handle(event: KeyboardEvent, fullscreen: boolean) {
    for (const command of this.all.values()) {
      if (
        !command.chords?.some(chord => matches(event, chord)) ||
        (fullscreen && !command.anywhere) ||
        (command.when && !command.when())
      )
        continue;
      event.preventDefault();
      if (!event.repeat) void Promise.resolve(command.run({keyboard: true})).catch(report);
      return true;
    }
    return false;
  }
  /** Marks a control as the command's: its tooltip shows the shortcut and the palette-coverage check can find it. */
  bind(control: HTMLElement, id: string) {
    const command = this.all.get(id);
    control.dataset.command = id;
    if (!command) return control;
    const shortcut = this.shortcut(id);
    if (shortcut) control.dataset.shortcut = shortcut;
    else delete control.dataset.shortcut;
    if (command.chords?.length) control.setAttribute('aria-keyshortcuts', command.chords.map(aria).join(' '));
    return control;
  }
}
