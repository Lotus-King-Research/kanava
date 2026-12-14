import {recoveryStorage} from './account';
import {
  ApiError,
  actionBar,
  api,
  button,
  dialog,
  dialogActions,
  editorTiming,
  el,
  field,
  input,
  notify,
  notifyUndo,
  report,
  select,
  sessionEnded
} from './client';
import {readingDifferences} from './golden_diff';
import {
  clearDraft,
  draftReason,
  keepDraft,
  pendingChange,
  pendingVariants,
  readingDraft
} from './golden_drafts';
import {count} from './labels';
import {PassageConversation} from './passage_conversation';
import {drawIcon, iconButton} from './navigation_icons';
import {FloatingPanel} from './floating_panel';
import {compact} from './breakpoints';
import {addedBy, collated, goldenDeck, siteName, variantName, type Added} from './golden_deck';
import {motion} from './motion';
import type {SourceNoteAnchor} from './thread_composer';
import {actorInSentence} from './thread_view';

const stages = [
  ['discover', 'Find witnesses'],
  ['verify', 'Check Unicode'],
  ['extract', 'Extract and verify witnesses'],
  ['collate', 'Collate'],
  ['choose', 'Choose readings'],
  ['review', 'Review the edition'],
  ['handoff', 'Start translation project']
] as const;
type Stage = (typeof stages)[number][0];
const strategies = [
  {value: 'exceptions', label: 'Base with documented exceptions'},
  {value: 'faithful', label: 'Faithful base with apparatus'},
  {value: 'eclectic', label: 'Eclectic edition'}
];
const paths = '/golden-editions';
const states: Record<string, string> = {
  queued: 'queued',
  running: 'running',
  paused: 'waiting for the editor',
  blocked: 'blocked',
  completed: 'done'
};

interface WitnessInput {
  witness_id: string;
  name: string;
  source_url: string;
  facsimile_url: string;
  locator: string;
  include: boolean;
  extract: boolean;
  begins_at: string;
  ends_at: string;
  text?: string;
  text_ref?: string | null;
}
interface Witness {
  witness_id: string;
  name: string;
  source_url: string;
  facsimile_url: string;
  locator: string;
  raw_ref: string;
}
interface Attestation {
  witness_id: string;
  text: string;
  start: number;
  end: number;
  locators: string[];
  /** False when the witness has no page map, so its locators name the whole witness, not the reading's page. */
  located?: boolean;
}
interface Reading {
  text: string;
  attestations: Attestation[];
  /** An editor's own reading, which no witness has: who added it, and when. */
  added?: Added;
  /** At an insertion, what the edition prints between the word before it and this reading: its witness's tsheg or
   * shad, in the base's layout. Readings without one join as the base's reading does. */
  joint?: string;
}
/** Who recorded a reading or reviewed the choices: a person ('local-user'), an agent, or Kanava's own model or
 * strategy. The server names another person of a shared project (`actor_username`); the person asking stays you. */
interface Recorded {
  actor: string;
  actor_username?: string | null;
  execution_ref?: string | null;
  execution_refs?: string[];
}
interface Decision extends Recorded {
  reading: number;
  reason: string;
}
/** Who recorded it, as a sentence names them (PRODUCT.md's naming table): you, another person by username, Kanava
 * for its own model and strategy, or an agent. Never an actor code such as local-user. */
export function recordedBy(record: Recorded) {
  if (record.actor === 'local-user') return actorInSentence(record.actor_username);
  if (record.execution_ref || record.execution_refs?.length || record.actor === 'edition-policy')
    return 'Kanava';
  return record.actor === 'kanava-automation' || record.actor === 'system' ? 'Kanava' : 'an agent';
}
interface Discussion extends SourceNoteAnchor {
  segment_id: number;
  notes?: {parent_annotation_id: string | null}[];
}
interface Variant {
  /** The variant's place among all the edition's variants: it moves on when an editor adds a variant before it. */
  variant_id: number;
  /** How readers name it, wherever it is: the collation's number, or E1, E2, … for an emendation. */
  label?: string;
  /** The variant's stable key, which keeps its drafts. */
  site?: string;
  passage_start: number;
  passage_end: number;
  reading: number;
  /** Whether the variant still needs the editor: it has no recorded reading, or the review flagged it. */
  needs_review?: boolean;
  /** The review's finding at this variant, while it stands. */
  review_issue?: string | null;
  /** How readings that spell the same letters differ: the same syllable in other code points, a space, or the
   * syllables divided differently. Null when the letters differ. */
  form?: 'encoding' | 'spacing' | 'division' | null;
  readings: Reading[];
  decision: Decision | null;
  discussion: Discussion;
}
/** One fixed page of the edition: it keeps its number and contents while the edition's readings stay the same. */
interface TextWindow {
  next_variant_id?: number | null;
  text: string;
  start: number;
  next_offset: number | null;
  previous_offset: number | null;
  page: number;
  pages: number;
  total: number;
  variants: Variant[];
}
interface Preparation {
  preparation_id: string;
  title: string;
  strategy: string;
  automatic: Stage[];
  stage: Stage;
  state: string;
  entity_version: number;
  project_id: string | null;
  discussion_edition_id: string | null;
  collation_ref: string | null;
  variant_count: number;
  /** The editors' emendations among the variants: the collation's own are the rest. */
  emendation_count?: number;
  decision_count: number;
  base_witness_id: string | null;
  witnesses: Witness[];
  inputs: WitnessInput[];
  witness_errors: Record<string, {message: string}>;
  error: {message: string} | null;
  review_issues: {variant_id: number; reason: string}[];
  /** The last keep-the-base step, and how many of the readings it recorded are still as it left them. */
  last_batch?: {batch: string; count: number; remaining: number; actor: string; at: string} | null;
  result: {project_id: string; evidence_ref: string} | null;
}
interface Evidence {
  strategy: string;
  base_witness_id: string;
  witnesses: Witness[];
  variants: Variant[];
  review: Recorded;
  discussion_edition_id: string;
}
interface Host {
  libraryId: string;
  openProject: (id: string) => Promise<void>;
}
export interface GoldenPreparationOptions {
  preparationId?: string;
  title?: string;
  author?: string;
}
interface Picker {
  reading: number;
  choose: (reading: number) => void;
}

function labelledLink(label: string, href: string) {
  const link = el('a', '', label);
  link.href = href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

/** Whether readings can be chosen now: the preparation waits for the editor at choosing, review or handoff. */
function choosable(current: Preparation) {
  return (
    !!current.collation_ref &&
    !current.result &&
    !['queued', 'running'].includes(current.state) &&
    ['choose', 'review', 'handoff'].includes(current.stage)
  );
}
/** A phone or a tablet held upright: there the Golden Edition opens on the Deck. */
const handheld = () => matchMedia(compact).matches && matchMedia('(pointer: coarse)').matches;

/** The header's one line of progress: the step, and how far it has come or whose turn it is. */
function progress(current: Preparation) {
  if (current.result) return 'Golden Edition frozen';
  const stage = stages.find(([key]) => key === current.stage)?.[1] ?? current.stage;
  if (
    current.state === 'paused' &&
    (current.stage === 'choose' || current.stage === 'review') &&
    current.variant_count
  )
    return stage + ' · ' + current.decision_count + ' of ' + current.variant_count + ' recorded';
  return stage + ' · ' + (states[current.state] ?? current.state);
}

function witnessFilter(witnesses: Witness[], hidden: Set<string>, update: () => void) {
  const filter = el('fieldset', 'golden-witness-filter'),
    options = el('div', 'golden-actions');
  filter.append(el('legend', 'field-label', 'Visible witnesses'), options);
  for (const witness of witnesses) {
    const toggle = el('input');
    toggle.type = 'checkbox';
    toggle.checked = !hidden.has(witness.witness_id);
    toggle.onchange = () => {
      if (toggle.checked) hidden.delete(witness.witness_id);
      else hidden.add(witness.witness_id);
      update();
    };
    options.append(field(witness.name, toggle));
  }
  return filter;
}

function visibleAttestations(reading: Reading, hidden: ReadonlySet<string>) {
  return reading.attestations.filter(attestation => !hidden.has(attestation.witness_id));
}

/** The marks' key, drawn with the marks themselves so it always matches the text. */
function highlightLegend() {
  const legend = el('ul', 'golden-legend');
  legend.id = 'golden-legend-' + crypto.randomUUID();
  legend.setAttribute('aria-label', 'Highlight legend');
  legend.hidden = true;
  for (const [label, state] of [
    ['Needs review', {open: 'true'}],
    ['Recorded', {open: 'false'}],
    ['In the inspector', {open: 'true', selected: 'true'}],
    ['Under the pointer', {open: 'false', hover: 'true'}]
  ] as const) {
    const item = el('li'),
      swatch = el('span', 'golden-key-swatch'),
      mark = el('span', 'golden-mark');
    swatch.setAttribute('aria-hidden', 'true');
    Object.assign(mark.dataset, state);
    mark.append(el('span', 'golden-highlight'));
    swatch.append(mark);
    item.append(swatch, label);
    legend.append(item);
  }
  return legend;
}

/** What the inspector says above the readings when they spell the very same letters. */
const formNotes = {
  encoding: 'Same letters, written with other characters (ༀ for ཨོཾ). Choose the form the edition prints.',
  spacing: 'Same letters; only a space differs.',
  division: 'Same letters, divided into syllables differently.'
} as const;

function markState(variant: Variant, hidden: ReadonlySet<string>, selected = false) {
  // An editor's own reading is an alternative whichever witnesses are shown.
  const count = variant.readings.filter(
    (reading, index) =>
      index !== variant.reading && (!!reading.added || visibleAttestations(reading, hidden).length > 0)
  ).length;
  const openReview = variant.needs_review ?? variant.decision === null;
  const visible = count > 0 || (variant.passage_start !== variant.passage_end && (openReview || selected));
  return {count, openReview, visible};
}

/** Tibetan as it is set in print: a line never begins with a shad, so a shad keeps the space before it (as the second
 * shad of ། ། does) and the line can only turn after it. Only the presentation changes; the text and its offsets are
 * the source's. */
const shad = '[\\u0f0d-\\u0f12\\u0f14]',
  shadSpaces = new RegExp(`([ \\u00a0]+${shad})`, 'u');
const shadSpace = new RegExp(`^[ \\u00a0]+${shad}$`, 'u');
function typeset(text: string): Node[] {
  return text
    .split(shadSpaces)
    .filter(Boolean)
    .map(part => (shadSpace.test(part) ? el('span', 'golden-nobreak', part) : document.createTextNode(part)));
}

/** Where a variant stands, in words: for its mark's label and the inspector. */
function standing(variant: Variant, openReview: boolean) {
  return variant.review_issue ? 'flagged by review' : openReview ? 'needs review' : 'recorded';
}

function sourceRow(
  node: HTMLElement,
  text: string,
  variants: Variant[],
  selected: number | null,
  hidden: ReadonlySet<string>,
  open: (v: Variant) => void,
  drafts: ReadonlySet<number> = new Set()
) {
  const chars = Array.from(text),
    parts: Node[] = [];
  let cursor = 0;
  for (const variant of variants) {
    const start = variant.passage_start,
      end = variant.passage_end;
    const isSelected = selected === variant.variant_id;
    const {count, openReview, visible} = markState(variant, hidden, isSelected);
    if (!visible) continue;
    const chosen = variant.readings[variant.reading];
    const hiddenSupport = count > 0 && !chosen.added && !visibleAttestations(chosen, hidden).length;
    parts.push(...typeset(chars.slice(cursor, start).join('')));
    const wording = chars.slice(start, end).join('');
    const mark = el('span', 'golden-mark');
    for (const fragment of wording.split(/(\n+)/)) {
      if (fragment.startsWith('\n')) mark.append(fragment);
      else if (fragment) {
        const highlight = el('span', 'golden-highlight');
        highlight.append(...typeset(fragment));
        mark.append(highlight);
      }
    }
    mark.setAttribute('role', 'button');
    mark.tabIndex = 0;
    mark.onclick = () => open(variant);
    mark.onkeydown = event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        open(variant);
      }
    };
    const draft = drafts.has(variant.variant_id);
    mark.dataset.gap = String(start === end);
    mark.dataset.open = String(openReview);
    mark.dataset.variant = String(variant.variant_id);
    // The one the inspector shows is the current item of the page's variants.
    if (isSelected) mark.setAttribute('aria-current', 'true');
    mark.setAttribute(
      'aria-label',
      (start === end ? 'Text in another witness' : wording.replace(/\s+/gu, ' ').trim()) +
        (count === 0 ? '' : count === 1 ? ', one alternative' : ', ' + count + ' alternatives') +
        (hiddenSupport ? ', chosen reading supported only by hidden witnesses' : '') +
        ', ' +
        standing(variant, openReview) +
        (draft ? ', changed, not recorded yet' : '')
    );
    parts.push(mark);
    cursor = end;
  }
  parts.push(...typeset(chars.slice(cursor).join('')));
  node.replaceChildren(...parts);
}

/** The DOM range of characters [start, end) of an element's text, counted as the text's offsets are (code points). */
function rangeAt(root: Node, start: number, end: number) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT),
    range = document.createRange();
  let seen = 0,
    begun = false;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const chars = Array.from(node.textContent ?? '');
    const unit = (count: number) => chars.slice(0, count).join('').length;
    if (!begun && start < seen + chars.length) {
      range.setStart(node, unit(start - seen));
      begun = true;
    }
    if (begun && end <= seen + chars.length) {
      range.setEnd(node, unit(end - seen));
      return range;
    }
    seen += chars.length;
  }
  return null;
}

/** How the inspector's form for one's own words acts: it adds a reading to choose from (no mode), records an edit of
 * the text at once (`edit`), or changes a reading one added (`change`, the reading at `reading`). `version` is the
 * edition the form opened on, which an edit records against: its words' places hold only there. `caret` is where the
 * editor's caret or selection was in the words. */
interface Editing {
  mode?: 'edit' | 'change';
  reading?: number;
  reason?: string;
  version?: number;
  caret?: [number, number];
}
const inSentence = (name: string) => name[0].toLowerCase() + name.slice(1);

function previewReading(page: TextWindow, site: Variant, reading: number) {
  const {passage_start: start, passage_end: end} = site;
  const replacement = site.readings[reading].text,
    chars = Array.from(page.text);
  // An insertion prints its reading's joint before it, as recording it would: the page holds the current reading's.
  const joint = (index: number) => Array.from(site.readings[index]?.joint ?? site.readings[0].joint ?? '');
  const held = joint(site.reading),
    swap =
      held.length > 0 &&
      start >= held.length &&
      chars.slice(start - held.length, start).join('') === held.join('');
  const cut = swap ? held.length : 0,
    put = swap ? joint(reading) : [];
  const from = start - cut + put.length,
    boundary = from + Array.from(replacement).length,
    delta = boundary - end;
  return {
    text: chars.slice(0, start - cut).join('') + put.join('') + replacement + chars.slice(end).join(''),
    variants: page.variants.map(variant => {
      if (variant.variant_id === site.variant_id)
        return {...variant, reading, passage_start: from, passage_end: boundary};
      if (variant.variant_id < site.variant_id) return variant;
      return {
        ...variant,
        passage_start: variant.passage_start + delta,
        passage_end: variant.passage_end + delta
      };
    })
  };
}

/** What a witness has at this site, beyond its name: where it is, its text and facsimile, and its exact form when the
 * witness spells the reading differently. Shown after the name once the pointer rests on the reading. */
