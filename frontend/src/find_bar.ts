import {button, el, input} from './client';
import {count} from './labels';
import {iconButton} from './navigation_icons';
import {passageFilters} from './passage_state';

/** One scope model for finding in the text and searching the whole project. */
export const scopes = [
  ['all', 'All'],
  ['source', 'Tibetan'],
  ['target', 'Translation'],
  ['annotations', 'Notes']
] as const;
export interface Find {
  query: string;
  scope: string;
  filter: string;
}

/** A row of chips that is one radio group: a single tab stop; the arrow keys move and choose. */
export function chips(
  label: string,
  values: readonly (readonly [string, string])[],
  current: string,
  choose: (value: string) => void
) {
  const group = el('div', 'chip-group');
  group.setAttribute('role', 'radiogroup');
  group.setAttribute('aria-label', label);
  const items = values.map(([value, text]) => {
    const chip = button(
      '',
      () => {
        set(value);
        choose(value);
      },
      'chip'
    );
    chip.setAttribute('role', 'radio');
    chip.dataset.value = value;
    chip.setAttribute('aria-label', text);
    chip.append(el('span', 'chip-label', text), el('span', 'chip-count'));
    return chip;
  });
  const set = (value: string) => {
    for (const chip of items) {
      const on = chip.dataset.value === value;
      chip.setAttribute('aria-checked', String(on));
      chip.tabIndex = on ? 0 : -1;
    }
  };
  group.addEventListener('keydown', event => {
    const at = items.indexOf(document.activeElement as HTMLButtonElement),
      step = ['ArrowRight', 'ArrowDown'].includes(event.key)
        ? 1
        : ['ArrowLeft', 'ArrowUp'].includes(event.key)
          ? -1
          : 0;
    if (at < 0 || !step) return;
    event.preventDefault();
    const next = items[(at + step + items.length) % items.length];
    next.focus();
    next.click();
  });
  group.append(...items);
  set(current);
  const count = (value: string, amount: number) => {
    const chip = items.find(item => item.dataset.value === value);
    if (!chip) return;
    chip.querySelector('.chip-count')!.textContent = amount.toLocaleString();
    chip.dataset.empty = String(!amount);
    chip.setAttribute('aria-label', `${values.find(([key]) => key === value)![1]}, ${amount}`);
  };
  return {group, set, count};
}

/** Find within the text (⌘F): the words, where to look, and which passages to show, each with its count. */
export class FindBar {
  readonly node = el('section', 'find-bar');
  readonly field = input('', 'Find in text');
  /** How many times the words occur, and which one Enter stepped to (coherence review W2). */
  readonly count = el('span', 'find-count');
  private readonly scope;
  private readonly filter;
  private timer = 0;
  constructor(
    private state: Find,
    private change: (next: Find) => void,
    private close: () => void,
    project: (query: string, scope: string) => void,
    projectKeys: string,
    private step?: (direction: number) => void
  ) {
    this.node.setAttribute('aria-label', 'Find in text');
    this.field.type = 'search';
    this.field.autocomplete = 'off';
    this.field.setAttribute('aria-label', 'Find in text');
    this.field.className = 'find-field';
    this.scope = chips('Search in', scopes, state.scope, scope => this.update({scope}));
    this.filter = chips('Show', passageFilters, state.filter, filter => this.update({filter}));
    const whole = button(
      'Project search',
      () => project(this.field.value, this.state.scope),
      'quiet find-project'
    );
    whole.setAttribute('aria-label', 'Project search');
    if (projectKeys) {
      whole.append(el('kbd', '', projectKeys));
      whole.dataset.command = 'find.project';
    }
    const top = el('div', 'find-row'),
      bottom = el('div', 'find-row find-filters');
    this.count.setAttribute('role', 'status');
    this.count.hidden = true;
    top.append(
      this.field,
      this.count,
      this.scope.group,
      whole,
      iconButton('close', 'Close find', () => this.close())
    );
    bottom.append(el('span', 'find-label', 'Show passages'), this.filter.group);
    this.node.append(top, bottom);
    this.field.value = state.query;
    // The words apply as they are typed, once an input method has finished composing them, unless the bar has closed meanwhile.
    const typed = () => {
      clearTimeout(this.timer);
      this.timer = window.setTimeout(() => {
        if (this.node.isConnected) this.update({query: this.field.value});
      }, 300);
    };
    this.field.addEventListener('input', event => {
      if (!(event as InputEvent).isComposing) typed();
    });
    this.field.addEventListener('compositionend', typed);
    this.field.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key !== 'Enter') return;
      event.preventDefault();
      clearTimeout(this.timer);
      // Words already found: Enter steps to the next occurrence, ⇧Enter to the one before. New words are found first.
      if (this.step && this.field.value === this.state.query && this.field.value)
        this.step(event.shiftKey ? -1 : 1);
      else this.update({query: this.field.value}, true);
    });
    this.node.addEventListener('keydown', event => {
      if (event.key === 'Escape' && !event.isComposing) {
        event.preventDefault();
        event.stopPropagation();
        this.close();
      }
    });
  }
  private update(patch: Partial<Find>, force = false) {
    const next = {...this.state, ...patch};
    if (
      !force &&
      next.query === this.state.query &&
      next.scope === this.state.scope &&
      next.filter === this.state.filter
    )
      return;
    this.state = next;
    this.change(next);
  }
  /** Shows a state set elsewhere: a restored view or a cleared search. */
  set(state: Find) {
    this.state = state;
    this.scope.set(state.scope);
    this.filter.set(state.filter);
    // Words still being typed stay in the field; the pending update sends them.
    if (document.activeElement !== this.field && this.field.value !== state.query) {
      clearTimeout(this.timer);
      this.field.value = state.query;
    }
  }
  /** Counts among the passages the words match; every passage is either Ready or not, so together they are all of them. */
  counts(counts: Record<string, number>) {
    for (const [value] of passageFilters)
      this.filter.count(
        value,
        value === 'all' ? (counts.not_ready ?? 0) + (counts.ready ?? 0) : (counts[value] ?? 0)
      );
  }
  focus() {
    this.field.focus({preventScroll: true});
    this.field.select();
  }
  /** "3 of 12" once Enter has stepped to one, "12 matches" before, "No matches" when the words occur nowhere shown. */
  matches(current: number, total: number) {
    this.count.hidden = !this.state.query;
    this.count.textContent = !total
      ? 'No matches'
      : current
        ? `${current} of ${total}`
        : count(total, 'match', 'matches');
  }
}
