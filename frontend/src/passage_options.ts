import {api, button, clientId, el, operation} from './client';
import type {Draft, PassageOption, SegmentState} from './types';

/** Options, the passage inspector's first tab (passage_options.py): the other complete wordings the translator and the
 * reviewer offer for the accepted wording, as cards to choose between like the Golden Edition's readings. Resting on a
 * card, or reaching it from the keyboard, shows its wording in the passage until the pointer or focus leaves; choosing
 * one makes it the working draft, which undo steps back from. The tab holds only the options and Mark Ready. */

/** What two wordings are compared by: their words, whatever spacing is between them (passage_options.py). */
export const wording = (text: string) => text.replace(/\s+/gu, ' ').trim();

/** The tab is drawn again only when the options themselves change; the wording chosen is marked in place. */
export const optionsKey = (state: SegmentState | null) =>
  state
    ? [state.head?.pair_revision_id ?? '', ...(state.options ?? []).map(option => option.option_id)].join(' ')
    : '';

/** Take an option as the passage's working draft (POST …/options), or the accepted wording (`optionId` null), guarded by
 * the draft and revision this editor holds: a newer draft from anywhere else is refused. */
export const takeOption = (
  editionId: string,
  segmentId: number,
  optionId: string | null,
  seen: {sequence: number; revision: number}
) =>
  api<Draft>(`/editions/${editionId}/segments/${segmentId}/options`, 'POST', {
    operation_id: operation(),
    option_id: optionId,
    client_id: clientId,
    expected_sequence: seen.sequence,
    expected_parent_revision: seen.revision
  });

/** `after` in runs of words and spaces, each marked when it is not in `before`: the words a wording changes. A space
 * between two changed words is part of the change, so the change reads as one. */
export function changedWords(before: string, after: string): [string, boolean][] {
  const parts = after.match(/\s+|\S+/gu) ?? [],
    a = before.match(/\S+/gu) ?? [],
    b = parts.filter(part => /\S/u.test(part)),
    n = a.length,
    m = b.length,
    kept = new Set<number>();
  if (n * m <= 250_000) {
    const lcs = Array.from({length: n + 1}, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--)
      for (let j = m - 1; j >= 0; j--)
        lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    for (let i = 0, j = 0; i < n && j < m; ) {
      if (a[i] === b[j]) {
        kept.add(j);
        i++;
        j++;
      } else if (lcs[i + 1][j] >= lcs[i][j + 1]) i++;
      else j++;
    }
  }
  let word = 0;
  const runs = parts.map((part): [string, boolean] => [part, /\S/u.test(part) && !kept.has(word++)]);
  runs.forEach(([part], at) => {
    if (/^\s+$/u.test(part) && runs[at - 1]?.[1] && runs[at + 1]?.[1]) runs[at][1] = true;
  });
  return runs;
}

/** A wording as nodes, its changed words in `className` spans. */
export function markedWording(before: string, after: string, className: string) {
  const nodes: Node[] = [];
  for (const [part, changed] of changedWords(before, after)) {
    const last = nodes[nodes.length - 1];
    if (changed && last instanceof HTMLElement) last.textContent += part;
    else if (!changed && last instanceof Text) last.data += part;
    else nodes.push(changed ? el('span', className, part) : document.createTextNode(part));
  }
  return nodes;
}

/** What the tab asks of the workbench. */
export interface OptionsHost {
  /** The translation's language, which its wordings are set in. */
  language: string;
  /** The passage's wording as it now reads, typing included. */
  current(): string;
  /** Show a wording in the passage in place of its own, its changed words marked; null shows the passage again. */
  preview(text: string | null): void;
  /** Make an option the working draft, or (null) the accepted wording again. */
  take(optionId: string | null): Promise<void>;
}

interface Card {
  id: string | null;
  text: string;
  by: 'accepted' | 'draft' | PassageOption['by'];
  reasons: PassageOption['reasons'];
}

const sources: Record<Card['by'], string> = {
  accepted: 'As it stands',
  draft: 'Your draft',
  translator: 'Translator · AI',
  reviewer: 'Reviewer · AI',
  you: 'Your review'
};

export class OptionsPanel {
  readonly root = el('div', 'passage-options');
  private readonly list = el('div', 'option-list');
  private chosen = '';
  private resting = 0;
  private busy = false;

  constructor(
    private readonly host: OptionsHost,
    private readonly state: SegmentState
  ) {
    const options = state.options ?? [];
    if (!state.head || !options.length) {
      this.root.append(el('p', 'pane-empty', 'No other wording is offered for this passage.'));
      return;
    }
    this.list.setAttribute('role', 'radiogroup');
    this.list.setAttribute('aria-label', 'Wordings');
    this.root.append(this.list);
    // Resting on a card unfolds why it is offered; once open it stays open while the pointer is over the list, so a
    // card folding above never moves the next one under the pointer (as the Golden Edition's readings do).
    this.list.addEventListener('pointerover', event => {
      const card = event.target instanceof Element ? event.target.closest<HTMLElement>('.option-card') : null;
      if (!card || event.pointerType !== 'mouse') return;
      if (this.list.dataset.previewing !== card.dataset.key) this.show(card);
      if (card.dataset.unfolded === 'true') return;
      clearTimeout(this.resting);
      const delay = getComputedStyle(card).getPropertyValue('--reveal-delay').trim();
      this.resting = window.setTimeout(
        () => {
          if (card.matches(':hover')) card.dataset.unfolded = 'true';
        },
        delay.endsWith('ms') ? parseFloat(delay) : (parseFloat(delay) || 0) * 1000
      );
    });
    this.list.addEventListener('pointerleave', () => {
      clearTimeout(this.resting);
      for (const card of this.list.querySelectorAll<HTMLElement>('.option-card[data-unfolded]'))
        delete card.dataset.unfolded;
      // A card reached from the keyboard stays shown; one the pointer chose holds focus too, but shows nothing.
      const focused = document.activeElement;
      this.show(
        focused instanceof HTMLElement && this.list.contains(focused) && focused.matches(':focus-visible')
          ? focused.closest<HTMLElement>('.option-card')
          : null
      );
    });
    this.list.addEventListener('focusin', event => {
      const card = event.target instanceof Element ? event.target.closest<HTMLElement>('.option-card') : null;
      if (card) this.show(card);
    });
    this.list.addEventListener('focusout', event => {
      if (
        !(event.relatedTarget instanceof Node && this.list.contains(event.relatedTarget)) &&
        !this.list.matches(':hover')
      )
        this.show(null);
    });
    this.list.addEventListener('keydown', event => this.key(event));
    this.render();
  }