function sourceDetails(witness: Witness | undefined, attestation: Attestation, reading: string) {
  const inner = el('div', 'golden-source-detail');
  inner.append(
    el(
      'span',
      'golden-source-locator',
      attestation.locators.length
        ? attestation.located === false
          ? // A witness with no page map names only itself: say so rather than seem to give the reading's page.
            'No page map · ' + attestation.locators.join(', ')
          : attestation.locators.join(', ')
        : 'Characters ' + attestation.start + '–' + attestation.end
    )
  );
  if (witness?.source_url) inner.append(labelledLink('Text', witness.source_url));
  if (witness?.facsimile_url) inner.append(labelledLink('Facsimile', witness.facsimile_url));
  // A witness's own spacing and line breaks are not a spelling: the reading is set in the base's (in_base_layout).
  const spelled = (text: string) => text.replace(/\s+/gu, ' ').trim();
  if (attestation.text && spelled(attestation.text) !== spelled(reading)) {
    const exact = el('span', 'golden-source-exact'),
      wording = el('span', 'golden-source-wording', attestation.text);
    wording.lang = 'bo';
    exact.append(el('span', '', 'Exact form'), wording);
    inner.append(exact);
  }
  const more = el('div', 'golden-source-more');
  more.append(inner);
  return more;
}

/** The readings at a variant as cards: each reading's Tibetan, then every visible witness that has it. With a picker
 * the cards are one choice (a radio group); without, they show the edition's reading as the chosen card. */
function readingCards(
  variant: Variant,
  witnesses: Witness[],
  hidden: ReadonlySet<string>,
  picker?: Picker,
  own?: {change: (index: number) => void; remove: (index: number) => void}
) {
  const list = el('div', 'golden-reading-list');
  if (picker) {
    list.setAttribute('role', 'radiogroup');
    list.setAttribute('aria-label', 'Readings');
  }
  // Where the readings share syllables, the ones each does not share are marked, as on the Choose view's tiles.
  const {split, differs, partial} = readingDifferences(variant.readings.map(reading => reading.text));
  // Resting on a card unfolds its witnesses' details; once open it stays open while the pointer is over the list, so a
  // card folding above never moves the next one under the pointer. Leaving the list folds them all.
  let resting = 0;
  list.addEventListener('pointerover', event => {
    const card =
      event.target instanceof Element ? event.target.closest<HTMLElement>('.golden-reading') : null;
    if (event.pointerType !== 'mouse' || !card || card.dataset.unfolded === 'true') return;
    clearTimeout(resting);
    const delay = getComputedStyle(card).getPropertyValue('--reveal-delay').trim();
    resting = window.setTimeout(
      () => {
        if (card.matches(':hover')) card.dataset.unfolded = 'true';
      },
      delay.endsWith('ms') ? parseFloat(delay) : (parseFloat(delay) || 0) * 1000
    );
  });
  list.addEventListener('pointerleave', () => {
    clearTimeout(resting);
    for (const card of list.querySelectorAll<HTMLElement>('.golden-reading[data-unfolded]'))
      delete card.dataset.unfolded;
  });
  for (const [index, reading] of variant.readings.entries()) {
    const attestations = visibleAttestations(reading, hidden);
    const recorded = variant.reading === index,
      chosen = picker ? picker.reading === index : recorded;
    if (!recorded && !chosen && !attestations.length && !reading.added) continue;
    const text = picker || recorded || reading.added ? reading.text : attestations[0].text;
    const card = el('div', 'golden-reading');
    card.dataset.reading = String(index);
    card.dataset.chosen = String(chosen);
    if (reading.added) card.dataset.added = 'true';
    // A reading is set exactly as the text is (the reader's Tibetan face, size, weight, leading and tracking).
    const quote = el(
      'span',
      text ? 'golden-reading-text tibetan' : 'golden-reading-text golden-reading-omitted',
      text || 'Omitted'
    );
    if (text) quote.lang = 'bo';
    // Marked only where the card shows the reading itself, not one witness's own spelling of it.
    if (text && partial && text.replace(/\s+/gu, ' ').trim() === split[index].join(''))
      quote.replaceChildren(
        ...split[index].map((part, at) =>
          differs[index][at] ? el('span', 'golden-reading-differs', part) : document.createTextNode(part)
        )
      );
    const sources = el('ul', 'golden-reading-sources');
    sources.id = 'golden-sources-' + crypto.randomUUID();
    for (const attestation of attestations) {
      const witness = witnesses.find(w => w.witness_id === attestation.witness_id),
        item = el('li', 'golden-source');
      item.append(
        el('span', 'golden-source-name', witness?.name ?? attestation.witness_id),
        sourceDetails(witness, attestation, text)
      );
      sources.append(item);
    }
    // An editor's own reading names who added it where a witness would be named.
    if (reading.added) sources.append(el('li', 'golden-source golden-source-added', addedBy(reading.added)));
    else if (!attestations.length)
      sources.append(el('li', 'golden-source golden-source-hidden', 'Only in hidden witnesses'));
    // Its maker changes or removes a reading of their own; anyone else adds one beside it.
    const ownActions = reading.added?.mine && own ? el('div', 'golden-own-actions') : null;
    if (ownActions && own)
      ownActions.append(
        button('Change', () => own.change(index), 'quiet golden-own-change'),
        button('Remove', () => own.remove(index), 'quiet golden-own-remove')
      );
    if (picker) {
      const choice = button('', () => picker.choose(index), 'golden-reading-choice');
      choice.setAttribute('role', 'radio');
      choice.setAttribute('aria-checked', String(chosen));
      choice.setAttribute('aria-describedby', sources.id);
      choice.dataset.reading = String(index);
      choice.tabIndex = chosen ? 0 : -1;
      choice.append(quote);
      card.append(choice, sources);
      if (ownActions) card.append(ownActions);
      // The whole card chooses; its links only open their source.
      card.addEventListener('click', event => {
        if (!(event.target instanceof Element) || !event.target.closest('a, button')) picker.choose(index);
      });
    } else {
      const line = el('div', 'golden-reading-line');
      line.append(quote);
      card.append(line, sources);
      if (ownActions) card.append(ownActions);
      if (chosen) card.setAttribute('aria-current', 'true');
      // Its witnesses' locators and links unfold on focus as on hover, so the keyboard reaches them too.
      if (attestations.length) {
        card.tabIndex = 0;
        card.setAttribute('aria-describedby', sources.id);
      }
    }
    list.append(card);
  }
  if (picker)
    list.addEventListener('keydown', event => {
      const choices = [...list.querySelectorAll<HTMLButtonElement>('.golden-reading-choice')];
      const at = choices.indexOf(document.activeElement as HTMLButtonElement);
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
      picker.choose(Number(choices[next].dataset.reading));
    });
  return list;
}

function discussionPane(
  root: HTMLElement,
  host: Host,
  projectId: string,
  editionId: string,
  target: Discussion,
  notesChanged?: (total: number) => void
) {
  const pane = new PassageConversation({
    projectId,
    editionId,
    libraryId: host.libraryId,
    segmentId: target.segment_id,
    sourceAnchor: {start: target.start, end: target.end, text: target.text},
    prepare: async () => {},
    notesChanged
  });
  root.append(pane.root);
  void pane.mount().catch(report);
  return pane;
}

/** The base witness, chosen from the witnesses as they are entered rather than typed as an ID (coherence review W10);
 * left unchosen, the first witness is the base. */
function baseChoice(initial: string | null) {
  const choice = select([{value: '', label: 'The first witness'}], '');
  let wanted = initial ?? '';
  choice.addEventListener('change', () => {
    wanted = choice.value;
  });
  const update = (witnesses: {id: string; name: string}[]) => {
    const options = [
      {value: '', label: 'The first witness'},
      ...witnesses
        .filter(witness => witness.id)
        .map(witness => ({
          value: witness.id,
          label: witness.name && witness.name !== witness.id ? `${witness.name} · ${witness.id}` : witness.id
        }))
    ];
    choice.replaceChildren(
      ...options.map(option => {
        const node = el('option', '', option.label);
        node.value = option.value;
        return node;
      })
    );
    choice.value = options.some(option => option.value === wanted) ? wanted : '';
  };
  return {choice, update};
}

function sourceFields(
  root: HTMLElement,
  previous: WitnessInput[] = [],
  onWitnesses?: (witnesses: {id: string; name: string}[]) => void
) {
  const rows = el('div', 'golden-input-list');
  const editors: (() => Promise<WitnessInput>)[] = [],
    identities: (() => {id: string; name: string})[] = [];
  const changed = () => onWitnesses?.(identities.map(identity => identity()));
  rows.addEventListener('input', changed);
  function add(witness?: WitnessInput) {
    const row = el('fieldset', 'golden-witness-fields');
    const name = input(witness?.name ?? '');
    const key = input(witness?.witness_id ?? '');
    const locator = input(witness?.locator ?? '');
    const source = input(witness?.source_url ?? '');
    const facsimile = input(witness?.facsimile_url ?? '');
    const text = el('textarea', 'tibetan');
    text.rows = 2;
    const from = input(witness?.begins_at ?? ''),
      through = input(witness?.ends_at ?? '');
    const treatment = select(
      [
        {value: 'text', label: 'Use Unicode'},
        {value: 'evidence', label: 'Keep as evidence'},
        {value: 'extract', label: 'Extract Unicode from PDF'}
      ],
      witness?.extract ? 'extract' : witness && !witness.include ? 'evidence' : 'text'
    );
    const read = async () => {
      let content = text.value || undefined;
      if (treatment.value !== 'extract' && !content && witness?.text_ref) {
        const response = await fetch('/api/artifacts/' + witness.text_ref);
        if (response.status === 401) sessionEnded();
        if (!response.ok) throw new Error('The saved witness text could not be loaded.');
        content = await response.text();
      }
      return {
        witness_id: key.value.trim() || name.value.trim(),
        name: name.value.trim(),
        source_url: source.value.trim(),
        facsimile_url: facsimile.value.trim(),
        locator: locator.value.trim(),
        include: treatment.value !== 'evidence',
        extract: treatment.value === 'extract',
        begins_at: from.value,
        ends_at: through.value,
        ...(content === undefined || treatment.value === 'extract' ? {} : {text: content})
      };
    };
    const identity = () => ({id: key.value.trim() || name.value.trim(), name: name.value.trim()});
    editors.push(read);
    identities.push(identity);
    row.append(
      el('legend', '', 'Witness'),
      field('Edition', name),
      field('Print witness ID', key),
      field('Locator', locator),
      field('Unicode URL', source),
      field('Facsimile URL', facsimile),
      field('Use', treatment),
      field(
        'Tibetan Unicode',
        text,
        witness?.text_ref ? 'Saved Unicode is retained when this field is blank.' : undefined
      ),
      field('First exact reading', from),
      field('Last exact reading', through),
      button(
        'Remove witness',
        () => {
          editors.splice(editors.indexOf(read), 1);
          identities.splice(identities.indexOf(identity), 1);
          row.remove();
          changed();
        },
        'quiet'
      )
    );
    rows.append(row);
  }
  previous.forEach(add);
  changed();
  root.append(
    rows,
    actionBar(
      button(
        'Add witness',
        () => {
          add();
          changed();
        },
        'quiet'
      )
    )
  );
  return () => Promise.all(editors.map(read => read()));
}

type RecordedReading = {id: number; focus: boolean};
interface Desk {
  root: HTMLElement;
  collation: string | null;
  /** Whether a page turn or a variant step is under way. */
  busy: () => boolean;
  /** Runs a Golden Edition command: the palette's and the keys'. */
  command: (name: string) => void;
  dispose: () => void;
  refresh: (
    current: Preparation,
    active: boolean,
    status: HTMLElement,
    ticket: number,
    recorded?: RecordedReading
  ) => Promise<void>;
}

