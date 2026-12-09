import {api, ApiError, button, el, field, report} from './client';
import {motion} from './motion';

/** The Deck: choosing readings one variant at a time, made for a phone. The phrase around the variant sits on top
 * with the reading in place. The readings are tiles under the thumb. Skip leaves the variant open, and Undo withdraws
 * what was just recorded. */

interface Attestation {
  witness_id: string;
  text: string;
  start: number;
  end: number;
  locators: string[];
}
interface Reading {
  text: string;
  attestations: Attestation[];
}
interface Decision {
  reading: number;
  actor: string;
  reason: string;
}
interface Site {
  variant_id: number;
  reading: number;
  readings: Reading[];
  decision: Decision | null;
}
interface VariantView {
  entity_version: number;
  variant_count: number;
  decision_count: number;
  open_count: number;
  variant: Site | null;
  before?: string;
  after?: string;
  page?: number;
  pages?: number;
}
export interface DeckWitness {
  witness_id: string;
  name: string;
  source_url: string;
  facsimile_url: string;
}
export interface DeckPreparation {
  entity_version: number;
  strategy: string;
  witnesses: DeckWitness[];
}
export interface DeckHost<P extends DeckPreparation> {
  route: string;
  preparation: () => P;
  /** The preparation after a reading was recorded or withdrawn. */
  changed: (next: P) => void;
  /** Opens a variant in the Text view. */
  read: (variantId: number) => void;
}

const reasons = ['Most witnesses', 'Older witness', 'Better sense', 'Grammar', 'Spelling', 'Other…'];
const syllable = /[ཀ-ཬཱ-ྼ]+/gu;
const count = (text: string) => text.match(syllable)?.length ?? 0;
const plain = (text: string) => text.replace(/\s+/gu, ' ');

/** The phrase before a variant: back to the shad that opens it, further while it has fewer than `need` syllables,
 * shortened to its last `keep` syllables when it runs past `most`. */
function lead(text: string, need: number, most: number, keep: number) {
  let cut = text.length,
    part = text;
  for (;;) {
    const shad = text.lastIndexOf('།', cut - 1);
    part = text.slice(shad + 1);
    // A shad at the very start is as far back as there is: stop there, or the search finds it forever.
    if (shad <= 0 || count(part) >= need) break;
    cut = shad;
  }
  part = part.replace(/^[\s།]+/u, '');
  const marks = [...part.matchAll(syllable)];
  return marks.length > most ? '…' + part.slice(marks[marks.length - keep].index!) : part;
}

/** The phrase after a variant: on to the shad that closes it, further while it has fewer than `need` syllables. */
function trail(text: string, need: number, most: number, keep: number) {
  let cut = 0,
    part = text;
  for (;;) {
    const shad = text.indexOf('།', cut);
    part = shad < 0 ? text : text.slice(0, shad + 1);
    if (shad < 0 || count(part) >= need) break;
    cut = shad + 1;
  }
  part = part.trimEnd();
  const marks = [...part.matchAll(syllable)];
  if (marks.length <= most) return part;
  const end = marks[keep - 1].index! + marks[keep - 1][0].length;
  return part.slice(0, end) + (part[end] === '་' ? '་' : '') + '…';
}

const parts = (text: string) => text.match(/[^་]+་?|་/gu) ?? [];
const bare = (part: string) => part.replace('་', '');

/** Which syllables of each reading differ from the others. Readings of one length compare syllable by syllable; readings
 * of different lengths share what they open and close with, and everything between is marked, added syllables too. */
function marks(split: string[][]): boolean[][] {
  if (split.every(item => item.length === split[0].length))
    return split.map(item =>
      item.map((part, index) => !split.every(other => bare(other[index]) === bare(part)))
    );
  const shortest = Math.min(...split.map(item => item.length));
  let head = 0,
    tail = 0;
  while (head < shortest && split.every(item => bare(item[head]) === bare(split[0][head]))) head++;
  const at = (item: string[], back: number) => bare(item[item.length - 1 - back]);
  while (tail < shortest - head && split.every(item => at(item, tail) === at(split[0], tail))) tail++;
  return split.map(item => item.map((_, index) => index >= head && index < item.length - tail));
}
const shortName = (name: string) => name.split(',')[0].trim();