  /** The cards: the accepted wording, the draft when it reads as none of them, then the translator's and the reviewer's. */
  private cards(): Card[] {
    const head = this.state.head!,
      current = this.host.current();
    const cards: Card[] = [
      {id: null, text: head.target_text, by: 'accepted', reasons: []},
      ...(this.state.options ?? []).map(option => ({
        id: option.option_id,
        text: option.text,
        by: option.by,
        reasons: option.reasons
      }))
    ];
    if (current.trim() && !cards.some(card => wording(card.text) === wording(current)))
      cards.splice(1, 0, {id: 'draft', text: current, by: 'draft', reasons: []});
    return cards;
  }

  private render() {
    const head = this.state.head!,
      current = wording(this.host.current()),
      focused = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>('.option-card')?.dataset
        .key;
    this.list.replaceChildren();
    this.chosen = current;
    for (const card of this.cards()) {
      const key = card.id ?? 'accepted',
        chosen = wording(card.text) === current;
      const node = el('div', 'option-card');
      node.dataset.key = key;
      node.dataset.by = card.by;
      node.dataset.chosen = String(chosen);
      const text = el('span', 'option-text');
      text.lang = this.host.language;
      text.append(...markedWording(head.target_text, card.text, 'option-differs'));
      const choice = button('', () => this.take(card), 'option-choice');
      choice.setAttribute('role', 'radio');
      choice.setAttribute('aria-checked', String(chosen));
      choice.tabIndex = chosen ? 0 : -1;
      choice.append(text);
      const about = el('div', 'option-sources');
      about.id = 'option-sources-' + crypto.randomUUID();
      choice.setAttribute('aria-describedby', about.id);
      about.append(el('span', 'option-source', sources[card.by]));
      if (card.reasons.length) {
        const more = el('div', 'option-more'),
          reasons = el('ul', 'option-reasons');
        for (const reason of card.reasons) reasons.append(el('li', 'option-reason', reason.note));
        more.append(reasons);
        about.append(more);
      }
      node.append(choice, about);
      // The whole card chooses, as its button does (which reports what fails).
      node.addEventListener('click', event => {
        if (!(event.target instanceof Element) || !event.target.closest('a, button')) choice.click();
      });
      this.list.append(node);
    }
    if (!this.list.querySelector('[aria-checked=true]'))
      this.list.querySelector<HTMLButtonElement>('.option-choice')!.tabIndex = 0;
    if (focused) this.list.querySelector<HTMLElement>(`[data-key="${focused}"] .option-choice`)?.focus();
  }

  /** The wording changed (typed, undone, or taken here): mark the card it now reads as. */
  sync() {
    if (!this.list.isConnected || wording(this.host.current()) === this.chosen) return;
    this.render();
  }

  private show(card: HTMLElement | null) {
    const key = card && card.dataset.chosen !== 'true' ? card.dataset.key! : '';
    if (this.list.dataset.previewing === key) return;
    this.list.dataset.previewing = key;
    const shown = key ? this.cards().find(item => (item.id ?? 'accepted') === key) : undefined;
    this.host.preview(shown ? shown.text : null);
  }

  private async take(card: Card) {
    if (this.busy || wording(card.text) === this.chosen || card.by === 'draft') return;
    this.busy = true;
    this.root.setAttribute('aria-busy', 'true');
    try {
      this.list.dataset.previewing = '';
      this.host.preview(null);
      await this.host.take(card.id);
    } finally {
      this.busy = false;
      this.root.removeAttribute('aria-busy');
      this.sync();
    }
  }

  /** Arrows move between the cards and show each in the passage; Space or ↵ chooses one, as does its number. */
  private key(event: KeyboardEvent) {
    const choices = [...this.list.querySelectorAll<HTMLButtonElement>('.option-choice')],
      at = choices.indexOf(document.activeElement as HTMLButtonElement);
    if (/^[1-9]$/.test(event.key) && !event.metaKey && !event.ctrlKey && !event.altKey) {
      const choice = choices[Number(event.key) - 1];
      if (!choice) return;
      event.preventDefault();
      choice.focus();
      choice.click();
      return;
    }
    const step =
      event.key === 'ArrowDown' || event.key === 'ArrowRight'
        ? 1
        : event.key === 'ArrowUp' || event.key === 'ArrowLeft'
          ? -1
          : 0;
    if (at < 0 || (!step && event.key !== 'Home' && event.key !== 'End')) return;
    event.preventDefault();
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? choices.length - 1
          : (at + step + choices.length) % choices.length;
    for (const [index, choice] of choices.entries()) choice.tabIndex = index === next ? 0 : -1;
    choices[next].focus();
  }

  dispose() {
    clearTimeout(this.resting);
    if (this.list.dataset.previewing) this.host.preview(null);
  }
}