export function prepareGoldenEdition(
  root: HTMLElement,
  actions: HTMLElement,
  context: HTMLElement,
  host: Host & {showProject: (id: string | null) => void},
  options: GoldenPreparationOptions = {}
) {
  root.classList.add('golden-workspace');
  const nav = el('nav', 'segmented');
  nav.setAttribute('aria-label', 'Source preparation views');
  nav.hidden = true;
  const viewBar = el('div', 'golden-view-bar'),
    viewControls = el('div', 'golden-view-controls'),
    activity = el('div', 'golden-view-activity');
  const filters = button('Visible witnesses', () => witnessPanel?.toggle(), 'quiet');
  const legend = highlightLegend(),
    legendToggle = el('input');
  legendToggle.type = 'checkbox';
  legendToggle.setAttribute('role', 'switch');
  legendToggle.setAttribute('aria-controls', legend.id);
  legendToggle.onchange = () => {
    legend.hidden = !legendToggle.checked;
    savePlace();
  };
  const legendField = field('Legend', legendToggle);
  legendField.classList.add('golden-legend-control');
  viewControls.append(filters, legendField);
  viewControls.hidden = activity.hidden = true;
  viewBar.append(nav, viewControls, activity);
  actions.prepend(viewBar);
  const view = root.parentElement ?? root;
  const hidden = new Set<string>();
  let draft: Preparation | null = null,
    timer = 0;
  let tab = 'Workflow',
    selected: number | null = null,
    jumpTo: number | null = null,
    offset = 0,
    discussionTab = false;
  let readerTop = 0,
    generation = 0,
    disposed = false,
    sheetOpen = false;
  let witnessPanel: FloatingPanel | null = null,
    desk: Desk | null = null,
    deck: ReturnType<typeof goldenDeck> | null = null;
  const route = () => paths + '/' + draft!.preparation_id;
  /** Where the editor was in this preparation: kept per account in this browser, so Close, Back, a reload or the next
   * visit opens the same view, page, variant, scroll and witnesses. A new collation starts again from its start. */
  interface Place {
    collation?: string | null;
    tab?: string;
    variant?: number | null;
    offset?: number;
    top?: number;
    hidden?: string[];
    legend?: boolean;
  }
  const placeKey = (id: string) => 'golden-place:' + id;
  let placeTimer = 0;
  function savePlace() {
    if (!draft || disposed) return;
    clearTimeout(placeTimer);
    const place: Place = {
      collation: draft.collation_ref,
      tab,
      variant: selected,
      offset,
      top: readerTop,
      hidden: [...hidden],
      legend: legendToggle.checked
    };
    try {
      recoveryStorage.setItem(placeKey(draft.preparation_id), JSON.stringify(place));
    } catch {
      // A full storage keeps the place for this visit only.
    }
  }
  /** Scrolling saves the place once it settles. */
  const savePlaceSoon = () => {
    clearTimeout(placeTimer);
    placeTimer = window.setTimeout(savePlace, 400);
  };
  function restorePlace(current: Preparation) {
    let place: Place = {};
    try {
      place = (JSON.parse(recoveryStorage.getItem(placeKey(current.preparation_id)) ?? '{}') as Place) ?? {};
    } catch {
      return;
    }
    if (place.tab && ['Text', 'Choose', 'Sources', 'Workflow'].includes(place.tab)) tab = place.tab;
    const known = new Set(current.witnesses.map(witness => witness.witness_id));
    for (const id of place.hidden ?? []) if (known.has(id)) hidden.add(id);
    legendToggle.checked = !!place.legend;
    legend.hidden = !place.legend;
    if (!current.collation_ref || place.collation !== current.collation_ref) return;
    const variant = place.variant;
    if (typeof variant === 'number' && variant >= 1 && variant <= current.variant_count)
      selected = jumpTo = variant;
    if (typeof place.offset === 'number' && place.offset >= 0) offset = place.offset;
    if (typeof place.top === 'number' && place.top >= 0) readerTop = place.top;
  }
  const views = ['Text', 'Choose', 'Sources', 'Workflow'].map(name => {
    const control = button(
      name,
      async () => {
        tab = name;
        await draw();
      },
      'segment'
    );
    nav.append(control);
    return {name, control};
  });

  const commandKeys: Record<string, string> = {
    a: 'add-reading',
    e: 'edit',
    j: 'next',
    k: 'previous',
    ']': 'next-open',
    '[': 'previous-open'
  };
  let scrollGoal: number | null = null;
  const pageKey = (event: KeyboardEvent) => {
    const {key, target} = event;
    const direction = key === 'ArrowLeft' ? 'left' : key === 'ArrowRight' ? 'right' : null;
    const command = commandKeys[key.length === 1 ? key.toLowerCase() : key];
    const scroll = key === 'ArrowUp' ? -1 : key === 'ArrowDown' ? 1 : 0;
    // Many layouts type a bracket with ⌥ or ⇧ (⌥8 and ⌥9 on a Finnish Mac): the character counts, not the chord.
    const bracket = key === '[' || key === ']';
    if (
      (!direction && !command && !scroll) ||
      tab !== 'Text' ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      (event.altKey && !bracket) ||
      event.ctrlKey ||
      event.metaKey ||
      (event.shiftKey && !bracket)
    )
      return;
    if (
      !(target instanceof HTMLElement) ||
      (target !== document.body && !view.contains(target)) ||
      target.isContentEditable ||
      target.closest('input:not([type=checkbox]), textarea, select, [role=tablist], [role=radiogroup]') ||
      document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')
    )
      return;
    if (command) {
      event.preventDefault();
      if (!event.repeat || !desk?.busy()) desk?.command(command);
      return;
    }
    if (scroll) {
      // ↑ and ↓ scroll the page as anywhere else; from outside the text (the view, the folio) they scroll the text,
      // by the browser's own step, each press adding to a scroll still under way.
      const text = root.querySelector<HTMLElement>('.golden-document-body');
      if (!text || text.contains(target)) return;
      event.preventDefault();
      const end = text.scrollHeight - text.clientHeight;
      scrollGoal = Math.max(0, Math.min(end, (scrollGoal ?? text.scrollTop) + scroll * 40));
      text.addEventListener('scrollend', () => (scrollGoal = null), {once: true});
      text.scrollTo({
        top: scrollGoal,
        behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'
      });
      return;
    }
    const turn = root.querySelector<HTMLButtonElement>(`.golden-turn[data-action="${direction}"]`);
    if (!turn) return;
    event.preventDefault();
    // A held key turns page after page as each lands, never piling turns up behind the one under way.
    if (turn.disabled || (event.repeat && desk?.busy())) return;
    turn.focus({preventScroll: true});
    turn.click();
  };
  // The palette's Golden Edition commands arrive as an event on the place (main.ts).
  root.addEventListener('golden-command', event => {
    const name = (event as CustomEvent<string>).detail;
    if (tab !== 'Text') {
      tab = 'Text';
      void draw().then(() => desk?.command(name), report);
    } else desk?.command(name);
  });
  document.addEventListener('keydown', pageKey);

  async function load(id: string) {
    const result = await api<Preparation>(paths + '/' + id);
    if (disposed) return;
    draft = result;
    if (result.collation_ref) tab = choosable(result) && handheld() ? 'Choose' : 'Text';
    restorePlace(result);
    await draw();
  }

  function poll() {
    clearTimeout(timer);
    if (disposed || !draft || !['queued', 'running'].includes(draft.state)) return;
    timer = window.setTimeout(async () => {
      try {
        const current = await api<Preparation>(route());
        if (disposed) return;
        if (current.entity_version !== draft?.entity_version) {
          const firstText = !draft?.collation_ref && !!current.collation_ref;
          draft = current;
          if (firstText) tab = choosable(current) && handheld() ? 'Choose' : 'Text';
          if (discussionTab && tab === 'Text') poll();
          else await draw();
        } else poll();
      } catch (error) {
        report(error);
        poll();
      }
    }, 1400);
  }

  async function control(action: string, automatic?: Stage[]) {
    draft = await api<Preparation>(route() + '/control', 'POST', {
      expected_version: draft!.entity_version,
      action,
      ...(automatic ? {automatic} : {})
    });
    await draw();
  }

  /** Asks before a step that records or settles many readings at once, or freezes the edition: what it does, to how
   * many, in whose name, and how it is taken back. Resolves whether to go on. */
  function confirmStep(title: string, lines: string[], action: string) {
    return new Promise<boolean>(resolve => {
      const box = dialog(title);
      let answered = false;
      const answer = (yes: boolean) => {
        if (answered) return;
        answered = true;
        resolve(yes);
        if (box.open) box.close();
      };
      box.addEventListener('close', () => answer(false));
      box.append(
        ...lines.map(line => el('p', '', line)),
        dialogActions(
          button('Cancel', () => answer(false), 'quiet'),
          button(action, () => answer(true), 'primary')
        )
      );
    });
  }
  /** The workflow's main action. The step runs, and each step after it that is set to run on its own follows it: one
   * that reaches choosing hands the open variants to Kanava's model, and one that reaches the hand-off freezes the
   * edition, so either is asked first. */
  async function runStep(current: Preparation) {
    const order: readonly Stage[] = stages.map(([key]) => key);
    const reach: Stage[] = [current.stage];
    for (const key of order.slice(order.indexOf(current.stage) + 1)) {
      if (!current.automatic.includes(key)) break;
      reach.push(key);
    }
    const open = current.variant_count - current.decision_count;
    const choosing = reach.includes('choose') && (current.stage !== 'choose' || open > 0),
      freezing = reach.includes('handoff');
    if (choosing || freezing) {
      const lines: string[] = [];
      if (current.stage !== 'choose' && current.stage !== 'handoff')
        lines.push(
          'The steps after this one are set to run on their own (' +
            reach
              .slice(1)
              .map(key => stages.find(([name]) => name === key)![1].toLowerCase())
              .join(', ') +
            '), so the run goes on through them.'
        );
      if (choosing)
        lines.push(
          "Kanava's model chooses a reading at " +
            (current.stage === 'choose'
              ? 'each of the ' + count(open, 'open variant')
              : 'every variant left open') +
            ' and records it as Kanava’s, with its reason. Readings already recorded stay as they are, and any it' +
            ' records can be changed until the edition is frozen.'
        );
      if (freezing)
        lines.push(
          'Starting the translation project freezes the Golden Edition: its readings can no longer change. The' +
            ' project is translated from this text, and every reading keeps its witnesses and who recorded it.'
        );
      const [title, action] =
        current.stage === 'handoff'
          ? ['Freeze the Golden Edition?', 'Freeze and start translation']
          : freezing
            ? ['Run to the end and freeze the edition?', 'Run and freeze']
            : current.stage === 'choose'
              ? ['Let Kanava choose ' + count(open, 'reading') + '?', 'Let Kanava choose']
              : ['Run on into choosing readings?', 'Run'];
      if (!(await confirmStep(title, lines, action))) return;
    }
    await control('run');
  }
  /** The editor's own step: keeping the base reading at every open variant, or confirming the review. Both are asked
   * first; keeping the base can be undone at once and taken back later. */
  async function acceptStep(current: Preparation) {
    const open = current.variant_count - current.decision_count;
    const base =
      current.witnesses.find(witness => witness.witness_id === current.base_witness_id)?.name ??
      'the base witness';
    if (current.stage === 'choose') {
      if (
        open > 0 &&
        !(await confirmStep(
          'Keep the base reading at ' + count(open, 'open variant') + '?',
          [
            'This records the reading of ' +
              base +
              ' at every variant that has no reading yet, in your name, with the reason “Kept the base reading.”',
            'Readings already recorded stay. You can take this step back from Workflow until the edition is frozen.'
          ],
          'Keep base at ' + count(open, 'variant')
        ))
      )
        return;
      const before = current.last_batch?.batch;
      await control('accept');
      const batch = draft?.last_batch;
      if (batch && batch.batch !== before)
        notifyUndo('Kept the base reading at ' + count(batch.count, 'variant') + '.', () =>
          withdrawBatch(true)
        );
      return;
    }
    if (
      current.stage === 'review' &&
      !(await confirmStep(
        'Confirm the edition as reviewed?',
        [
          'You confirm the readings at all ' +
            count(current.variant_count, 'variant') +
            ' as reviewed by you. The review is recorded in your name.',
          'Changing any reading afterwards opens the review again.'
        ],
        'Confirm as reviewed'
      ))
    )
      return;
    await control('accept');
  }
  /** Takes back the last keep-the-base step: its readings that still stand open again; later readings stay. */
  async function withdrawBatch(asked = false) {
    const batch = draft?.last_batch;
    if (!batch?.remaining) return;
    if (
      !asked &&
      !(await confirmStep(
        'Take back ' + count(batch.remaining, 'kept reading') + '?',
        [
          'This withdraws the base readings the keep-base step recorded that are still as it left them, and those ' +
            count(batch.remaining, 'variant') +
            ' are open again.',
          'Readings recorded since stay. A review of the choices is void until it runs again.'
        ],
        'Take back'
      ))
    )
      return;
    await control('withdraw_batch');
  }

  /** Draws the view for the preparation as it now is. The Text view's desk stays on screen and is brought up to date. */
  async function draw(recorded?: RecordedReading) {
    if (!draft || disposed) return;
    const ticket = ++generation,
      current = draft;
    host.showProject(current.project_id);
    // Whether the edition has text to walk: the palette offers its Go commands only then (main.ts).
    root.dataset.goldenText = String(!!current.collation_ref);
    context.textContent = current.title;
    // The browser tab names the edition on screen, not the Library or a text it was opened over.
    document.title = current.title + ' — Kanava';
    if (/[ༀ-࿿]/u.test(current.title)) context.lang = 'bo';
    else context.removeAttribute('lang');
    nav.hidden = false;
    if (tab === 'Choose' && !choosable(current)) tab = current.collation_ref ? 'Text' : 'Workflow';
    for (const {name, control} of views) {
      control.hidden =
        (name === 'Text' && !current.collation_ref) || (name === 'Choose' && !choosable(current));
      control.setAttribute('aria-pressed', String(tab === name));
    }
    root.dataset.section = tab.toLowerCase();
    savePlace();
    viewControls.hidden = activity.hidden = tab !== 'Text';
    activity.replaceChildren();
    const active = ['queued', 'running'].includes(current.state);
    const status = el('span', 'muted golden-status', progress(current));
    status.setAttribute('role', 'status');
    if (tab !== 'Choose') {
      deck?.dispose();
      deck = null;
    }
    if (tab === 'Text') {
      if (!desk || desk.collation !== current.collation_ref || !root.contains(desk.root)) {
        desk?.dispose();
        root.replaceChildren();
        desk = textDesk(current);
        root.append(desk.root);
      }
      await desk.refresh(current, active, status, ticket, recorded);
    } else if (tab === 'Choose') {
      // The Deck keeps its place while the preparation changes under it; it fetches each variant itself.
      desk?.dispose();
      desk = null;
      if (!deck || !root.contains(deck.root)) {
        root.replaceChildren();
        deck = goldenDeck<Preparation>({
          route: route(),
          start: selected,
          shown: variantId => {
            selected = jumpTo = variantId;
            savePlace();
          },
          preparation: () => draft!,
          changed: next => {
            draft = next;
            void draw().catch(report);
          },
          read: variantId => {
            tab = 'Text';
            jumpTo = selected = variantId;
            readerTop = 0;
            discussionTab = false;
            void draw().catch(report);
          }
        });
        root.append(deck.root);
      }
    } else {
      desk?.dispose();
      desk = null;
      root.replaceChildren();
      if (tab === 'Sources') drawSources(current, active);
      else drawWorkflow(current, active, status);
    }
    poll();
  }

  /** The witnesses: each with its role and check, where it is, and its text and facsimile. */
  function drawSources(current: Preparation, active: boolean) {
    const list = el('section', 'golden-sources');
    list.setAttribute('aria-label', 'Witnesses');
    for (const witness of current.inputs) {
      const row = el('article', 'golden-source-row'),
        head = el('div', 'golden-source-head');
      const error = current.witness_errors[witness.witness_id];
      const verified = current.witnesses.find(w => w.witness_id === witness.witness_id);
      head.append(el('strong', 'golden-source-title', witness.name));
      if (witness.witness_id === current.base_witness_id) head.append(el('span', 'golden-tag', 'Base'));
      const check = el(
        'span',
        'golden-tag',
        error ? 'Needs attention' : verified ? 'Unicode checked' : witness.include ? 'Candidate' : 'Evidence'
      );
      check.dataset.state = error ? 'error' : verified ? 'checked' : 'pending';
      head.append(check);
      row.append(head);
      if (error) row.append(el('p', 'golden-error', error.message));
      if (witness.locator) row.append(el('p', 'muted', witness.locator));
      const links = el('p', 'golden-links');
      if (witness.source_url) links.append(labelledLink('Unicode source', witness.source_url));
      if (witness.facsimile_url) links.append(labelledLink('Facsimile', witness.facsimile_url));
      if (links.childElementCount) row.append(links);
      list.append(row);
    }
    if (!current.project_id && !active)
      list.append(
        button(
          'Edit witness list',
          () => {
            const editor = dialog('Witnesses', true),
              box = el('div', 'golden-workspace');
            const base = baseChoice(current.base_witness_id);
            const read = sourceFields(box, current.inputs, base.update);
            box.append(
              field('Base witness', base.choice),
              button(
                'Save witnesses',
                async () => {
                  draft = await api<Preparation>(route() + '/sources', 'PUT', {
                    expected_version: current.entity_version,
                    witnesses: await read(),
                    base_witness_id: base.choice.value || null
                  });
                  editor.close();
                  await draw();
                },
                'primary'
              )
            );
            editor.append(box);
          },
          'quiet golden-edit-witnesses'
        )
      );
    root.append(list);
  }

  /** The workflow: what to do now, then the steps in order, each done, current or to come, and whether it runs by
   * itself or pauses for the editor. */
  function drawWorkflow(current: Preparation, active: boolean, status: HTMLElement) {
    const form = el('div', 'golden-form');
    const activity = el('div', 'golden-actions golden-workflow-actions');
    activity.append(status);
    if (current.result)
      activity.append(
        button('Open translation project', () => host.openProject(current.result!.project_id), 'primary')
      );
    else
      activity.append(
        button(
          active
            ? 'Pause'
            : current.stage === 'handoff'
              ? 'Start translation project'
              : current.stage === 'choose'
                ? 'Let Kanava choose'
                : 'Run this step',
          () => (active ? control('pause') : runStep(current)),
          active ? 'quiet' : 'primary'
        )
      );
    if (!active && !current.result && ['extract', 'choose', 'review'].includes(current.stage)) {
      const accept =
        current.stage === 'choose'
          ? 'Keep base at remaining sites'
          : current.stage === 'review'
            ? 'Confirm as editor'
            : 'Confirm checked witnesses';
      activity.append(button(accept, () => acceptStep(current), 'quiet'));
    }
    // The last keep-the-base step can be taken back while its readings stand and the edition is not frozen.
    if (!active && !current.result && current.last_batch?.remaining)
      activity.append(
        button(
          'Take back ' + count(current.last_batch.remaining, 'kept reading'),
          () => withdrawBatch(),
          'quiet'
        )
      );
    form.append(activity);
    if (current.error) form.append(el('p', 'golden-error', current.error.message));
    for (const issue of current.review_issues)
      form.append(
        button(
          issue.reason,
          async () => {
            tab = 'Text';
            jumpTo = selected = issue.variant_id || null;
            readerTop = 0;
            discussionTab = false;
            await draw();
          },
          'quiet golden-issue'
        )
      );
    const controlled = !active && !current.result;
    const automatic = new Set(current.automatic);
    const set = (values: Stage[]) => control('configure', values);
    const workflow = el('section', 'golden-stages'),
      head = el('div', 'golden-stages-head');
    workflow.setAttribute('aria-labelledby', 'golden-stages-title');
    const title = el('h3', 'golden-stages-title', 'Steps');
    title.id = 'golden-stages-title';
    const presets = el('div', 'segmented');
    presets.setAttribute('role', 'group');
    presets.setAttribute('aria-label', 'Automation');
    for (const [label, values] of [
      ['Fully automated', stages.map(([key]) => key)],
      ['Step by step', []]
    ] as const) {
      const preset = button(label, () => set([...values]), 'segment');
      preset.disabled = !controlled;
      preset.setAttribute('aria-pressed', String(automatic.size === values.length));
      presets.append(preset);
    }
    head.append(title, presets);
    const list = el('ol', 'golden-stage-list');
    const at = current.result ? stages.length : stages.findIndex(([key]) => key === current.stage);
    for (const [index, [key, name]] of stages.entries()) {
      const item = el('li', 'golden-stage');
      item.dataset.state =
        index < at
          ? 'done'
          : index > at
            ? 'upcoming'
            : current.state === 'blocked'
              ? 'blocked'
              : active
                ? 'running'
                : 'current';
      if (index === at) item.setAttribute('aria-current', 'step');
      const mode = el('div', 'segmented golden-stage-mode');
      mode.setAttribute('role', 'group');
      mode.setAttribute('aria-label', name);
      for (const [value, label] of [
        ['automatic', 'Run automatically'],
        ['editor', 'Pause for editor']
      ] as const) {
        const choice = button(
          label,
          () => {
            if (value === 'automatic') automatic.add(key);
            else automatic.delete(key);
            return set([...automatic]);
          },
          'segment'
        );
        choice.disabled = !controlled;
        choice.setAttribute('aria-pressed', String(automatic.has(key) === (value === 'automatic')));
        mode.append(choice);
      }
      item.append(el('span', 'golden-stage-name', name), mode);
      list.append(item);
    }
    const strategy = strategies.find(item => item.value === current.strategy)?.label ?? current.strategy;
    workflow.append(head, list, el('p', 'muted golden-strategy', 'Editorial strategy · ' + strategy));
    form.append(workflow);
    root.append(form);
  }

  /** The Text view's desk: the page on the canvas and the variant inspector beside it. Both stay on screen while
   * pages turn and readings are recorded; a turn eases the page's text out and the next page in, and the inspector
   * takes the new page's first variant. */
  function textDesk(first: Preparation): Desk {
    let current = first,
      active = false,
      page: TextWindow | null = null,
      ended = false;
    let variant: Variant | undefined,
      preview: number | null = null,
      reasonDraft = '';
    let savingReading = false,
      stepping = false,
      turning = false,
      queuedTurns = 0,
      viewComplete = false;
    let conversation: PassageConversation | null = null,
      conversationFor: number | null = null;
    /** Thread counts an open conversation reported, by variant: newer than the text's until it closes. */
    const threadTotals = new Map<number, number>();
    const exhausted = new Set<number>();
    /** The inspector's record action while it shows one: ⌘↵ anywhere in the Text view records with it. */
    let recordAction: HTMLButtonElement | null = null;
    const canChoose = () =>
      !active && !current.result && ['choose', 'review', 'handoff'].includes(current.stage);
    /** A reading of the editor's own being written in the inspector: for a variant, or for words the witnesses agree
     * on (where they are in the edition, and in the text as shown, where they stay marked). */
    let adding:
      | ({site: Variant; text: string} & Editing)
      | ({
          start: number;
          end: number;
          shownStart: number;
          shownEnd: number;
          words: string;
          text: string;
        } & Editing)
      | null = null;
    /** Whether readings of one's own can be added: while choosing, unless the strategy keeps the base reading. */
    const canAdd = () => canChoose() && current.strategy !== 'faithful';
    const desk = el('div', 'golden-desk'),
      documentPane = el('section', 'golden-document');

    const previous = iconButton('left', 'Previous page', () => turnPage(-1, previous));
    const next = iconButton('right', 'Next page', () => turnPage(1, next));
    previous.disabled = next.disabled = true;
    previous.classList.add('golden-turn');
    next.classList.add('golden-turn');
    previous.setAttribute('aria-keyshortcuts', 'ArrowLeft');
    next.setAttribute('aria-keyshortcuts', 'ArrowRight');
    previous.dataset.shortcut = '←';
    next.dataset.shortcut = '→';
    const canvas = el('div', 'golden-canvas'),
      scroll = el('div', 'pane-body golden-document-body'),
      reader = el('article', 'golden-reader');
    const text = el('div', 'tibetan golden-text');
    text.lang = 'bo';
    text.tabIndex = -1;
    const folio = el('p', 'golden-folio');
    folio.setAttribute('aria-live', 'polite');
    // The folio is also the way to any page or variant by its number.
    const folioButton = button('', () => openGoTo(), 'quiet golden-folio-button');
    folio.append(folioButton);
    let goTo: FloatingPanel | null = null;
    const currentLine = el('span', 'golden-current-line');
    currentLine.setAttribute('aria-hidden', 'true');
    currentLine.hidden = true;
    reader.append(text, currentLine);
    // The bar follows its variant when the text reflows: a resize, a font arriving, the inspector opening.
    const reflow = new ResizeObserver(() => placeLine());
    reflow.observe(reader);
    void document.fonts?.ready.then(() => placeLine());
    scroll.append(reader);
    canvas.append(previous, legend, scroll, folio, next);
    documentPane.append(canvas);
    scroll.addEventListener('scroll', () => {
      if (!scroll.isConnected) return;
      readerTop = scroll.scrollTop;
      savePlaceSoon();
      if (addBubble.matches(':popover-open')) syncBubble();
    });

    witnessPanel?.dispose();
    witnessPanel = new FloatingPanel(filters, 'Visible witnesses');
    witnessPanel.body.classList.add('golden-witness-popover');
    witnessPanel.body.append(
      witnessFilter(first.witnesses, hidden, () => {
        viewComplete = false;
        exhausted.clear();
        renderText();
        renderBody(false);
        syncVariantNavigation();
        syncFilterCount();
        savePlace();
      })
    );

    const panel = el('aside', 'inspector golden-variant-panel');
    panel.setAttribute('aria-label', 'Variant inspector');
    panel.dataset.open = String(sheetOpen);
    const header = el('header', 'pane-header inspector-header'),
      heading = el('div', 'pane-heading');
    const panelTitle = el('h3', 'pane-title golden-variant-heading');
    panelTitle.tabIndex = -1;
    // Where the variant stands, with its mark as the text draws it, so the inspector and the page say the same.
    const panelState = el('p', 'pane-context golden-variant-state');
    panelState.id = 'golden-variant-state-' + crypto.randomUUID();
    panelTitle.setAttribute('aria-describedby', panelState.id);
    heading.append(panelTitle, panelState);
    const panelActions = el('div', 'pane-actions');
    const previousVariant = iconButton('up', 'Previous variant', () => stepVariant(-1, previousVariant));
    const nextVariant = iconButton('down', 'Next variant', () => stepVariant(1, nextVariant));
    const close = iconButton('close', 'Close variant inspector', closeSheet);
    close.classList.add('golden-sheet-close');
    panelActions.append(previousVariant, nextVariant, close);
    header.append(heading, panelActions);
    const tabs = el('div', 'inspector-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Variant inspector');
    const body = el('div', 'pane-body golden-variant-body'),
      footer = el('footer', 'pane-footer inspector-footer golden-decision');
    body.id = 'golden-variant-content';
    body.setAttribute('role', 'tabpanel');
    const readings = el('div', 'golden-readings');
    const threadCount = el('span', 'tab-count');
    const controls = ['Readings', 'Discussion'].map((label, index) => {
      const control = button(
        label,
        () => {
          discussionTab = index === 1;
          renderBody();
        },
        'inspector-tab'
      );
      control.id = 'golden-variant-tab-' + index;
      control.setAttribute('role', 'tab');
      control.setAttribute('aria-controls', body.id);
      tabs.append(control);
      return control;
    });
    controls[1].append(threadCount);
    tabs.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      discussionTab = event.key === 'Home' ? false : event.key === 'End' ? true : !discussionTab;
      renderBody();
      controls[Number(discussionTab)].focus();
    });
    panel.append(header, tabs, body, footer);
    desk.append(documentPane, panel);
    panel.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector('dialog[open]')) return;
      // One level at a time: Esc in the inspector goes back to the variant in the text (closing the sheet on a narrow
      // screen); from the text, the next Esc closes the place, which keeps the page, the variant and every draft. A
      // reading of one's own being written is put away first.
      event.preventDefault();
      event.stopPropagation();
      if (adding) cancelAdding();
      else if (matchMedia(compact).matches) closeSheet();
      else (text.querySelector<HTMLElement>('[aria-current=true]') ?? text).focus({preventScroll: true});
    });

    /** ⌘↵ (Ctrl+↵) records the inspector's reading from anywhere in the Text view, as it posts a note elsewhere. */
    const recordKey = (event: KeyboardEvent) => {
      if (
        event.key !== 'Enter' ||
        !(event.metaKey || event.ctrlKey) ||
        event.altKey ||
        event.shiftKey ||
        event.isComposing ||
        event.repeat ||
        event.defaultPrevented ||
        tab !== 'Text' ||
        ended ||
        !recordAction?.isConnected ||
        recordAction.disabled ||
        document.querySelector('dialog[open]')
      )
        return;
      const target = event.target;
      if (!(target instanceof Node) || (target !== document.body && !view.contains(target))) return;
      event.preventDefault();
      recordAction.click();
    };
    document.addEventListener('keydown', recordKey);

    /** Over a selection in the text: a reading of one's own for the selected words. Its button takes no focus, so the
     * selection stays (as selection_bubble.ts's do). */
    const addBubble = el('div', 'selection-bubble golden-add-bubble');
    addBubble.setAttribute('role', 'toolbar');
    addBubble.setAttribute('aria-label', 'Selection');
    addBubble.popover = 'manual';
    const editHere = button('', () => startEditing(), 'quiet golden-add-control golden-edit-control');
    editHere.append(drawIcon('editor'), el('span', '', 'Edit'));
    editHere.tabIndex = -1;
    editHere.title = 'Edit the text here (E)';
    editHere.dataset.shortcut = 'E';
    editHere.setAttribute('aria-keyshortcuts', 'E');
    editHere.addEventListener('mousedown', event => event.preventDefault());
    const addSelected = button('', () => startAdding(), 'quiet golden-add-control');
    addSelected.append(drawIcon('plus'), el('span', '', 'Add a reading'));
    addSelected.tabIndex = -1;
    addSelected.title = 'Add a reading of your own for these words (A)';
    addSelected.dataset.shortcut = 'A';
    addSelected.setAttribute('aria-keyshortcuts', 'A');
    addSelected.addEventListener('mousedown', event => event.preventDefault());
    addBubble.append(editHere, addSelected);
    document.body.append(addBubble);
    /** The selection in the text, by where it is in the text as shown (in characters); null when there is none. */
    function selectedWords() {
      const selection = document.getSelection();
      if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
      const range = selection.getRangeAt(0);
      if (!text.contains(range.commonAncestorContainer)) return null;
      const upTo = (node: Node, at: number) => {
        const before = document.createRange();
        before.setStart(text, 0);
        before.setEnd(node, at);
        return Array.from(before.toString()).length;
      };
      const start = upTo(range.startContainer, range.startOffset),
        end = upTo(range.endContainer, range.endOffset);
      return start < end ? {start, end, rect: range.getBoundingClientRect()} : null;
    }
    /** Where a click left the caret in the text, outside the variants' marks (a click there opens the variant): by
     * where it is in the text as shown. A caret at a mark's very edge is beside it, where a click just after a
     * variant leaves it. Null when it is elsewhere. */
    function caretAt() {
      const selection = document.getSelection();
      if (!selection?.isCollapsed || !selection.rangeCount) return null;
      const range = selection.getRangeAt(0),
        node = range.startContainer;
      if (!text.contains(node)) return null;
      const mark = (node instanceof Element ? node : node.parentElement)?.closest('.golden-mark');
      if (mark) {
        const into = document.createRange();
        into.selectNodeContents(mark);
        into.setEnd(node, range.startOffset);
        const before = into.toString().length;
        if (before > 0 && before < (mark.textContent ?? '').length) return null;
      }
      const before = document.createRange();
      before.setStart(text, 0);
      before.setEnd(node, range.startOffset);
      let rect = range.getClientRects()[0] ?? range.getBoundingClientRect();
      if (!rect.height) rect = (node instanceof Element ? node : node.parentElement)!.getBoundingClientRect();
      return {at: Array.from(before.toString()).length, rect};
    }
    /** The bubble follows the selection once the pointer lets go: above it, or under it when the bar is in the way. */
    let bubbleFrame = 0,
      pointing = false;
    function syncBubble() {
      cancelAnimationFrame(bubbleFrame);
      bubbleFrame = requestAnimationFrame(() => {
        const ready = !ended && !pointing && tab === 'Text' && canAdd() && !adding;
        const words = ready ? selectedWords() : null,
          caret = ready && !words ? caretAt() : null;
        if (!words && !caret) {
          if (addBubble.matches(':popover-open')) addBubble.hidePopover();
          return;
        }
        // At the caret the text is edited; selected words are edited, or given a reading to choose from.
        addSelected.hidden = !words;
        if (!addBubble.matches(':popover-open')) addBubble.showPopover();
        const {rect} = (words ?? caret)!,
          width = addBubble.offsetWidth,
          height = addBubble.offsetHeight,
          gap = 8,
          top = Math.max(0, document.querySelector('.app-bar')?.getBoundingClientRect().bottom ?? 0) + gap;
        addBubble.style.left =
          Math.round(
            Math.max(gap, Math.min(rect.left + rect.width / 2 - width / 2, innerWidth - width - gap))
          ) + 'px';
        addBubble.style.top =
          Math.round(rect.top - height - gap >= top ? rect.top - height - gap : rect.bottom + gap) + 'px';
      });
    }
    const pointerDown = (event: PointerEvent) => {
      pointing = event.button === 0 && text.contains(event.target as Node);
      if (pointing && addBubble.matches(':popover-open')) addBubble.hidePopover();
    };
    const pointerUp = () => {
      if (!pointing) return;
      pointing = false;
      syncBubble();
    };
    document.addEventListener('pointerdown', pointerDown);
    document.addEventListener('pointerup', pointerUp);
    document.addEventListener('selectionchange', syncBubble);

    // Syllables as the edition counts them (golden_collation.py SYLLABLE): ༀ on its own, or a run of letters.
    const letter = /[ཀ-ཬཱ-ྼ]/u;
    function syllables(chars: string[]) {
      const found: [number, number][] = [];
      for (let at = 0; at < chars.length; ) {
        if (chars[at] === 'ༀ') found.push([at, ++at]);
        else if (!letter.test(chars[at])) at++;
        else {
          const begin = at;
          while (at < chars.length && letter.test(chars[at])) at++;
          found.push([begin, at]);
        }
      }
      return found;
    }
    /** What a selection (in the text as shown) adds a reading to: the variant it is in, reaching out of it only over
     * spaces and punctuation; or, where it touches no variant, the words it covers, widened as the edition widens them
     * to whole syllables, up to the next one (short of a variant there). Otherwise, why neither. */
    type AddTarget =
      | {site: Variant}
      | {error: string}
      | {start: number; end: number; shift: number; words: string};
    function addTarget(start: number, end: number): AddTarget | null {
      if (!page) return null;
      const shown = variant && preview !== null ? previewReading(page, variant, preview) : page;
      const chars = Array.from(shown.text);
      const lettered = (from: number, to: number) =>
        chars.slice(from, to).some(char => char === 'ༀ' || letter.test(char));
      const touched = shown.variants.filter(site =>
        site.passage_start < site.passage_end
          ? start < site.passage_end && site.passage_start < end
          : start < site.passage_start && site.passage_start < end
      );
      if (
        touched.length === 1 &&
        !lettered(start, touched[0].passage_start) &&
        !lettered(touched[0].passage_end, end)
      )
        return {site: page.variants.find(site => site.variant_id === touched[0].variant_id)!};
      if (touched.length)
        return {
          error:
            'The selection reaches into ' +
            inSentence(siteName(touched[0])) +
            '. Select inside it, or only words outside it.'
        };
      // A reading previewed before the selection moves it on in the text as shown; the page counts without it.
      const moved =
        variant && preview !== null
          ? shown.variants.find(site => site.variant_id === variant!.variant_id)
          : null;
      const shift =
        moved && variant && moved.passage_end <= start ? moved.passage_end - variant.passage_end : 0;
      const all = Array.from(page.text),
        found = syllables(all);
      const first = found.findIndex(([, stop]) => stop > start - shift);
      let last = found.findIndex(([begin]) => begin >= end - shift);
      if (last < 0) last = found.length;
      if (first < 0 || first >= last) return {error: 'Select at least one syllable.'};
      const lo = found[first][0];
      let hi = last < found.length ? found[last][0] : all.length;
      const held = page.variants.find(site => site.passage_start >= found[last - 1][1]);
      if (held && held.passage_start < hi) hi = held.passage_start;
      return {start: lo, end: hi, shift, words: all.slice(lo, hi).join('')};
    }
    /** Opens the inspector's form for a reading of one's own: for the selected words, or else for the variant the
     * inspector shows. */
    function startAdding(from: 'selection' | 'variant' = 'selection') {
      if (canChoose() && current.strategy === 'faithful') {
        notify('A faithful edition keeps the base reading, so it takes no reading of your own.');
        return;
      }
      if (!canAdd() || !page) return;
      if (addBubble.matches(':popover-open')) addBubble.hidePopover();
      const words = from === 'selection' ? selectedWords() : null;
      if (!words) {
        if (!variant) {
          notify('Select words in the text, or open a variant, to add a reading of your own.');
          return;
        }
        adding = {site: variant, text: variant.readings[preview ?? variant.reading].text};
      } else {
        const target = addTarget(words.start, words.end);
        if (!target) return;
        if ('error' in target) {
          notify(target.error);
          return;
        }
        if ('site' in target) {
          select(target.site);
          adding = {site: target.site, text: target.site.readings[preview ?? target.site.reading].text};
        } else
          adding = {
            start: page.start + target.start,
            end: page.start + target.end,
            shownStart: target.start + target.shift,
            shownEnd: target.end + target.shift,
            words: target.words,
            text: target.words
          };
      }
      document.getSelection()?.removeAllRanges();
      sheetOpen = true;
      panel.dataset.open = 'true';
      renderVariant(false, false);
      const own = body.querySelector<HTMLTextAreaElement>('.golden-add-text');
      own?.focus({preventScroll: true});
      own?.setSelectionRange(own.value.length, own.value.length);
    }
    function cancelAdding() {
      if (!adding) return;
      adding = null;
      renderVariant(false, false);
      (text.querySelector<HTMLElement>('[aria-current=true]') ?? text).focus({preventScroll: true});
    }
    /** Adds the reading. It joins the readings there, picked and not yet recorded, as any reading picked in the
     * inspector is: the editor uses it, with a reason, as they would any other. */
    async function submitAdding() {
      if (!adding) return;
      const target = adding;
      const next = await api<Preparation & {added: {variant_id: number; site: string; reading: number}}>(
        route() + '/readings',
        'POST',
        {
          expected_version: current.entity_version,
          text: target.text,
          ...('site' in target
            ? {variant_id: target.site.variant_id}
            : {start: target.start, end: target.end})
        }
      );
      const {added, ...preparation} = next;
      keepDraft(
        current.preparation_id,
        'site' in target
          ? target.site
          : {variant_id: added.variant_id, site: added.site, reading: 0, decision: null},
        added.reading
      );
      if (adding === target) adding = null;
      draft = preparation;
      // The inspector takes the variant anew, so the new reading comes in picked.
      variant = undefined;
      preview = null;
      selected = jumpTo = added.variant_id;
      await draw();
      if (ended) return;
      const card = readings.querySelector<HTMLElement>('.golden-reading-choice[aria-checked=true]');
      card?.focus({preventScroll: true});
      // The new reading is the last card, which a short inspector can hold below its fold: show all of it, its
      // attribution too.
      (card?.closest<HTMLElement>('.golden-reading') ?? card)?.scrollIntoView({block: 'nearest'});
    }
    /** The inspector's form for a reading of one's own: what the text has there now, and the reading, which starts
     * from it. */
    function renderAdding() {
      if (!adding) return;
      const target = adding;
      disposeConversation();
      const site = 'site' in target ? target.site : null;
      const now = 'site' in target ? target.site.readings[preview ?? target.site.reading].text : target.words;
      const words = el(
        'p',
        now.trim() ? 'tibetan golden-add-words' : 'golden-add-words golden-reading-omitted',
        now.trim() ? now : 'Omitted'
      );
      if (now.trim()) words.lang = 'bo';
      const own = el('textarea', 'tibetan golden-reason golden-add-text');
      own.lang = 'bo';
      own.rows = 2;
      own.value = target.text;
      // Says why Add waits, under the reading and read with it.
      const hint = el('small', 'golden-add-hint');
      hint.id = 'hint-' + crypto.randomUUID();
      hint.setAttribute('role', 'status');
      own.setAttribute('aria-describedby', hint.id);
      const taken = new Set(
        ('site' in target ? target.site.readings : [{text: target.words}]).map(reading =>
          reading.text.normalize('NFC')
        )
      );
      const add = button('Add reading', () => submitAdding(), 'primary golden-add-submit');
      add.setAttribute('aria-keyshortcuts', 'Meta+Enter Control+Enter');
      // What ends the words here (a tsheg, a shad, a space): a reading without it runs into the words after it.
      const tail = /[^\u0f00\u0f40-\u0f6c\u0f71-\u0fbc]*$/u.exec(now)?.[0] ?? '';
      const ending = () => {
        if (!tail.trim()) return ['a space'];
        const mark = el('span', 'golden-add-ending', tail.trim());
        mark.lang = 'bo';
        return [mark, tail.endsWith(' ') ? ' and a space' : ''];
      };
      const sync = () => {
        const same = taken.has(own.value.normalize('NFC'));
        const runs = !same && !!tail && !!own.value && !own.value.endsWith(tail);
        add.disabled = same;
        if (same) hint.textContent = 'Change the words to make a reading of your own.';
        else if (runs)
          hint.replaceChildren(
            'The words here end with ',
            ...ending(),
            '; your reading does not, so it runs into the words after it.'
          );
        else hint.textContent = '';
        hint.hidden = !same && !runs;
      };
      own.addEventListener('input', () => {
        target.text = own.value;
        sync();
      });
      own.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || event.isComposing) return;
        event.preventDefault();
        event.stopPropagation();
        cancelAdding();
      });
      // What the text has there now is shown, not edited: a name over it, as a field's.
      const shown = el('div', 'field');
      shown.append(el('span', 'field-label', 'In the text now'), words);
      const written = field('Your reading', own);
      written.append(hint);
      body.replaceChildren(
        el(
          'p',
          'muted golden-add-note',
          site
            ? 'Your reading joins the witnesses’ readings at this variant. Nothing is recorded until you use it.'
            : 'The witnesses agree on these words. Your reading makes them a variant, with their words kept as its ' +
                'first reading. Nothing is recorded until you use it.'
        ),
        shown,
        written
      );
      body.scrollTop = 0;
      footer.hidden = false;
      const actions = el('div', 'golden-add-actions');
      actions.append(
        button('Cancel', () => cancelAdding(), 'quiet'),
        add
      );
      footer.replaceChildren(actions);
      recordAction = add;
      sync();
    }
    /** The words a reading of one's own is being written for stay marked in the text while the form is open. */
    function markAdding() {
      const registry = globalThis.CSS?.highlights;
      if (!registry || typeof Highlight === 'undefined') return;
      const range =
        adding && 'start' in adding
          ? rangeAt(
              text,
              adding.shownStart,
              adding.mode ? adding.shownStart + Array.from(adding.text).length : adding.shownEnd
            )
          : null;
      if (range) registry.set('golden-adding', new Highlight(range));
      else registry.delete('golden-adding');
    }

    /** The reading the text shows at a variant: the one the inspector previews there, or else its recorded reading. */
    function shownReading(site: Variant) {
      const index = site.variant_id === variant?.variant_id && preview !== null ? preview : site.reading;
      const reading = site.readings[index];
      return reading && {index, text: reading.text, mine: !!reading.added?.mine};
    }
    /** The words an edit at the caret or a selection takes in, in the text as shown: the clause around them, between
     * shads or line breaks, short of the variants on either side. A caret or selection in a variant edits it, and so
     * does a caret at the edge of a reading of one's own there: a click on a short word one wrote lands there as
     * often as in it. */
    function editWindow(from: number, to: number) {
      if (!page) return null;
      const shown = variant && preview !== null ? previewReading(page, variant, preview) : page;
      const known = (id: number) => page!.variants.find(site => site.variant_id === id)!;
      // Where the caret or selection is in the variant's reading, for the editor to put it there too.
      const within = (placed: Variant) => {
        const length = placed.passage_end - placed.passage_start;
        const at = (offset: number) => Math.max(0, Math.min(length, offset - placed.passage_start));
        return {site: known(placed.variant_id), caret: [at(from), at(to)] as [number, number]};
      };
      if (from < to) {
        const target = addTarget(from, to);
        if (target && 'site' in target)
          return within(shown.variants.find(site => site.variant_id === target.site.variant_id)!);
        if (!target || 'error' in target) return target;
      } else {
        const inside = shown.variants.find(site => site.passage_start < from && from < site.passage_end);
        if (inside) return within(inside);
        const touching = shown.variants.filter(
          site =>
            site.passage_start <= from &&
            from <= site.passage_end &&
            shownReading(known(site.variant_id))?.mine
        );
        const own = touching.find(site => site.variant_id === variant?.variant_id) ?? touching[0];
        if (own) return within(own);
      }
      const chars = Array.from(shown.text);
      let lo = 0,
        hi = chars.length;
      for (const site of shown.variants) {
        if (site.passage_end <= from) lo = Math.max(lo, site.passage_end);
        // An insertion's place bounds the words only after the caret: words may begin where it stands.
        if (site.passage_start >= to && (site.passage_start > from || site.passage_start < site.passage_end))
          hi = Math.min(hi, site.passage_start);
      }
      // Where clauses end: after a run of spaces and marks with a shad (or the like) or a line break in it.
      const gap = /[།-༔\s]/u,
        stop = /[།-༔\n]/u,
        ends: number[] = [];
      for (let at = lo; at < hi; ) {
        if (!gap.test(chars[at])) {
          at++;
          continue;
        }
        let clause = false;
        for (; at < hi && gap.test(chars[at]); at++) clause ||= stop.test(chars[at]);
        if (clause) ends.push(at);
      }
      let start = Math.max(lo, ...ends.filter(end => end <= from)),
        end = Math.min(hi, ...ends.filter(end => (from < to ? end >= to : end > to)));
      // A clause without an end in sight is taken a line or two either side, in whole syllables.
      const reach = 160;
      if (end - start > reach * 2) {
        start = Math.max(start, from - reach);
        end = Math.min(end, to + reach);
        while (start > lo && letter.test(chars[start - 1])) start--;
        while (end < hi && letter.test(chars[end])) end++;
      }
      const words = chars.slice(start, end);
      if (!syllables(words).length)
        return {
          error: 'The witnesses differ on either side of this place. Open the variant there to edit it.'
        };
      // A reading previewed before the words moves them on in the text as shown; the edition counts without it.
      const moved =
        variant && preview !== null
          ? shown.variants.find(site => site.variant_id === variant!.variant_id)
          : null;
      const shift =
        moved && variant && moved.passage_end <= start ? moved.passage_end - variant.passage_end : 0;
      return {
        start: page.start + start - shift,
        end: page.start + end - shift,
        shownStart: start,
        shownEnd: end,
        words: words.join(''),
        text: words.join(''),
        caret: [from - start, to - start] as [number, number]
      };
    }
    /** Opens the inspector's editor at the caret or the selected words, or else at the variant the inspector shows.
     * The edit is recorded at once: where the witnesses agree it is an emendation, at a variant a reading of one's own.
     * Where the text has a reading of one's own already (an emendation one made, say), that reading is changed. */
    function startEditing() {
      if (canChoose() && current.strategy === 'faithful') {
        notify('A faithful edition keeps the base reading, so its text is not edited.');
        return;
      }
      if (!canAdd() || !page) return;
      if (addBubble.matches(':popover-open')) addBubble.hidePopover();
      const words = selectedWords(),
        caret = words ? null : caretAt();
      const target = words
        ? editWindow(words.start, words.end)
        : caret
          ? editWindow(caret.at, caret.at)
          : variant
            ? {site: variant}
            : null;
      if (!target) {
        notify('Click in the text where you want to edit it, or select the words.');
        return;
      }
      if ('error' in target) {
        notify(target.error);
        return;
      }
      const version = current.entity_version;
      if ('site' in target) {
        if (target.site !== variant) select(target.site);
        const {index, text, mine} = shownReading(target.site)!;
        const caret = 'caret' in target ? target.caret : undefined;
        // One's own reading is changed where it is, not given another beside it.
        adding = mine
          ? {site: target.site, text, mode: 'change', reading: index, version, reason: '', caret}
          : {site: target.site, text, mode: 'edit', version, reason: '', caret};
      } else adding = {...target, mode: 'edit', version, reason: ''};
      openEditor();
    }
    /** Opens the editor for a reading one added oneself, at the variant the inspector shows. */
    function startChanging(index: number) {
      if (!variant || !canAdd()) return;
      adding = {
        site: variant,
        text: variant.readings[index].text,
        mode: 'change',
        reading: index,
        version: current.entity_version,
        reason: ''
      };
      openEditor();
    }
    function openEditor() {
      document.getSelection()?.removeAllRanges();
      sheetOpen = true;
      panel.dataset.open = 'true';
      renderVariant(false, false);
      const own = body.querySelector<HTMLTextAreaElement>('.golden-add-text');
      if (!own || !adding) return;
      own.focus({preventScroll: true});
      // The caret stays where it was in the text, a selection stays selected: typing goes on from there.
      const units = (count: number) => Array.from(own.value).slice(0, count).join('').length;
      const [from, to] = adding.caret ?? [Array.from(own.value).length, Array.from(own.value).length];
      own.setSelectionRange(units(from), units(to));
    }
    /** Records the edit, or the changed reading, in one step. */
    async function submitEditing() {
      if (!adding?.mode) return;
      const target = adding,
        name = 'site' in target ? siteName(target.site) : '';
      const reason = (target.reason ?? '').trim();
      type Result = Preparation & {added?: {variant_id: number; site: string; label: string}};
      let next: Result;
      if (target.mode === 'change' && 'site' in target)
        next = await api<Result>(route() + '/readings/change', 'POST', {
          expected_version: target.version,
          reading_id: target.site.readings[target.reading!].added!.reading_id,
          text: target.text,
          reason
        });
      else if ('site' in target)
        next = await api<Result>(route() + '/readings', 'POST', {
          expected_version: target.version,
          variant_id: target.site.variant_id,
          text: target.text,
          record: true,
          reason
        });
      else {
        // Only what changed is sent, with where it is: the edition takes it in whole syllables.
        const before = Array.from(target.words),
          after = Array.from(target.text);
        let head = 0,
          tail = 0;
        while (head < before.length && head < after.length && before[head] === after[head]) head++;
        while (
          tail < before.length - head &&
          tail < after.length - head &&
          before[before.length - 1 - tail] === after[after.length - 1 - tail]
        )
          tail++;
        next = await api<Result>(route() + '/readings', 'POST', {
          expected_version: target.version,
          start: target.start + head,
          end: target.start + before.length - tail,
          text: after.slice(head, after.length - tail).join(''),
          exact: true,
          record: true,
          reason
        });
      }
      const {added, ...preparation} = next;
      const site = 'site' in target ? target.site : {variant_id: added!.variant_id, site: added!.site};
      // Recorded, the edit leaves nothing for a draft to keep; a reading changed keeps its place and its draft.
      if (target.mode === 'edit') clearDraft(current.preparation_id, site);
      if (adding === target) adding = null;
      draft = preparation;
      variant = undefined;
      preview = null;
      selected = jumpTo = 'site' in target ? target.site.variant_id : added!.variant_id;
      await draw();
      if (ended) return;
      notify(
        target.mode === 'change'
          ? 'Your reading at ' + inSentence(name) + ' is changed.'
          : name
            ? 'Recorded your reading at ' + inSentence(name) + '.'
            : 'Recorded as emendation ' + added!.label + '.'
      );
      (text.querySelector<HTMLElement>('[aria-current=true]') ?? text).focus({preventScroll: true});
    }
    /** Removes a reading one added oneself, once the editor confirms what that does there. */
    function removeOwn(index: number) {
      if (!variant || !canAdd()) return;
      const site = variant,
        reading = site.readings[index];
      if (!reading.added) return;
      const own = site.readings.filter(item => item.added).length;
      const emendation = site.label?.startsWith('E') && own === 1;
      const confirmation = dialog('Remove your reading?');
      const remove = button(
        'Remove reading',
        async () => {
          remove.disabled = true;
          try {
            const next = await api<Preparation>(route() + '/readings/remove', 'POST', {
              expected_version: current.entity_version,
              reading_id: reading.added!.reading_id
            });
            confirmation.close();
            // The variant's drafts named its readings by their place, which this one leaves.
            clearDraft(current.preparation_id, site);
            if (adding && 'site' in adding && adding.site.variant_id === site.variant_id) adding = null;
            draft = next;
            variant = undefined;
            preview = null;
            selected = jumpTo = emendation ? null : site.variant_id;
            await draw();
            if (!ended) notify(emendation ? siteName(site) + ' is removed.' : 'Your reading is removed.');
          } finally {
            remove.disabled = false;
          }
        },
        'primary'
      );
      confirmation.append(
        el(
          'p',
          '',
          emendation
            ? siteName(site) + ' is removed, and the text has the witnesses’ words there again.'
            : site.reading === index
              ? 'It is the recorded reading at ' +
                inSentence(siteName(site)) +
                ', which is open again once it is removed.'
              : 'It is removed from the readings at ' + inSentence(siteName(site)) + '.'
        ),
        dialogActions(
          button('Cancel', () => confirmation.close(), 'quiet'),
          remove
        )
      );
    }
    /** The inspector's editor: the words as they read now, to change in place, with the edit shown in the text as it
     * is written; an optional reason; and one step that records it. */
    function renderEditing() {
      if (!adding?.mode) return;
      const target = adding;
      disposeConversation();
      const site = 'site' in target ? target.site : null;
      const own = el('textarea', 'tibetan golden-reason golden-add-text golden-edit-text');
      own.lang = 'bo';
      own.value = target.text;
      own.rows = Math.min(6, Math.max(2, Math.ceil(Array.from(target.text).length / 36)));
      const hint = el('small', 'golden-add-hint');
      hint.id = 'hint-' + crypto.randomUUID();
      hint.setAttribute('role', 'status');
      own.setAttribute('aria-describedby', hint.id);
      const record = button(
        target.mode === 'change' ? 'Save change' : 'Record edit',
        () => submitEditing(),
        'primary golden-add-submit'
      );
      record.setAttribute('aria-keyshortcuts', 'Meta+Enter Control+Enter');
      // Words that read as the text does here, or as another reading here, leave nothing to record.
      const texts = 'site' in target ? target.site.readings.map(reading => reading.text) : [target.words];
      const here = site ? (target.mode === 'change' ? target.reading! : (preview ?? site.reading)) : 0;
      const sync = () => {
        const form = own.value.normalize('NFC');
        const match = texts.findIndex(reading => reading.normalize('NFC') === form);
        record.disabled = match >= 0;
        hint.textContent =
          match < 0
            ? ''
            : match === here
              ? 'Change the words to make an edit.'
              : site?.label?.startsWith('E') && !site.readings[match].added
                ? 'These are the witnesses’ words: remove your reading to have them again.'
                : 'The variant has this reading already: choose it there.';
        hint.hidden = match < 0;
      };
      let frame = 0;
      own.addEventListener('input', () => {
        target.text = own.value;
        sync();
        // The text shows the edit as it is written.
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => {
          if (adding === target) renderText();
        });
      });
      own.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || event.isComposing) return;
        event.preventDefault();
        event.stopPropagation();
        cancelAdding();
      });
      const written = field(
        target.mode === 'change' ? 'Your reading' : site ? 'The reading here' : 'The text here',
        own
      );
      written.append(hint);
      const reason = el('textarea', 'golden-reason golden-edit-reason');
      reason.rows = 2;
      reason.value = target.reason ?? '';
      reason.addEventListener('input', () => (target.reason = reason.value));
      body.replaceChildren(
        el(
          'p',
          'muted golden-add-note',
          target.mode === 'change'
            ? 'The reading keeps its place among the readings here. Where it is recorded, it stays recorded with the ' +
                'new words.'
            : site
              ? 'Your words are recorded at once as this variant’s reading, beside the witnesses’ readings.'
              : 'The witnesses agree here. Your edit is recorded at once as an emendation, numbered E1, E2, … in the ' +
                'order they are made, with the witnesses’ words kept as its first reading.'
        ),
        written,
        ...(target.mode === 'change' && site?.reading !== target.reading
          ? []
          : [field('Editorial reason', reason, 'Optional')])
      );
      body.scrollTop = 0;
      footer.hidden = false;
      const actions = el('div', 'golden-add-actions');
      actions.append(
        button('Cancel', () => cancelAdding(), 'quiet'),
        record
      );
      footer.replaceChildren(actions);
      recordAction = record;
      sync();
    }

    function closeSheet() {
      sheetOpen = false;
      panel.dataset.open = 'false';
      // Closing the sheet puts away a reading of one's own being written, as Cancel does.
      if (adding) {
        adding = null;
        renderVariant(false, false);
      }
      (text.querySelector<HTMLElement>('[aria-current=true]') ?? text).focus({preventScroll: true});
    }
    const visible = (site: Variant) => markState(site, hidden).visible;
    /** Takes a variant into the inspector. Another variant, or a new recorded reading here, starts from the edition's
     * reading. Returns whether the variant changed. */
    function select(site: Variant | undefined) {
      const changed = variant?.variant_id !== site?.variant_id;
      const decided =
        !changed &&
        !!site &&
        !!variant &&
        (site.reading !== variant.reading ||
          JSON.stringify(site.decision) !== JSON.stringify(variant.decision));
      if (changed || decided) {
        // A change not yet recorded comes back with its variant, wherever it was made (this view, the Deck, another
        // window); a recorded reading has already cleared it.
        const kept = site ? readingDraft(current.preparation_id, site) : undefined;
        preview = site && kept && kept.reading !== site.reading ? kept.reading : null;
        reasonDraft = site ? draftReason(site, preview ?? site.reading, kept) : '';
      }
      if (changed) exhausted.clear();
      // Another variant puts away a reading of one's own being written.
      if (changed) adding = null;
      variant = site;
      selected = site?.variant_id ?? null;
      if (changed) savePlace();
      return changed;
    }
    function choose(site: Variant) {
      const focused = text.contains(document.activeElement);
      const top = scroll.scrollTop;
      // A variant asked for, even the one the inspector had, takes the place of words being given a reading.
      if (adding && !('site' in adding)) adding = null;
      const changed = select(site);
      sheetOpen = true;
      panel.dataset.open = 'true';
      renderVariant(changed);
      scroll.scrollTop = top;
      if (matchMedia(compact).matches) panelTitle.focus({preventScroll: true});
      else if (focused) text.querySelector<HTMLElement>('[aria-current=true]')?.focus({preventScroll: true});
    }
    /** Shows a page and the variant the inspector takes there: the one asked for, the one already selected, or the
     * page's first (last, stepping back) highlighted variant. */
    function showPage(window: TextWindow, target: 'keep' | 'first' | 'last' | number, animate = true) {
      page = window;
      offset = window.start;
      const shown = window.variants.filter(visible);
      const site =
        typeof target === 'number'
          ? window.variants.find(v => v.variant_id === target)
          : target === 'last'
            ? shown.at(-1)
            : ((target === 'keep' ? window.variants.find(v => v.variant_id === selected) : undefined) ??
              shown[0]);
      const changed = select(site);
      previous.disabled = window.previous_offset === null;
      next.disabled = window.next_offset === null;
      folioButton.textContent = 'Page ' + window.page + ' of ' + window.pages;
      folioButton.title = 'Go to a page or variant';
      folioButton.setAttribute('aria-label', folioButton.textContent + ', go to a page or variant');
      savePlace();
      prefetch(window);
      renderVariant(changed, animate);
    }
    function revealVariant() {
      const line = text.querySelector('[aria-current=true]')?.getClientRects()[0];
      if (!line) return;
      const top = scroll.getBoundingClientRect().top + scroll.clientTop;
      const bottom = top + scroll.clientHeight;
      if (line.top < top) scroll.scrollTop += line.top - top;
      else if (line.bottom > bottom) scroll.scrollTop += line.bottom - bottom;
    }
    function nearest(window: TextWindow, from: number, step: -1 | 1) {
      const entries = step === 1 ? window.variants : [...window.variants].reverse();
      return entries.find(site => (site.variant_id - from) * step > 0 && visible(site));
    }
    function edge(window: TextWindow, step: -1 | 1) {
      return (step === 1 ? window.variants.at(-1) : window.variants[0])?.variant_id;
    }
    function inEdition(id: number) {
      return id >= 1 && id <= current.variant_count;
    }
    function syncVariantNavigation() {
      for (const [step, control] of [
        [-1, previousVariant],
        [1, nextVariant]
      ] as const) {
        const boundary = page ? edge(page, step) : undefined;
        control.disabled =
          stepping ||
          turning ||
          exhausted.has(step) ||
          (step === -1 && !variant) ||
          !page ||
          boundary === undefined ||
          !(nearest(page, variant?.variant_id ?? 0, step) || inEdition(boundary + step));
      }
    }
    /** The page turn: the text eases a little towards the way it is going and fades, the next page arrives from the
     * other side. The inspector stays where it is. A turn asked for during another runs when that one lands. */
    async function swapPage(request: Promise<TextWindow>, step: -1 | 1, target: 'first' | 'last' | number) {
      turning = true;
      syncVariantNavigation();
      const shift = (direction: number) => `translateX(${direction * 0.75}rem)`;
      const leaving = reader.animate(
        [
          {opacity: 1, transform: 'none'},
          {opacity: 0, transform: shift(-step)}
        ],
        {...motion('fast'), easing: 'cubic-bezier(.4, 0, 1, 1)', fill: 'forwards'}
      );
      try {
        const [window] = await Promise.all([request, leaving.finished.catch(() => undefined)]);
        if (ended) return;
        readerTop = 0;
        jumpTo = null;
        showPage(window, target);
        scroll.scrollTop = 0;
        if (target !== 'first') revealVariant();
        leaving.cancel();
        reader.animate(
          [
            {opacity: 0, transform: shift(step)},
            {opacity: 1, transform: 'none'}
          ],
          motion('slow')
        );
      } catch (error) {
        leaving.cancel();
        throw error;
      } finally {
        turning = false;
        if (!ended) syncVariantNavigation();
      }
    }
    async function turnPage(step: -1 | 1, control: HTMLButtonElement) {
      if (turning || stepping) {
        // Every click counts: turns asked for meanwhile add up, and run as one jump once this one lands.
        queuedTurns = Math.max(-50, Math.min(50, queuedTurns + step));
        return;
      }
      const target = step === 1 ? page?.next_offset : page?.previous_offset;
      if (target === null || target === undefined) return;
      const focused = document.activeElement === control;
      // A turn that fails drops any turn asked for meanwhile, so it never runs after some later turn.
      try {
        await swapPage(pageAt(target), step, 'first');
      } catch (error) {
        queuedTurns = 0;
        throw error;
      }
      if (ended) return;
      if (focused)
        (control.disabled ? (control === next ? previous : next) : control).focus({preventScroll: true});
      await queued();
    }
    /** Turns asked for while another turn or a variant step was under way run, together, once that lands. */
    async function queued() {
      const steps = queuedTurns;
      queuedTurns = 0;
      if (!steps || ended || !page) return;
      const number = Math.max(1, Math.min(page.pages, page.page + steps));
      if (number === page.page) return;
      try {
        await swapPage(api<TextWindow>(route() + '/text?page=' + number), steps > 0 ? 1 : -1, 'first');
      } catch (error) {
        queuedTurns = 0;
        throw error;
      }
      await queued();
    }
    /** Pages either side of the one shown are fetched ahead, so a turn shows its page at once. */
    const ahead = new Map<string, Promise<TextWindow>>();
    function pageAt(offset: number) {
      const key = current.entity_version + ':' + offset;
      const known = ahead.get(key);
      if (known) return known;
      const request = api<TextWindow>(route() + '/text?offset=' + offset);
      ahead.set(key, request);
      request.catch(() => ahead.delete(key));
      while (ahead.size > 8) ahead.delete(ahead.keys().next().value!);
      return request;
    }
    function prefetch(window: TextWindow) {
      for (const offset of [window.next_offset, window.previous_offset])
        if (offset !== null) pageAt(offset).catch(() => undefined);
    }
    async function findVariant(origin: TextWindow, from: number, step: -1 | 1, currentSearch: () => boolean) {
      const nearby = nearest(origin, from, step);
      if (nearby) return {window: origin, site: nearby};
      let boundary = edge(origin, step);
      if (boundary === undefined) return;
      while (inEdition(boundary + step)) {
        const anchor: number = boundary + step;
        const window = await api<TextWindow>(route() + '/text?variant_id=' + anchor);
        if (!currentSearch()) return;
        const target = nearest(window, boundary, step);
        if (target) return {window, site: target};
        // A clipped window can omit its anchor. Always advance at least one site.
        const last = edge(window, step) ?? anchor;
        boundary = (last - anchor) * step < 0 ? anchor : last;
      }
    }
    async function stepVariant(step: -1 | 1, control: HTMLButtonElement) {
      if (stepping || turning || control.disabled || !page) return;
      const from = variant?.variant_id ?? 0,
        focused = document.activeElement === control;
      const hiddenBefore = JSON.stringify([...hidden]),
        version = current.entity_version;
      const currentSearch = () =>
        !ended &&
        version === draft?.entity_version &&
        (variant?.variant_id ?? 0) === from &&
        JSON.stringify([...hidden]) === hiddenBefore;
      stepping = true;
      syncVariantNavigation();
      try {
        const target = await findVariant(page, from, step, currentSearch);
        if (!currentSearch()) return;
        if (!target) {
          exhausted.add(step);
          return;
        }
        stepping = false;
        if (target.window === page) {
          sheetOpen = true;
          panel.dataset.open = 'true';
          renderVariant(select(target.site));
          revealVariant();
        } else await swapPage(Promise.resolve(target.window), step, target.site.variant_id);
        if (focused && !ended) (control.disabled ? panelTitle : control).focus({preventScroll: true});
      } catch (error) {
        // A failed step drops a turn asked for meanwhile, so it never runs from the page that is still showing.
        queuedTurns = 0;
        throw error;
      } finally {
        stepping = false;
        if (!ended) syncVariantNavigation();
        void queued().catch(report);
      }
    }
    /** Go to a page or a variant by its number: from the folio, or the palette. */
    let goToFields: {page: HTMLInputElement; variant: HTMLInputElement} | null = null;
    function openGoTo(focus: 'page' | 'variant' = 'page') {
      if (!goTo || !goToFields) {
        goTo = new FloatingPanel(folioButton, 'Go to');
        goTo.body.classList.add('golden-goto');
        const fields = {page: input(''), variant: input('')};
        goToFields = fields;
        const message = el('p', 'muted golden-goto-message');
        message.setAttribute('role', 'status');
        const go = async (kind: 'page' | 'variant') => {
          const wanted = fields[kind].value.trim().toUpperCase(),
            value = Number(wanted),
            last = kind === 'page' ? (page?.pages ?? 1) : collated(current);
          // A variant by the collation's number, an emendation by its own (E2).
          const emendation = kind === 'variant' && /^E[1-9][0-9]*$/.test(wanted);
          if (!emendation && (!/^[0-9]+$/.test(wanted) || value < 1 || value > last)) {
            message.textContent =
              (kind === 'page' ? 'Pages' : 'Variants') +
              ' run from 1 to ' +
              last +
              (kind === 'variant' && current.emendation_count ? '; emendations are E1, E2, …' : '') +
              '.';
            fields[kind].focus();
            return;
          }
          const found = kind === 'variant' ? await findLabel(emendation ? wanted : String(value)) : null;
          if (kind === 'variant' && !found) {
            message.textContent = 'There is no ' + (emendation ? 'emendation ' : 'variant ') + wanted + '.';
            fields[kind].focus();
            return;
          }
          message.textContent = '';
          // It closes without giving focus back to the folio, where the Enter that asked for the jump would press it
          // again; focus goes to the variant the jump shows, in the text.
          if (goTo?.open) void goTo.set(false);
          await (kind === 'page' ? showPageNumber(value) : showFound(found!));
          if (!ended)
            (text.querySelector<HTMLElement>('[aria-current=true]') ?? text).focus({preventScroll: true});
        };
        for (const kind of ['page', 'variant'] as const) {
          const control = fields[kind],
            row = el('div', 'golden-goto-row');
          // A variant field takes an emendation's E too.
          control.type = kind === 'page' ? 'number' : 'text';
          control.min = '1';
          control.inputMode = kind === 'page' ? 'numeric' : 'text';
          control.spellcheck = false;
          control.autocomplete = 'off';
          control.addEventListener('keydown', event => {
            if (event.key !== 'Enter' || event.isComposing) return;
            event.preventDefault();
            void go(kind).catch(report);
          });
          row.append(
            field(kind === 'page' ? 'Page' : 'Variant', control),
            button('Go', () => go(kind), 'quiet')
          );
          goTo.body.append(row);
        }
        goTo.body.append(message);
      }
      const fields = goToFields;
      fields.page.value = String(page?.page ?? 1);
      fields.page.max = String(page?.pages ?? 1);
      fields.page.placeholder = 'of ' + (page?.pages ?? 1);
      fields.variant.value = variant ? (variant.label ?? String(variant.variant_id)) : '';
      fields.variant.placeholder = 'of ' + collated(current) + (current.emendation_count ? ', or E1' : '');
      // The field asked for, with its number selected to type over; the panel itself starts at its first field.
      const ready = () => {
        fields[focus].focus({preventScroll: true});
        fields[focus].select();
      };
      if (goTo.open) ready();
      else void goTo.toggle().then(ready);
    }
    async function showPageNumber(number: number) {
      if (!page || number === page.page || turning || stepping) return;
      await swapPage(api<TextWindow>(route() + '/text?page=' + number), number > page.page ? 1 : -1, 'first');
    }
    /** A variant by the name readers know it by, on this page or another. */
    async function findLabel(label: string) {
      const here = page?.variants.find(site => site.label === label);
      if (here && page) return {window: page, site: here};
      try {
        const window = await api<TextWindow>(route() + '/text?label=' + encodeURIComponent(label));
        const site = window.variants.find(item => item.label === label);
        return site ? {window, site} : null;
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    }
    async function showFound(found: {window: TextWindow; site: Variant}) {
      if (turning || stepping) return;
      if (found.window === page) await showVariant(found.site.variant_id);
      else
        await swapPage(
          Promise.resolve(found.window),
          found.site.variant_id > (variant?.variant_id ?? 0) ? 1 : -1,
          found.site.variant_id
        );
    }
    async function showVariant(id: number) {
      if (turning || stepping) return;
      const here = page?.variants.find(site => site.variant_id === id);
      if (here) {
        sheetOpen = true;
        panel.dataset.open = 'true';
        if (adding && !('site' in adding)) adding = null;
        renderVariant(select(here));
        revealVariant();
        return;
      }
      await swapPage(
        api<TextWindow>(route() + '/text?variant_id=' + id),
        id > (variant?.variant_id ?? 0) ? 1 : -1,
        id
      );
    }
    /** The next (or previous) variant that still needs the editor anywhere in the edition, wrapping round, among
     * those the witness filter shows. The edition names the next one in a single request; only where the filter hides
     * it does the search go on, a page at a time. */
    async function stepOpen(step: -1 | 1) {
      if (turning || stepping || !page) return;
      const from = variant?.variant_id ?? (step === 1 ? 0 : current.variant_count + 1);
      const needed = (site: Variant) => (site.decision === null || !!site.review_issue) && visible(site);
      const ahead = (id: number, of: number) => (id - of) * step > 0;
      stepping = true;
      syncVariantNavigation();
      let found: {window: TextWindow; site: Variant} | undefined,
        filtered = false;
      try {
        let cursor = from,
          wrapped = false;
        for (let round = 0; round <= page.pages && !ended; round++) {
          const next = await api<{variant: {variant_id: number} | null}>(
            route() + '/variant?' + (step === 1 ? 'after=' : 'before=') + cursor
          );
          const id = next.variant?.variant_id;
          if (id === undefined) break;
          if (!ahead(id, cursor)) {
            if (wrapped) break;
            wrapped = true;
          }
          // Round again to where it started: every variant has been looked at.
          if (wrapped && !ahead(from, id)) break;
          const window = page.variants.some(site => site.variant_id === id)
            ? page
            : await api<TextWindow>(route() + '/text?variant_id=' + id);
          const entries = step === 1 ? window.variants : [...window.variants].reverse();
          const site = entries.find(
            site => !ahead(id, site.variant_id) && (!wrapped || ahead(from, site.variant_id)) && needed(site)
          );
          if (site) {
            found = {window, site};
            break;
          }
          filtered = true;
          cursor = edge(window, step) ?? id;
        }
      } finally {
        stepping = false;
        if (!ended) syncVariantNavigation();
      }
      if (ended) return;
      if (!found)
        notify(
          filtered
            ? 'The variants that need review are all from hidden witnesses. Show them under Visible witnesses.'
            : 'No variant needs review.'
        );
      else if (found.window === page) {
        sheetOpen = true;
        panel.dataset.open = 'true';
        renderVariant(select(found.site));
        revealVariant();
      } else await swapPage(Promise.resolve(found.window), step, found.site.variant_id);
    }
    /** The page as the text shows it: with the reading the inspector previews, or with the words being edited. */
    function shownText(): Pick<TextWindow, 'text' | 'variants'> {
      const window = page!;
      const base = variant && preview !== null ? previewReading(window, variant, preview) : window;
      if (!adding?.mode) return base;
      if ('site' in adding) {
        const {site} = adding,
          readings = [...site.readings];
        const at =
          adding.mode === 'change' ? adding.reading! : readings.push({text: '', attestations: []}) - 1;
        readings[at] = {...readings[at], text: adding.text};
        const shown = previewReading(window, {...site, readings}, at);
        return {
          ...shown,
          variants: shown.variants.map(item =>
            item.variant_id === site.variant_id ? {...item, readings} : item
          )
        };
      }
      const edit = adding,
        chars = Array.from(base.text),
        delta = Array.from(edit.text).length - (edit.shownEnd - edit.shownStart);
      return {
        text: chars.slice(0, edit.shownStart).join('') + edit.text + chars.slice(edit.shownEnd).join(''),
        variants: base.variants.map(item =>
          item.passage_start >= edit.shownEnd
            ? {...item, passage_start: item.passage_start + delta, passage_end: item.passage_end + delta}
            : item
        )
      };
    }
    function renderText() {
      if (!page) return;
      const shown = shownText();
      // The text is written anew, and a caret or selection in it would fall to its start (where the bubble would
      // then offer to edit the page's first words), so it is let go instead: a click on a variant leaves none.
      const selection = document.getSelection();
      const held = !!selection?.rangeCount && text.contains(selection.anchorNode);
      sourceRow(
        text,
        shown.text,
        shown.variants,
        variant?.variant_id ?? null,
        hidden,
        site => {
          // A selection made inside a variant's mark is for adding a reading, not a click on the mark.
          if (selectedWords()) return;
          const target = page?.variants.find(v => v.variant_id === site.variant_id);
          if (target) choose(target);
        },
        pendingVariants(current.preparation_id, page.variants)
      );
      if (held) selection!.removeAllRanges();
      markAdding();
      placeLine();
    }
    /** The margin bar beside the lines of the variant the inspector shows, over the letters' band as the highlight
     * draws it (18–82 % of each line box). */
    function placeLine() {
      const rects = [...(text.querySelector('[aria-current=true]')?.getClientRects() ?? [])];
      currentLine.hidden = !rects.length;
      if (!rects.length) return;
      const base = reader.getBoundingClientRect(),
        first = rects[0],
        last = rects[rects.length - 1];
      const top = first.top + first.height * 0.18 - base.top,
        bottom = last.top + last.height * 0.82 - base.top;
      currentLine.style.setProperty('--line-top', top + 'px');
      currentLine.style.setProperty('--line-height', Math.max(bottom - top, 4) + 'px');
    }
    /** The witness filter's button says how many witnesses are shown when some are hidden. */
    function syncFilterCount() {
      const shown = first.witnesses.filter(witness => !hidden.has(witness.witness_id)).length;
      filters.textContent =
        shown < first.witnesses.length
          ? 'Visible witnesses · ' + shown + ' of ' + first.witnesses.length
          : 'Visible witnesses';
      filters.dataset.filtered = String(shown < first.witnesses.length);
    }
    syncFilterCount();
    /** The heading's line under the title: the variant's mark as the text draws it, and where it stands. */
    function renderState() {
      panelState.replaceChildren();
      panelState.hidden = !variant && !adding;
      if (adding) {
        panelState.dataset.open = 'false';
        panelState.append(
          el(
            'span',
            'golden-variant-standing',
            'site' in adding ? variantName(adding.site, current) : 'Where the witnesses agree'
          )
        );
        return;
      }
      if (!variant) return;
      const {openReview} = markState(variant, hidden, true);
      const pending =
        preview !== null || pendingChange(variant, readingDraft(current.preparation_id, variant));
      const swatch = el('span', 'golden-key-swatch'),
        mark = el('span', 'golden-mark');
      swatch.setAttribute('aria-hidden', 'true');
      mark.dataset.open = String(openReview);
      mark.append(el('span', 'golden-highlight'));
      swatch.append(mark);
      const words = standing(variant, openReview);
      panelState.dataset.open = String(openReview);
      panelState.append(
        swatch,
        el(
          'span',
          'golden-variant-standing',
          words[0].toUpperCase() + words.slice(1) + (pending ? ' · changed, not recorded yet' : '')
        )
      );
    }
    /** The heading, tabs, readings and decision for the selected variant; the text marks it. */
    function renderVariant(changed = true, animate = true) {
      renderText();
      // A newly selected variant flashes once where it is, so the eye finds it among the page's other marks.
      if (changed && animate)
        text
          .querySelector('[aria-current=true]')
          ?.animate({filter: ['brightness(1.9)', 'none']}, motion('slow'));
      panelTitle.textContent = adding
        ? adding.mode === 'change'
          ? 'Change your reading'
          : adding.mode === 'edit'
            ? 'site' in adding
              ? 'Edit ' + inSentence(siteName(adding.site))
              : 'Edit the text'
            : 'Add a reading'
        : variant
          ? variantName(variant, current)
          : '';
      panelTitle.hidden = !variant && !adding;
      tabs.hidden = !variant || !!adding;
      renderState();
      renderThreadCount();
      syncVariantNavigation();
      renderBody(changed, animate);
    }
    function renderThreadCount() {
      const threads =
        (variant && threadTotals.get(variant.variant_id)) ??
        variant?.discussion.notes?.filter(note => !note.parent_annotation_id).length ??
        0;
      threadCount.textContent = threads ? String(threads) : '';
    }
    function disposeConversation() {
      if (conversationFor !== null) threadTotals.delete(conversationFor);
      conversation?.dispose();
      conversation = null;
      conversationFor = null;
    }
    function renderBody(changed = true, animate = true) {
      for (const [index, control] of controls.entries()) {
        const on = index === Number(discussionTab);
        control.setAttribute('aria-selected', String(on));
        control.tabIndex = on ? 0 : -1;
      }
      body.setAttribute('aria-labelledby', controls[Number(discussionTab)].id);
      if (adding) {
        if (adding.mode) renderEditing();
        else renderAdding();
        return;
      }
      if (!variant) {
        disposeConversation();
        footer.replaceChildren();
        footer.hidden = true;
        body.replaceChildren(
          el(
            'p',
            'pane-empty',
            !page?.variants.length
              ? 'No variants on this page.'
              : 'No variants from the visible witnesses on this page.'
          )
        );
        return;
      }
      if (discussionTab && current.project_id && current.discussion_edition_id) {
        footer.replaceChildren();
        footer.hidden = true;
        if (conversation && conversationFor === variant.variant_id && body.contains(conversation.root))
          return;
        disposeConversation();
        body.replaceChildren();
        body.scrollTop = 0;
        const id = variant.variant_id;
        // The tab's count follows the conversation as threads are started here, not only when the text reloads.
        conversation = discussionPane(
          body,
          host,
          current.project_id,
          current.discussion_edition_id,
          variant.discussion,
          total => {
            threadTotals.set(id, total);
            if (variant?.variant_id === id) renderThreadCount();
          }
        );
        conversationFor = variant.variant_id;
        return;
      }
      disposeConversation();
      const top = body.scrollTop;
      const notes: HTMLElement[] = [];
      if (variant.review_issue)
        notes.push(el('p', 'golden-error golden-review-issue', 'Review: ' + variant.review_issue));
      if (variant.form) notes.push(el('p', 'muted golden-form-note', formNotes[variant.form]));
      readings.replaceChildren(
        ...notes,
        readingCards(
          variant,
          current.witnesses,
          hidden,
          canChoose() ? {reading: preview ?? variant.reading, choose: selectReading} : undefined,
          canAdd() ? {change: startChanging, remove: removeOwn} : undefined
        )
      );
      // The variant takes a reading of one's own beside the witnesses' (A, or a selection in the text).
      if (canAdd()) {
        const add = button('', () => startAdding('variant'), 'quiet golden-add-reading');
        add.append(drawIcon('plus'), el('span', '', 'Add a reading'));
        add.title = 'Add a reading of your own here (A)';
        add.setAttribute('aria-keyshortcuts', 'A');
        readings.append(add);
      }
      if (!body.contains(readings)) body.replaceChildren(readings);
      body.scrollTop = changed ? 0 : top;
      if (changed && animate) readings.animate({opacity: [0.35, 1]}, motion('base'));
      updateDecision(variant);
    }
    function selectReading(reading: number) {
      if (!variant) return;
      // Focus follows the choice within the cards (arrow keys); a click elsewhere on a card leaves focus where it was.
      const within = readings.contains(document.activeElement);
      // Each reading keeps what was written for it, so going back to one brings its reason back.
      if (reading !== (preview ?? variant.reading))
        reasonDraft = draftReason(variant, reading, readingDraft(current.preparation_id, variant));
      const left = preview;
      preview = reading === variant.reading ? null : reading;
      keepDraft(current.preparation_id, variant, reading);
      renderText();
      renderState();
      // A previewed reading whose witnesses are all hidden was shown only because it was chosen: leaving it drops its card.
      if (
        left !== null &&
        left !== preview &&
        !variant.readings[left].added &&
        !visibleAttestations(variant.readings[left], hidden).length
      )
        renderBody(false);
      else {
        for (const card of readings.querySelectorAll<HTMLElement>('.golden-reading')) {
          const on = card.dataset.reading === String(reading),
            choice = card.querySelector<HTMLElement>('.golden-reading-choice');
          card.dataset.chosen = String(on);
          if (choice) {
            choice.setAttribute('aria-checked', String(on));
            choice.tabIndex = on ? 0 : -1;
          }
        }
        updateDecision(variant);
      }
      if (!within) return;
      const choice = readings.querySelector<HTMLElement>(`.golden-reading-choice[data-reading="${reading}"]`);
      choice?.focus({preventScroll: true});
      // The page stays put; only the inspector scrolls, just enough to show the chosen card, and its focused
      // reading first when the card is taller than the inspector.
      choice?.closest('.golden-reading')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
      choice?.scrollIntoView({block: 'nearest', inline: 'nearest'});
    }
    function updateDecision(site: Variant) {
      footer.replaceChildren();
      recordAction = null;
      const reading = preview ?? site.reading,
        decision = site.decision;
      const recorded =
        decision && decision.reading === reading
          ? el('p', 'golden-recorded', 'Recorded by ' + recordedBy(decision))
          : null;
      if (!canChoose()) {
        footer.hidden = !decision;
        if (decision) footer.append(el('p', 'golden-recorded', 'Recorded by ' + recordedBy(decision)));
        if (decision?.reason) footer.append(el('p', 'golden-recorded-reason', decision.reason));
        return;
      }
      footer.hidden = false;
      if (recorded) footer.append(recorded);
      if (viewComplete) {
        const finished = el('p', 'golden-recorded', 'All readings in this view are recorded.');
        finished.setAttribute('role', 'status');
        footer.append(finished);
      }
      const reason = el('textarea', 'golden-reason');
      reason.rows = 2;
      reason.value = reasonDraft;
      // A change not yet recorded says so, and can be put back to what is recorded; it is never dropped silently.
      const unsaved = el('div', 'golden-unsaved');
      unsaved.setAttribute('role', 'status');
      const discard = button(
        'Discard change',
        () => {
          clearDraft(current.preparation_id, site);
          preview = null;
          reasonDraft = draftReason(site, site.reading);
          renderText();
          renderVariant(false, false);
          footer.querySelector<HTMLElement>('.golden-record')?.focus({preventScroll: true});
        },
        'quiet golden-discard'
      );
      unsaved.append(el('span', 'golden-unsaved-text', 'Not recorded yet'), discard);
      const record = button(
        'Record reading',
        async () => {
          if (savingReading) return;
          const open = sheetOpen,
            sentDraft = JSON.stringify(readingDraft(current.preparation_id, site)),
            focused = footer.contains(document.activeElement);
          const stillHere = () =>
            !ended &&
            !stepping &&
            !turning &&
            recordAction === record &&
            variant?.variant_id === site.variant_id &&
            sheetOpen === open;
          const timing = editorTiming('reading');
          savingReading = true;
          record.disabled = true;
          record.textContent = 'Recording…';
          try {
            draft = await api<Preparation>(route() + '/reading', 'PUT', {
              expected_version: current.entity_version,
              variant_id: site.variant_id,
              reading,
              reason: reasonDraft
            });
          } catch (error) {
            savingReading = false;
            if (recordAction === record) syncRecord();
            else if (!ended && variant && !adding) updateDecision(variant);
            throw error;
          }
          savingReading = false;
          // Confirmation belongs to the write. Finding the next reading can take longer or fail.
          timing('save');
          const unchanged = sentDraft === JSON.stringify(readingDraft(current.preparation_id, site));
          if (unchanged) {
            record.textContent = 'Recorded';
            unsaved.hidden = true;
            clearDraft(current.preparation_id, site);
            if (variant?.variant_id === site.variant_id) preview = null;
          }
          await draw(unchanged && stillHere() ? {id: site.variant_id, focus: focused} : undefined);
          timing('advance');
        },
        'primary golden-record'
      );
      /** The action says what recording does here: keep the edition's reading, use another, change the reason, or
       * confirm as your own a reading Kanava, an agent or another person recorded. Nothing to record says so. */
      const syncRecord = () => {
        const changed =
          preview !== null ||
          reasonDraft.trim() !== (decision?.reading === reading ? decision.reason : '').trim();
        const mine = !!decision && recordedBy(decision) === 'you';
        const label = !decision
          ? reading === site.reading
            ? 'Keep this reading'
            : 'Use this reading'
          : decision.reading !== reading
            ? 'Use this reading'
            : changed
              ? 'Update reason'
              : mine
                ? 'Recorded'
                : 'Confirm this reading';
        record.textContent = label;
        record.classList.toggle('primary', label !== 'Recorded');
        record.classList.toggle('quiet', label === 'Recorded');
        record.disabled =
          savingReading || (reading !== 0 && current.strategy === 'faithful') || label === 'Recorded';
        const pending = preview !== null || pendingChange(site, readingDraft(current.preparation_id, site));
        unsaved.hidden = !pending;
      };
      record.setAttribute('aria-keyshortcuts', 'Meta+Enter Control+Enter');
      recordAction = record;
      if (reading !== 0 && current.strategy !== 'faithful') {
        footer.append(field('Editorial reason', reason));
        reason.addEventListener('input', () => {
          reasonDraft = reason.value;
          keepDraft(current.preparation_id, site, reading, reasonDraft);
          syncRecord();
          renderState();
        });
      }
      if (reading !== 0 && current.strategy === 'faithful')
        footer.append(el('p', 'muted', 'This strategy keeps the base reading.'));
      footer.append(unsaved, record);
      syncRecord();
    }

    return {
      root: desk,
      collation: first.collation_ref,
      busy: () => turning || stepping,
      command(name) {
        const run = (work: Promise<unknown>) => void work.catch(report);
        if (name === 'next' && !nextVariant.disabled) run(stepVariant(1, nextVariant));
        else if (name === 'previous' && !previousVariant.disabled) run(stepVariant(-1, previousVariant));
        else if (name === 'next-open') run(stepOpen(1));
        else if (name === 'previous-open') run(stepOpen(-1));
        else if (name === 'goto') openGoTo('page');
        else if (name === 'goto-variant') openGoTo('variant');
        else if (name === 'add-reading') startAdding();
        else if (name === 'edit') startEditing();
      },
      async refresh(latest, isActive, status, ticket, recorded) {
        if (current.entity_version !== latest.entity_version) viewComplete = false;
        current = latest;
        active = isActive;
        activity.append(status);
        // The variants that still need the editor, one after another across the pages.
        const flagged = new Set(current.review_issues.map(issue => issue.variant_id).filter(Boolean)).size;
        if (!current.result && current.variant_count - current.decision_count + flagged > 0) {
          const ahead = button('Next to review', () => stepOpen(1), 'quiet golden-next-open');
          ahead.setAttribute('aria-keyshortcuts', 'BracketRight');
          ahead.title = 'Next variant that needs review ( ] )';
          activity.append(ahead);
        }
        if (current.result)
          activity.append(
            button('Open translation project', () => host.openProject(current.result!.project_id), 'primary')
          );
        if (active) activity.append(button('Pause', () => control('pause'), 'quiet'));
        if (current.error || current.review_issues.length)
          activity.append(
            button(
              'Review findings',
              async () => {
                tab = 'Workflow';
                await draw();
              },
              'quiet'
            )
          );
        const anchor = recorded?.id ?? jumpTo,
          opening = page === null,
          asked = offset;
        const wasOpen = sheetOpen,
          hiddenBefore = JSON.stringify([...hidden]);
        const stillCurrent = () => ticket === generation && offset === asked && !disposed && !ended;
        const query = new URLSearchParams(
          anchor === null ? {offset: String(offset)} : {variant_id: String(anchor)}
        );
        if (recorded) {
          query.set('advance', 'true');
          for (const id of hidden) query.append('hidden', id);
        }
        let window: TextWindow;
        try {
          window = await api<TextWindow>(route() + '/text?' + query);
        } catch (error) {
          if (!recorded) throw error;
          if (!stillCurrent()) return;
          // The reading is safe. Stay on it if navigation failed, without resending the write.
          report(error);
          window = await api<TextWindow>(route() + '/text?variant_id=' + recorded.id);
        }
        // A page turned meanwhile wins: a refresh asked for the page that was left never brings the reader back to it.
        if (!stillCurrent()) return;
        if (recorded) {
          if (
            turning ||
            sheetOpen !== wasOpen ||
            variant?.variant_id !== recorded.id ||
            adding ||
            readingDraft(current.preparation_id, variant) ||
            JSON.stringify([...hidden]) !== hiddenBefore
          ) {
            await draw();
            return;
          }
          const top = window.start === asked ? scroll.scrollTop : 0;
          viewComplete = window.next_variant_id === null;
          jumpTo = null;
          showPage(window, window.next_variant_id ?? recorded.id, false);
          scroll.scrollTop = top;
          revealVariant();
          if (recorded.focus && document.activeElement === document.body)
            readings.querySelector<HTMLElement>('[aria-checked=true]')?.focus({preventScroll: true});
          return;
        }
        jumpTo = null;
        const top = scroll.scrollTop;
        showPage(window, 'keep');
        scroll.scrollTop = opening ? readerTop : top;
        if (anchor !== null) revealVariant();
      },
      dispose() {
        ended = true;
        goTo?.dispose();
        document.removeEventListener('keydown', recordKey);
        document.removeEventListener('pointerdown', pointerDown);
        document.removeEventListener('pointerup', pointerUp);
        document.removeEventListener('selectionchange', syncBubble);
        cancelAnimationFrame(bubbleFrame);
        addBubble.remove();
        globalThis.CSS?.highlights?.delete('golden-adding');
        reflow.disconnect();
        disposeConversation();
        witnessPanel?.dispose();
        witnessPanel = null;
        desk.remove();
      }
    };
  }

  async function start() {
    if (options.preparationId) {
      await load(options.preparationId);
      return;
    }
    const pending = (await api<Preparation[]>(paths)).filter(item => item.state !== 'completed');
    if (disposed) return;
    const form = el('div', 'golden-form');
    root.append(form);
    if (pending.length) {
      const list = el('div', 'golden-actions');
      for (const item of pending)
        list.append(button('Resume ' + item.title, () => load(item.preparation_id), 'quiet'));
      form.append(list);
    }
    const title = input(options.title ?? ''),
      author = input(options.author ?? ''),
      work = input('', 'WA…');
    const strategy = select(strategies, 'exceptions');
    const mode = select(
      [
        {value: 'auto', label: 'Fully automated'},
        {value: 'manual', label: 'Step by step'}
      ],
      'auto'
    );
    const fields = el('div', 'model-fields');
    fields.append(
      field('Title', title),
      field('Author', author),
      field('BDRC work ID', work),
      field('Editorial strategy', strategy),
      field('Automation', mode)
    );
    form.append(fields);
    // The first step in order: the witnesses, then the base chosen from them.
    const base = baseChoice(null);
    const witnesses = sourceFields(form, [], base.update);
    const chosen = el('div', 'model-fields');
    chosen.append(field('Base witness', base.choice, 'The witness the others are compared with.'));
    form.append(chosen);
    // The start's main action, at the end of the form and to the right, as every place's (client.ts actionBar).
    const submit = actionBar();
    submit.classList.add('golden-actions');
    submit.append(
      button(
        'Prepare Golden Edition',
        async () => {
          const result = await api<Preparation>(paths, 'POST', {
            title: title.value,
            author: author.value,
            work_id: work.value,
            strategy: strategy.value,
            automatic: mode.value === 'auto' ? stages.map(([key]) => key) : [],
            witnesses: await witnesses(),
            base_witness_id: base.choice.value || null
          });
          draft = result;
          await draw();
        },
        'primary'
      )
    );
    form.append(submit);
  }
  void start().catch(report);
  return () => {
    disposed = true;
    clearTimeout(timer);
    document.removeEventListener('keydown', pageKey);
    desk?.dispose();
    desk = null;
    deck?.dispose();
    deck = null;
    witnessPanel?.dispose();
  };
}