export function goldenDeck<P extends DeckPreparation>(host: DeckHost<P>) {
  const root = el('section', 'golden-deck');
  root.setAttribute('aria-label', 'Choose readings');
  const status = el('div', 'golden-deck-status'),
    line = el('div', 'golden-deck-status-line');
  const position = el('span', 'golden-deck-position'),
    open = el('span', 'golden-deck-open');
  const progress = el('div', 'golden-deck-progress'),
    done = el('div', 'golden-deck-progress-done');
  line.append(position, open);
  progress.append(done);
  status.append(line, progress);
  const stage = el('div', 'golden-deck-stage');
  const bar = el('div', 'golden-deck-bar');
  const skip = button('Skip', () => advance(), 'quiet golden-deck-skip');
  const primary = button('Keep this reading', () => record(), 'primary golden-deck-primary');
  bar.append(skip, primary);
  const toast = el('div', 'golden-deck-toast');
  toast.setAttribute('role', 'status');
  toast.hidden = true;
  root.append(status, stage, bar, toast);

  // Saving is a write in flight; loading is the next card on its way. Only a write holds Undo back.
  let view: VariantView | null = null,
    pick = 0,
    reason = '',
    other = '',
    whole = false,
    saving = false,
    loading = false,
    ended = false;
  let undoTimer = 0,
    loads = 0;
  /** What Undo withdraws, and the edition's version just after it was recorded: anything since makes Undo a conflict. */
  let last: {variantId: number; version: number; pick: number; reason: string; other: string} | null = null;
  const busy = () => saving || loading;

  /** Shows the card the query names. Resolves false when a later load took over and this card was dropped. */
  async function load(
    query: string,
    step: -1 | 1 = 1,
    keep?: {pick: number; reason: string; other: string}
  ): Promise<boolean> {
    const ticket = ++loads;
    loading = true;
    sync();
    const leaving = view
      ? stage.animate(
          [
            {opacity: 1, transform: 'none'},
            {opacity: 0, transform: `translateX(${-step * 0.75}rem)`}
          ],
          {...motion('fast'), easing: 'cubic-bezier(.4, 0, 1, 1)', fill: 'forwards'}
        )
      : null;
    try {
      const [next] = await Promise.all([
        api<VariantView>(host.route + '/variant' + query),
        leaving?.finished.catch(() => undefined)
      ]);
      // A later load (Undo's, say) has taken over: this card is no longer wanted.
      if (ended || ticket !== loads) {
        leaving?.cancel();
        return false;
      }
      view = next;
      pick = keep?.pick ?? next.variant?.reading ?? 0;
      reason = keep?.reason ?? '';
      other = keep?.other ?? '';
      whole = false;
      render();
      leaving?.cancel();
      if (leaving)
        stage.animate(
          [
            {opacity: 0, transform: `translateX(${step * 0.75}rem)`},
            {opacity: 1, transform: 'none'}
          ],
          motion('slow')
        );
      return true;
    } catch (error) {
      leaving?.cancel();
      if (ticket === loads) throw error;
      return false;
    } finally {
      if (ticket === loads) loading = false;
      if (!ended) sync();
    }
  }

  const conflict = (error: unknown) => error instanceof ApiError && error.code === 'REVISION_CONFLICT';
  /** The edition changed under this card (another editor, another window): the host takes the current preparation and
   * the card comes back as it now is. A choice still open keeps what was picked; a variant decided meanwhile shows that. */
  async function refresh(variantId: number) {
    const before = view?.variant,
      keep = {pick, reason, other};
    host.changed(await api<P>(host.route));
    if (ended) return;
    if (!(await load('?variant_id=' + variantId)) || ended || !view?.variant || !before) return;
    if (!view.variant.decision && !before.decision) {
      ({pick, reason, other} = keep);
      render();
    }
  }

  /** The reason a departure is offered by default, only when it is so: this reading has more witnesses than any other. */
  function suggestion(site: Site, index: number) {
    const size = (reading: Reading) => reading.attestations.length,
      own = size(site.readings[index]);
    return site.readings.every((reading, other) => other === index || size(reading) < own) ? reasons[0] : '';
  }
  const departing = () => !!view?.variant && pick !== view.variant.reading;
  const faithful = () => host.preparation().strategy === 'faithful';
  const reasonText = () => (reason === 'Other…' ? other.trim() : reason);
  const blocked = () => departing() && pick !== 0 && faithful();

  function sync() {
    const site = view?.variant;
    primary.textContent = departing() ? 'Use this reading' : 'Keep this reading';
    primary.disabled = busy() || !site || blocked();
    skip.disabled = busy() || !site;
    bar.hidden = !site;
    const undoButton = toast.querySelector<HTMLButtonElement>('.golden-deck-undo');
    if (undoButton) undoButton.disabled = saving;
  }

  function render() {
    stage.replaceChildren();
    const current = view!,
      site = current.variant;
    done.style.inlineSize =
      (current.variant_count ? (current.decision_count / current.variant_count) * 100 : 0) + '%';
    open.textContent = current.open_count === 1 ? '1 open' : current.open_count + ' open';
    if (!site) {
      position.textContent = current.variant_count + ' variants';
      const finished = el('div', 'golden-deck-done');
      finished.append(
        el('p', 'golden-deck-done-title', 'Every variant has a recorded reading'),
        el('p', 'muted', 'The edition is ready for its review.'),
        button('Read the text', () => host.read(1), 'primary')
      );
      stage.append(finished);
      sync();
      return;
    }
    position.textContent =
      'Variant ' +
      site.variant_id +
      ' of ' +
      current.variant_count +
      ' · Page ' +
      current.page +
      ' of ' +
      current.pages;
    // The phrase, with the chosen reading in place.
    const context = el('div', 'golden-deck-context'),
      phrase = el('p', 'golden-deck-phrase tibetan');
    phrase.lang = 'bo';
    const shown = plain(site.readings[pick].text).trim();
    const variant = el('span', shown ? 'golden-deck-variant' : 'golden-deck-variant golden-deck-gap', shown);
    if (!shown) variant.setAttribute('aria-label', 'Omitted');
    phrase.append(
      plain(whole ? lead(current.before ?? '', 16, 44, 40) : lead(current.before ?? '', 5, 14, 11)),
      variant,
      plain(whole ? trail(current.after ?? '', 16, 44, 40) : trail(current.after ?? '', 5, 14, 11))
    );
    const widen = button(
      whole ? 'Less context' : 'More context',
      () => {
        whole = !whole;
        render();
      },
      'quiet golden-deck-link'
    );
    context.append(phrase, widen);
    // The readings as tiles.
    const witnesses = host.preparation().witnesses;
    const meta = el('div', 'golden-deck-meta');
    meta.append(
      el('span', '', site.readings.length + ' readings · ' + witnesses.length + ' witnesses'),
      button('Witnesses', () => sources(site), 'quiet golden-deck-link')
    );
    const split = site.readings.map(reading => parts(plain(reading.text).trim()));
    const differs = marks(split);
    const partial = differs.some(row => row.some(on => !on));
    const longest = Math.max(...split.map(item => item.length));
    const widest = Math.max(...site.readings.map(reading => plain(reading.text).trim().length));
    // Two readings side by side, three in a row while each is short, four as a grid; longer ones a row each.
    const n = site.readings.length;
    const columns =
      n === 2
        ? widest <= 16
          ? 2
          : 1
        : n === 3
          ? longest <= 2 && widest <= 8
            ? 3
            : 1
          : longest <= 3 && widest <= 14
            ? 2
            : 1;
    const wide = columns === 1;
    const tiles = el('div', 'golden-deck-tiles');
    tiles.setAttribute('role', 'radiogroup');
    tiles.setAttribute('aria-label', 'Readings');
    tiles.style.setProperty('--deck-columns', String(columns));
    tiles.dataset.layout = wide ? 'list' : 'grid';
    for (const [index, reading] of site.readings.entries()) {
      const tile = button('', () => choose(index), 'golden-deck-tile');
      tile.setAttribute('role', 'radio');
      tile.setAttribute('aria-checked', String(index === pick));
      tile.dataset.reading = String(index);
      const word = el('span', 'golden-deck-word tibetan');
      word.dataset.size = longest > 1 || wide ? 'long' : 'short';
      if (split[index].length) {
        word.lang = 'bo';
        for (const [part, text] of split[index].entries())
          word.append(
            partial && differs[index][part]
              ? el('span', 'golden-deck-differs', text)
              : document.createTextNode(text)
          );
      } else word.append(el('span', 'golden-deck-omitted', 'Omitted'));
      const check = el('span', 'golden-deck-check');
      check.setAttribute('aria-hidden', 'true');
      const dots = el('span', 'golden-deck-dots');
      dots.setAttribute('aria-hidden', 'true');
      const attesting = new Set(reading.attestations.map(a => a.witness_id));
      for (const witness of witnesses) {
        const dot = el('span', 'golden-deck-dot');
        dot.dataset.on = String(attesting.has(witness.witness_id));
        dots.append(dot);
      }
      const names = el(
        'span',
        'golden-deck-names',
        reading.attestations
          .map(a => shortName(witnesses.find(w => w.witness_id === a.witness_id)?.name ?? a.witness_id))
          .join('\n')
      );
      tile.append(word, dots, check, names);
      tiles.append(tile);
    }
    stage.append(context, meta, tiles);
    // Why a departure: one chip, or a reason of one's own.
    if (departing() && pick !== 0) {
      const why = el('div', 'golden-deck-why');
      if (faithful()) why.append(el('p', 'muted', 'This edition keeps the base reading.'));
      else {
        why.append(el('span', 'golden-deck-why-label', 'Why this reading?'));
        const chips = el('div', 'golden-deck-chips');
        for (const label of reasons) {
          const chip = button(
            label,
            () => {
              reason = reason === label ? '' : label;
              render();
            },
            'golden-deck-chip'
          );
          chip.setAttribute('aria-pressed', String(reason === label));
          chips.append(chip);
        }
        why.append(chips);
        if (reason === 'Other…') {
          const own = el('textarea', 'golden-deck-reason');
          own.rows = 2;
          own.value = other;
          own.addEventListener('input', () => {
            other = own.value;
          });
          why.append(field('Editorial reason', own));
          queueMicrotask(() => own.focus());
        }
      }
      stage.append(why);
    }
    sync();
  }

  function choose(index: number) {
    if (!view?.variant || busy()) return;
    pick = index;
    reason = index === view.variant.reading ? '' : suggestion(view.variant, index);
    other = '';
    const top = stage.scrollTop;
    render();
    stage.scrollTop = top;
    root
      .querySelector<HTMLElement>(`.golden-deck-tile[data-reading="${index}"]`)
      ?.focus({preventScroll: true});
  }

  async function record() {
    const current = view,
      site = current?.variant;
    if (!current || !site || busy() || blocked()) return;
    const previous = site.decision,
      chosen = pick,
      why = departing() && pick !== 0 ? reasonText() : '';
    saving = true;
    sync();
    let next: P;
    try {
      // The version this card was read at: a decision anyone made since is a conflict, never silently overwritten.
      next = await api<P>(host.route + '/reading', 'PUT', {
        expected_version: current.entity_version,
        variant_id: site.variant_id,
        reading: chosen,
        reason: why
      });
    } catch (error) {
      if (!conflict(error) || ended) throw error;
      notify('The edition changed meanwhile. Here is this variant as it is now.', false);
      await refresh(site.variant_id);
      return;
    } finally {
      saving = false;
      if (!ended) sync();
    }
    if (ended) return;
    host.changed(next);
    navigator.vibrate?.(8);
    // Undo withdraws only what was recorded here; it never restores someone else's decision under this name.
    last = previous
      ? null
      : {variantId: site.variant_id, version: next.entity_version, pick: chosen, reason, other};
    const text = plain(site.readings[chosen].text).trim();
    notify((chosen === site.reading ? 'Kept ' : 'Recorded ') + (text || 'the omission'), !!last);
    await load('?after=' + site.variant_id);
  }

  async function advance() {
    const site = view?.variant;
    if (!site || busy()) return;
    // A card dropped for a later one (Undo's) says nothing about how many variants are open.
    if ((await load('?after=' + site.variant_id)) && view?.variant?.variant_id === site.variant_id)
      notify('This is the only open variant.', false);
  }

  /** Undo works while the next card is still loading; the target stays until the withdrawal has gone through. */
  async function undo() {
    const target = last;
    if (!target || saving) return;
    saving = true;
    sync();
    let next: P;
    try {
      next = await api<P>(host.route + '/reading/clear', 'POST', {
        expected_version: target.version,
        variant_id: target.variantId
      });
    } catch (error) {
      if (ended) return;
      if (conflict(error)) {
        last = null;
        notify('The edition changed since, so this can no longer be undone here.', false);
      } else {
        notify('Undo did not go through. ' + (error instanceof Error ? error.message : ''), true);
      }
      return;
    } finally {
      saving = false;
      if (!ended) sync();
    }
    last = null;
    hideToast();
    if (ended) return;
    host.changed(next);
    await load('?variant_id=' + target.variantId, -1, target);
  }

  function notify(message: string, undoable: boolean) {
    clearTimeout(undoTimer);
    toast.replaceChildren(el('span', '', message.trim()));
    if (undoable) toast.append(button('Undo', () => undo(), 'quiet golden-deck-undo'));
    toast.hidden = false;
    undoTimer = window.setTimeout(hideToast, undoable ? 6000 : 3000);
  }
  function hideToast() {
    clearTimeout(undoTimer);
    toast.hidden = true;
  }

  function sources(site: Site) {
    const sheet = el('div', 'golden-deck-sheet'),
      panel = el('div', 'golden-deck-sheet-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-label', 'Witnesses for variant ' + site.variant_id);
    // A modal sheet: what is behind it leaves the tab order until it closes.
    const behind = [status, stage, bar, toast];
    for (const node of behind) node.inert = true;
    const close = () => {
      sheet.remove();
      for (const node of behind) node.inert = false;
      root.querySelector<HTMLElement>('.golden-deck-meta .golden-deck-link')?.focus();
    };
    const head = el('div', 'golden-deck-sheet-head');
    head.append(
      el('span', 'golden-deck-sheet-title', 'Witnesses · variant ' + site.variant_id),
      button('Done', close, 'quiet golden-deck-link')
    );
    panel.append(head);
    const witnesses = host.preparation().witnesses;
    for (const reading of site.readings) {
      const group = el('div', 'golden-deck-source');
      const text = plain(reading.text).trim(),
        word = el(
          'span',
          text ? 'golden-deck-source-reading tibetan' : 'golden-deck-omitted',
          text || 'Omitted'
        );
      if (text) word.lang = 'bo';
      group.append(word);
      for (const attestation of reading.attestations) {
        const witness = witnesses.find(w => w.witness_id === attestation.witness_id),
          row = el('div', 'golden-deck-source-witness');
        row.append(el('span', '', witness?.name ?? attestation.witness_id));
        const where = el('span', 'muted', attestation.locators.join(', '));
        for (const [label, href] of [
          ['Text', witness?.source_url],
          ['Facsimile', witness?.facsimile_url]
        ] as const) {
          if (!href) continue;
          const link = el('a', '', label);
          link.href = href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          where.append(where.textContent ? ' · ' : '', link);
        }
        row.append(where);
        if (attestation.text && plain(attestation.text).trim() !== text) {
          const exact = el('span', 'golden-deck-source-exact tibetan', attestation.text);
          exact.lang = 'bo';
          row.append(exact);
        }
        group.append(row);
      }
      panel.append(group);
    }
    sheet.append(panel);
    sheet.addEventListener('click', event => {
      if (event.target === sheet) close();
    });
    sheet.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        close();
        return;
      }
      if (event.key !== 'Tab') return;
      // Tab goes round the sheet's own controls.
      const stops = [...panel.querySelectorAll<HTMLElement>('button, a[href]')],
        first = stops[0],
        end = stops[stops.length - 1];
      const at = document.activeElement;
      if (event.shiftKey ? at === first || !panel.contains(at) : at === end) {
        event.preventDefault();
        (event.shiftKey ? end : first).focus();
      }
    });
    root.append(sheet);
    panel.querySelector<HTMLElement>('button')?.focus();
  }

  // On a keyboard, 1–9 choose a reading: anywhere in the Golden Edition's place, so also straight after opening Choose,
  // while focus is still on its switch. Never while typing, or with a sheet or dialog open.
  const digits = (event: KeyboardEvent) => {
    const target = event.target,
      place = root.parentElement?.closest('[role="region"]');
    if (
      event.defaultPrevented ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.isComposing ||
      !view?.variant ||
      !root.isConnected ||
      root.querySelector('.golden-deck-sheet') ||
      document.querySelector('dialog[open]')
    )
      return;
    if (
      !(target instanceof HTMLElement) ||
      (target !== document.body && !root.contains(target) && !place?.contains(target)) ||
      target.isContentEditable ||
      target.closest('textarea, input, select, [role="dialog"]')
    )
      return;
    const digit = Number(event.key);
    if (digit >= 1 && digit <= view.variant.readings.length) {
      event.preventDefault();
      choose(digit - 1);
    }
  };
  document.addEventListener('keydown', digits);

  void load('').catch(report);
  return {
    root,
    dispose() {
      ended = true;
      hideToast();
      document.removeEventListener('keydown', digits);
      root.remove();
    }
  };
}
