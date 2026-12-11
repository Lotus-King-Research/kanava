import {actionBar, api, button, dialog, el, field, input, report, select, sessionEnded} from './client';
import {PassageConversation} from './passage_conversation';
import {iconButton} from './navigation_icons';
import {FloatingPanel} from './floating_panel';
import {compact} from './breakpoints';
import {goldenDeck} from './golden_deck';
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
}
interface Reading {
  text: string;
  attestations: Attestation[];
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
  variant_id: number;
  passage_start: number;
  passage_end: number;
  reading: number;
  needs_review?: boolean;
  readings: Reading[];
  decision: Decision | null;
  discussion: Discussion;
}
/** One fixed page of the edition: it keeps its number and contents while the edition's readings stay the same. */
interface TextWindow {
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
  decision_count: number;
  base_witness_id: string | null;
  witnesses: Witness[];
  inputs: WitnessInput[];
  witness_errors: Record<string, {message: string}>;
  error: {message: string} | null;
  review_issues: {variant_id: number; reason: string}[];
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

function highlightLegend() {
  const legend = el('ul', 'golden-legend');
  legend.id = 'golden-legend-' + crypto.randomUUID();
  legend.setAttribute('aria-label', 'Highlight legend');
  legend.hidden = true;
  for (const [label, state] of [
    ['One alternative', {density: '1'}],
    ['Two alternatives', {density: '2'}],
    ['Three or more alternatives', {density: '3'}],
    ['Needs review', {density: '0', open: 'true'}],
    ['Selected variant', {density: '0', selected: 'true'}],
    ['Additional text', {gap: 'true'}],
    ['Reading supported only by hidden witnesses', {density: '1', hiddenSupport: 'true'}]
  ] as const) {
    const item = el('li'),
      swatch = el('span', 'golden-key-swatch'),
      mark = el('span', 'golden-mark');
    swatch.setAttribute('aria-hidden', 'true');
    Object.assign(mark.dataset, state);
    if (!('gap' in state)) mark.append(el('span', 'golden-highlight'));
    swatch.append(mark);
    item.append(swatch, label);
    legend.append(item);
  }
  return legend;
}

function markState(variant: Variant, hidden: ReadonlySet<string>, selected = false) {
  const count = variant.readings.filter(
    (reading, index) => index !== variant.reading && visibleAttestations(reading, hidden).length > 0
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

function sourceRow(
  node: HTMLElement,
  text: string,
  variants: Variant[],
  selected: number | null,
  hidden: ReadonlySet<string>,
  open: (v: Variant) => void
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
    const hiddenSupport = count > 0 && !visibleAttestations(variant.readings[variant.reading], hidden).length;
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
    mark.dataset.density = String(Math.min(3, count));
    mark.dataset.gap = String(start === end);
    mark.dataset.open = String(openReview);
    mark.dataset.hiddenSupport = String(hiddenSupport);
    mark.dataset.variant = String(variant.variant_id);
    mark.setAttribute('aria-pressed', String(isSelected));
    mark.setAttribute(
      'aria-label',
      (start === end ? 'Text in another witness' : wording) +
        (count === 1 ? ', one alternative' : ', ' + count + ' alternatives') +
        (hiddenSupport ? ', chosen reading supported only by hidden witnesses' : '') +
        (openReview ? ', needs review' : ', reading reviewed')
    );
    parts.push(mark);
    cursor = end;
  }
  parts.push(...typeset(chars.slice(cursor).join('')));
  node.replaceChildren(...parts);
}

function previewReading(page: TextWindow, site: Variant, reading: number) {
  const {passage_start: start, passage_end: end} = site;
  const replacement = site.readings[reading].text,
    chars = Array.from(page.text);
  const boundary = start + Array.from(replacement).length,
    delta = boundary - end;
  return {
    text: chars.slice(0, start).join('') + replacement + chars.slice(end).join(''),
    variants: page.variants.map(variant => {
      if (variant.variant_id === site.variant_id) return {...variant, reading, passage_end: boundary};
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
        ? attestation.locators.join(', ')
        : 'Characters ' + attestation.start + '–' + attestation.end
    )
  );
  if (witness?.source_url) inner.append(labelledLink('Text', witness.source_url));
  if (witness?.facsimile_url) inner.append(labelledLink('Facsimile', witness.facsimile_url));
  if (attestation.text && attestation.text !== reading) {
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
function readingCards(variant: Variant, witnesses: Witness[], hidden: ReadonlySet<string>, picker?: Picker) {
  const list = el('div', 'golden-reading-list');
  if (picker) {
    list.setAttribute('role', 'radiogroup');
    list.setAttribute('aria-label', 'Readings');
  }
  for (const [index, reading] of variant.readings.entries()) {
    const attestations = visibleAttestations(reading, hidden);
    const recorded = variant.reading === index,
      chosen = picker ? picker.reading === index : recorded;
    if (!recorded && !chosen && !attestations.length) continue;
    const text = picker || recorded ? reading.text : attestations[0].text;
    const card = el('div', 'golden-reading');
    card.dataset.reading = String(index);
    card.dataset.chosen = String(chosen);
    // A reading is set exactly as the text is (the reader's Tibetan face, size, weight, leading and tracking).
    const quote = el(
      'span',
      text ? 'golden-reading-text tibetan' : 'golden-reading-text golden-reading-omitted',
      text || 'Omitted'
    );
    if (text) quote.lang = 'bo';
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
    if (!attestations.length)
      sources.append(el('li', 'golden-source golden-source-hidden', 'Only in hidden witnesses'));
    if (picker) {
      const choice = button('', () => picker.choose(index), 'golden-reading-choice');
      choice.setAttribute('role', 'radio');
      choice.setAttribute('aria-checked', String(chosen));
      choice.setAttribute('aria-describedby', sources.id);
      choice.dataset.reading = String(index);
      choice.tabIndex = chosen ? 0 : -1;
      choice.append(quote);
      card.append(choice, sources);
      // The whole card chooses; its links only open their source.
      card.addEventListener('click', event => {
        if (!(event.target instanceof Element) || !event.target.closest('a, button')) picker.choose(index);
      });
    } else {
      const line = el('div', 'golden-reading-line');
      line.append(quote);
      card.append(line, sources);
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

  const pageKey = (event: KeyboardEvent) => {
    const {key, target} = event;
    const direction =
      key === 'ArrowLeft' || key === 'ArrowUp'
        ? 'left'
        : key === 'ArrowRight' || key === 'ArrowDown'
          ? 'right'
          : null;
    if (
      !direction ||
      tab !== 'Text' ||
      event.defaultPrevented ||
      event.isComposing ||
      event.keyCode === 229 ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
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
    const turn = root.querySelector<HTMLButtonElement>(`.golden-turn[data-action="${direction}"]`);
    if (!turn) return;
    event.preventDefault();
    if (event.repeat || turn.disabled) return;
    turn.focus({preventScroll: true});
    turn.click();
  };
  document.addEventListener('keydown', pageKey);

  async function load(id: string) {
    const result = await api<Preparation>(paths + '/' + id);
    if (disposed) return;
    draft = result;
    if (result.collation_ref) tab = choosable(result) && handheld() ? 'Choose' : 'Text';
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

  /** Draws the view for the preparation as it now is. The Text view's desk stays on screen and is brought up to date. */
  async function draw(recorded?: RecordedReading) {
    if (!draft || disposed) return;
    const ticket = ++generation,
      current = draft;
    host.showProject(current.project_id);
    context.textContent = current.title;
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
          active ? 'Pause' : current.stage === 'handoff' ? 'Start translation project' : 'Run this step',
          () => control(active ? 'pause' : 'run'),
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
      activity.append(button(accept, () => control('accept'), 'quiet'));
    }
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
    let stepping = false,
      turning = false,
      queuedTurn: -1 | 1 | null = null,
      viewComplete = false;
    let conversation: PassageConversation | null = null,
      conversationFor: number | null = null;
    /** Thread counts an open conversation reported, by variant: newer than the text's until it closes. */
    const threadTotals = new Map<number, number>();
    const exhausted = new Set<number>();
    const canChoose = () =>
      !active && !current.result && ['choose', 'review', 'handoff'].includes(current.stage);
    const desk = el('div', 'golden-desk'),
      documentPane = el('section', 'golden-document');

    const previous = iconButton('left', 'Previous page', () => turnPage(-1, previous));
    const next = iconButton('right', 'Next page', () => turnPage(1, next));
    previous.disabled = next.disabled = true;
    previous.classList.add('golden-turn');
    next.classList.add('golden-turn');
    previous.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowUp');
    next.setAttribute('aria-keyshortcuts', 'ArrowRight ArrowDown');
    previous.dataset.shortcut = '← / ↑';
    next.dataset.shortcut = '→ / ↓';
    const canvas = el('div', 'golden-canvas'),
      scroll = el('div', 'pane-body golden-document-body'),
      reader = el('article', 'golden-reader');
    const text = el('div', 'tibetan golden-text');
    text.lang = 'bo';
    text.tabIndex = -1;
    const folio = el('p', 'golden-folio');
    folio.setAttribute('aria-live', 'polite');
    reader.append(text);
    scroll.append(reader);
    canvas.append(previous, legend, scroll, folio, next);
    documentPane.append(canvas);
    scroll.addEventListener('scroll', () => {
      if (scroll.isConnected) readerTop = scroll.scrollTop;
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
      })
    );

    const panel = el('aside', 'inspector golden-variant-panel');
    panel.setAttribute('aria-label', 'Variant inspector');
    panel.dataset.open = String(sheetOpen);
    const header = el('header', 'pane-header inspector-header'),
      heading = el('div', 'pane-heading');
    const panelTitle = el('h3', 'pane-title golden-variant-heading');
    panelTitle.tabIndex = -1;
    heading.append(panelTitle);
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
      if (event.key === 'Escape' && matchMedia(compact).matches && !event.defaultPrevented) {
        event.stopPropagation();
        closeSheet();
      }
    });

    function closeSheet() {
      sheetOpen = false;
      panel.dataset.open = 'false';
      (text.querySelector<HTMLElement>('[aria-pressed=true]') ?? text).focus({preventScroll: true});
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
        preview = null;
        reasonDraft = site?.decision?.reason ?? '';
      }
      if (changed) exhausted.clear();
      variant = site;
      selected = site?.variant_id ?? null;
      return changed;
    }
    function choose(site: Variant) {
      const focused = text.contains(document.activeElement);
      const top = scroll.scrollTop;
      const changed = select(site);
      sheetOpen = true;
      panel.dataset.open = 'true';
      renderVariant(changed);
      scroll.scrollTop = top;
      if (matchMedia(compact).matches) panelTitle.focus({preventScroll: true});
      else if (focused) text.querySelector<HTMLElement>('[aria-pressed=true]')?.focus({preventScroll: true});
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
      folio.textContent = 'Page ' + window.page + ' of ' + window.pages;
      renderVariant(changed, animate);
    }
    function revealVariant() {
      const line = text.querySelector('[aria-pressed=true]')?.getClientRects()[0];
      if (!line) return;
      const top = scroll.getBoundingClientRect().top + scroll.clientTop;
      const bottom = top + scroll.clientHeight;
      if (line.top < top) scroll.scrollTop += line.top - top;
      else if (line.bottom > bottom) scroll.scrollTop += line.bottom - bottom;
    }
    function nearest(window: TextWindow, from: number, step: -1 | 1, undecidedOnly = false) {
      const entries = step === 1 ? window.variants : [...window.variants].reverse();
      return entries.find(
        site =>
          (site.variant_id - from) * step > 0 && (!undecidedOnly || site.decision === null) && visible(site)
      );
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
        queuedTurn = step;
        return;
      }
      const target = step === 1 ? page?.next_offset : page?.previous_offset;
      if (target === null || target === undefined) return;
      const focused = document.activeElement === control;
      // A turn that fails drops any turn asked for meanwhile, so it never runs after some later turn.
      try {
        await swapPage(api<TextWindow>(route() + '/text?offset=' + target), step, 'first');
      } catch (error) {
        queuedTurn = null;
        throw error;
      }
      if (ended) return;
      if (focused)
        (control.disabled ? (control === next ? previous : next) : control).focus({preventScroll: true});
      await queued();
    }
    /** A turn asked for while another turn or a variant step was under way runs once that lands. */
    async function queued() {
      const step = queuedTurn;
      queuedTurn = null;
      if (step !== null && !ended) await turnPage(step, step === 1 ? next : previous);
    }
    async function findVariant(
      origin: TextWindow,
      from: number,
      step: -1 | 1,
      afterRecording: boolean,
      currentSearch: () => boolean
    ) {
      const nearby = nearest(origin, from, step, afterRecording);
      if (nearby) return {window: origin, site: nearby};
      let boundary = edge(origin, step),
        wrapped = false;
      if (boundary === undefined) return;
      while (true) {
        if (!inEdition(boundary + step)) {
          if (!afterRecording || wrapped) return;
          boundary = 0;
          wrapped = true;
        }
        const anchor: number = boundary + step;
        if (wrapped && anchor >= from) return;
        const window =
          wrapped && origin.variants[0]?.variant_id === anchor
            ? origin
            : await api<TextWindow>(route() + '/text?variant_id=' + anchor);
        if (!currentSearch()) return;
        const target = nearest(window, boundary, step, afterRecording);
        if (target && (!wrapped || target.variant_id < from)) return {window, site: target};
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
        const target = await findVariant(page, from, step, false, currentSearch);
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
        queuedTurn = null;
        throw error;
      } finally {
        stepping = false;
        if (!ended) syncVariantNavigation();
        void queued().catch(report);
      }
    }
    function renderText() {
      if (!page) return;
      const shown = variant && preview !== null ? previewReading(page, variant, preview) : page;
      sourceRow(text, shown.text, shown.variants, variant?.variant_id ?? null, hidden, site => {
        const target = page?.variants.find(v => v.variant_id === site.variant_id);
        if (target) choose(target);
      });
    }
    /** The heading, tabs, readings and decision for the selected variant; the text marks it. */
    function renderVariant(changed = true, animate = true) {
      renderText();
      panelTitle.textContent = variant
        ? 'Variant ' + variant.variant_id + ' of ' + current.variant_count
        : '';
      panelTitle.hidden = tabs.hidden = !variant;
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
      readings.replaceChildren(
        readingCards(
          variant,
          current.witnesses,
          hidden,
          canChoose() ? {reading: preview ?? variant.reading, choose: selectReading} : undefined
        )
      );
      if (!body.contains(readings)) body.replaceChildren(readings);
      body.scrollTop = changed ? 0 : top;
      if (changed && animate) readings.animate({opacity: [0.35, 1]}, motion('base'));
      updateDecision(variant);
    }
    function selectReading(reading: number) {
      if (!variant) return;
      // Focus follows the choice within the cards (arrow keys); a click elsewhere on a card leaves focus where it was.
      const within = readings.contains(document.activeElement);
      if (reading !== (preview ?? variant.reading))
        reasonDraft = reading === variant.reading ? (variant.decision?.reason ?? '') : '';
      const left = preview;
      preview = reading === variant.reading ? null : reading;
      renderText();
      // A previewed reading whose witnesses are all hidden was shown only because it was chosen: leaving it drops its card.
      if (left !== null && left !== preview && !visibleAttestations(variant.readings[left], hidden).length)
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
      const record = button(
        'Record reading',
        async () => {
          const open = sheetOpen,
            focused = footer.contains(document.activeElement);
          const stillHere = () =>
            !ended && !stepping && !turning && variant?.variant_id === site.variant_id && sheetOpen === open;
          record.disabled = true;
          try {
            draft = await api<Preparation>(route() + '/reading', 'PUT', {
              expected_version: current.entity_version,
              variant_id: site.variant_id,
              reading,
              reason: reasonDraft
            });
            await draw(stillHere() ? {id: site.variant_id, focus: focused} : undefined);
          } finally {
            syncRecord();
          }
        },
        'primary'
      );
      const syncRecord = () => {
        record.disabled = reading !== 0 && current.strategy === 'faithful';
      };
      record.setAttribute('aria-keyshortcuts', 'Meta+Enter Control+Enter');
      if (reading !== 0 && current.strategy !== 'faithful') {
        footer.append(field('Editorial reason', reason));
        reason.addEventListener('input', () => {
          reasonDraft = reason.value;
        });
        // ⌘↵ records from the reason, as it posts from the note composer.
        reason.addEventListener('keydown', event => {
          if (
            event.key !== 'Enter' ||
            !(event.metaKey || event.ctrlKey) ||
            event.isComposing ||
            event.repeat ||
            record.disabled
          )
            return;
          event.preventDefault();
          record.click();
        });
      }
      if (reading !== 0 && current.strategy === 'faithful')
        footer.append(el('p', 'muted', 'This strategy keeps the base reading.'));
      footer.append(record);
      syncRecord();
    }

    return {
      root: desk,
      collation: first.collation_ref,
      async refresh(latest, isActive, status, ticket, recorded) {
        if (current.entity_version !== latest.entity_version) viewComplete = false;
        current = latest;
        active = isActive;
        activity.append(status);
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
        const window = await api<TextWindow>(
          route() + '/text?' + (anchor === null ? 'offset=' + offset : 'variant_id=' + anchor)
        );
        // A page turned meanwhile wins: a refresh asked for the page that was left never brings the reader back to it.
        if (!stillCurrent()) return;
        if (recorded) {
          const currentSearch = () =>
            stillCurrent() &&
            !turning &&
            sheetOpen === wasOpen &&
            variant?.variant_id === recorded.id &&
            JSON.stringify([...hidden]) === hiddenBefore;
          if (!currentSearch()) {
            await draw();
            return;
          }
          stepping = true;
          syncVariantNavigation();
          try {
            // Hold the original canvas and inspector until the saved text's destination is known.
            const target =
              latest.decision_count < latest.variant_count
                ? await findVariant(window, recorded.id, 1, true, currentSearch).catch(error => {
                    queuedTurn = null;
                    if (currentSearch()) report(error);
                    return null;
                  })
                : undefined;
            if (!currentSearch()) {
              if (stillCurrent()) await draw();
              return;
            }
            const destination = target?.window ?? window;
            const top = destination.start === asked ? scroll.scrollTop : 0;
            viewComplete = target === undefined;
            jumpTo = null;
            showPage(destination, target?.site.variant_id ?? recorded.id, false);
            scroll.scrollTop = top;
            revealVariant();
            if (recorded.focus && document.activeElement === document.body)
              readings.querySelector<HTMLElement>('[aria-checked=true]')?.focus({preventScroll: true});
          } finally {
            stepping = false;
            if (!ended) syncVariantNavigation();
            void queued().catch(report);
          }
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
  const supportKey = el('p', 'muted', 'A dashed top edge marks support from hidden witnesses only.');
  text.lang = 'bo';
  const reader = el('div', 'golden-reader'),
    split = el('div', 'golden-split');
  reader.append(witnessFilter(evidence.witnesses, hidden, updateComparison), text, supportKey);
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
    supportKey.hidden = !text.querySelector('[data-hidden-support="true"]');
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