export async function showSourceEvidence(
  host: Host,
  projectId: string,
  editionId: string,
  segmentId: number,
  tibetan: string
) {
  const modal = dialog('Golden Edition readings', true),
    root = el('div', 'golden-workspace');
  modal.append(root);
  const evidence = await api<Evidence | null>(
    '/editions/' + editionId + '/segments/' + segmentId + '/source-evidence'
  );
  if (!modal.open) return;
  if (!evidence) {
    root.append(el('p', 'muted', 'This passage has no Golden Edition evidence.'));
    return;
  }
  const hidden = new Set<string>();
  let active = evidence.variants[0],
    pane: PassageConversation | null = null;
  modal.addEventListener('close', () => pane?.dispose());
  const mode = strategies.find(item => item.value === evidence.strategy)?.label;
  const text = el('div', 'tibetan golden-text'),
    detail = el('aside', 'golden-variant-panel');
  const readings = el('div', 'golden-readings');
  text.lang = 'bo';
  const reader = el('div', 'golden-reader'),
    split = el('div', 'golden-split');
  reader.append(witnessFilter(evidence.witnesses, hidden, updateComparison), text);
  split.append(reader, detail);
  root.append(
    el('p', 'muted', (mode ?? evidence.strategy) + ' · Reviewed by ' + recordedBy(evidence.review)),
    split
  );
  function updateComparison() {
    sourceRow(text, tibetan, evidence!.variants, active?.variant_id ?? null, hidden, next => {
      active = next;
      show();
    });
    if (active) {
      readings.replaceChildren(readingCards(active, evidence!.witnesses, hidden));
      return;
    }
    readings.replaceChildren();
    for (const witness of evidence!.witnesses) {
      if (hidden.has(witness.witness_id)) continue;
      const row = el('p', '', witness.name);
      if (witness.source_url) row.append(' ', labelledLink('Text', witness.source_url));
      if (witness.facsimile_url) row.append(' ', labelledLink('Facsimile', witness.facsimile_url));
      readings.append(row);
    }
  }
  function show() {
    pane?.dispose();
    pane = null;
    updateComparison();
    detail.replaceChildren();
    const variant = active;
    if (variant) {
      detail.append(readings);
      if (variant.decision)
        detail.append(el('p', 'golden-recorded', 'Recorded by ' + recordedBy(variant.decision)));
      if (variant.decision?.reason) detail.append(el('p', 'golden-recorded-reason', variant.decision.reason));
      detail.append(
        button(
          'Discussion',
          () => {
            pane?.dispose();
            const thread = el('div');
            detail.replaceChildren(button('Readings', show, 'quiet'), thread);
            pane = discussionPane(
              thread,
              host,
              projectId,
              evidence!.discussion_edition_id,
              variant.discussion
            );
          },
          'quiet'
        )
      );
    } else detail.append(el('p', 'muted', 'No alternative readings in this passage.'), readings);
  }
  show();
}
