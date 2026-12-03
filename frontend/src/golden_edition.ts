import {api, button, dialog, el, field, input, report, select} from './client';
import {PassageConversation} from './passage_conversation';
import {iconButton} from './navigation_icons';
import {FloatingPanel} from './floating_panel';
import {compact} from './breakpoints';
import type {SourceNoteAnchor} from './thread_composer';

const stages = [
  ['discover', 'Find witnesses'], ['verify', 'Check Unicode'], ['extract', 'Extract and verify witnesses'],
  ['collate', 'Collate'], ['choose', 'Choose readings'], ['review', 'Review the edition'], ['handoff', 'Start translation project'],
] as const;
type Stage = typeof stages[number][0];
const strategies = [
  {value: 'exceptions', label: 'Base with documented exceptions'},
  {value: 'faithful', label: 'Faithful base with apparatus'},
  {value: 'eclectic', label: 'Eclectic edition'},
];
const paths = '/golden-editions';

interface WitnessInput {
  witness_id: string; name: string; source_url: string; facsimile_url: string; locator: string;
  include: boolean; extract: boolean; begins_at: string; ends_at: string; text?: string; text_ref?: string | null;
}
interface Witness {
  witness_id: string; name: string; source_url: string; facsimile_url: string; locator: string; raw_ref: string;
}
interface Reading {text: string; attestations: {witness_id: string; text: string; start: number; end: number; locators: string[]}[]}
interface Decision {reading: number; actor: string; reason: string}
interface Discussion extends SourceNoteAnchor {segment_id: number}
interface Variant {
  variant_id: number; passage_start: number; passage_end: number; reading: number; needs_review?: boolean;
  readings: Reading[]; decision: Decision | null; discussion: Discussion;
}
interface TextWindow {text: string; start: number; next_offset: number | null; total: number; variants: Variant[]}
interface Preparation {
  preparation_id: string; title: string; strategy: string; automatic: Stage[]; stage: Stage; state: string;
  entity_version: number; project_id: string | null; discussion_edition_id: string | null;
  collation_ref: string | null; variant_count: number; decision_count: number; base_witness_id: string | null;
  witnesses: Witness[]; inputs: WitnessInput[]; witness_errors: Record<string, {message: string}>;
  error: {message: string} | null; review_issues: {variant_id: number; reason: string}[];
  result: {project_id: string; evidence_ref: string} | null;
}
interface Evidence {
  strategy: string; base_witness_id: string; witnesses: Witness[]; variants: Variant[];
  review: {actor: string}; discussion_edition_id: string;
}
interface Host {libraryId: string; openProject: (id: string) => Promise<void>}
export interface GoldenPreparationOptions {preparationId?: string; title?: string; author?: string}

function labelledLink(label: string, href: string) {
  const link = el('a', '', label);
  link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer';
  return link;
}

function witnessFilter(witnesses: Witness[], hidden: Set<string>, update: () => void) {
  const filter = el('fieldset', 'golden-witness-filter'), options = el('div', 'golden-actions');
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
    ['Reading supported only by hidden witnesses', {density: '1', hiddenSupport: 'true'}],
  ] as const) {
    const item = el('li'), swatch = el('span', 'golden-key-swatch'), mark = el('span', 'golden-mark');
    swatch.setAttribute('aria-hidden', 'true');
    Object.assign(mark.dataset, state);
    if (!('gap' in state)) mark.append(el('span', 'golden-highlight'));
    swatch.append(mark); item.append(swatch, label); legend.append(item);
  }
  return legend;
}

function markState(variant: Variant, hidden: ReadonlySet<string>, selected = false) {
  const count = variant.readings.filter((reading, index) =>
    index !== variant.reading && visibleAttestations(reading, hidden).length > 0).length;
  const openReview = variant.needs_review ?? variant.decision === null;
  const visible = count > 0 || variant.passage_start !== variant.passage_end && (openReview || selected);
  return {count, openReview, visible};
}

function sourceRow(node: HTMLElement, text: string, variants: Variant[], selected: number | null,
    hidden: ReadonlySet<string>, open: (v: Variant) => void) {
  const chars = Array.from(text), parts: Node[] = [];
  let cursor = 0;
  for (const variant of variants) {
    const start = variant.passage_start, end = variant.passage_end;
    const isSelected = selected === variant.variant_id;
    const {count, openReview, visible} = markState(variant, hidden, isSelected);
    if (!visible) continue;
    const hiddenSupport = count > 0 && !visibleAttestations(variant.readings[variant.reading], hidden).length;
    parts.push(document.createTextNode(chars.slice(cursor, start).join('')));
    const wording = chars.slice(start, end).join('');
    const mark = el('span', 'golden-mark');
    for (const fragment of wording.split(/(\n+)/)) {
      if (fragment.startsWith('\n')) mark.append(fragment);
      else if (fragment) mark.append(el('span', 'golden-highlight', fragment));
    }
    mark.setAttribute('role', 'button'); mark.tabIndex = 0;
    mark.onclick = () => open(variant);
    mark.onkeydown = event => {
      if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); open(variant);}
    };
    mark.dataset.density = String(Math.min(3, count));
    mark.dataset.gap = String(start === end);
    mark.dataset.open = String(openReview);
    mark.dataset.hiddenSupport = String(hiddenSupport);
    mark.dataset.variant = String(variant.variant_id);
    mark.setAttribute('aria-pressed', String(isSelected));
    mark.setAttribute('aria-label', (start === end ? 'Text in another witness' : wording) +
      (count === 1 ? ', one alternative' : ', ' + count + ' alternatives') +
      (hiddenSupport ? ', chosen reading supported only by hidden witnesses' : '') +
      (openReview ? ', needs review' : ', reading reviewed'));
    parts.push(mark);
    cursor = end;
  }
  parts.push(document.createTextNode(chars.slice(cursor).join('')));
  node.replaceChildren(...parts);
}

function previewReading(page: TextWindow, site: Variant, reading: number) {
  const {passage_start: start, passage_end: end} = site;
  const replacement = site.readings[reading].text, chars = Array.from(page.text);
  const boundary = start + Array.from(replacement).length, delta = boundary - end;
  return {
    text: chars.slice(0, start).join('') + replacement + chars.slice(end).join(''),
    variants: page.variants.map(variant => {
      if (variant.variant_id === site.variant_id) return {...variant, reading, passage_end: boundary};
      if (variant.variant_id < site.variant_id) return variant;
      return {...variant, passage_start: variant.passage_start + delta, passage_end: variant.passage_end + delta};
    }),
  };
}

function readingRows(variant: Variant, witnesses: Witness[], hidden: ReadonlySet<string>,
    picker?: {reading: number; choose: (reading: number) => void}) {
  const rows: HTMLElement[] = [];
  for (const [index, reading] of variant.readings.entries()) {
    const attestations = visibleAttestations(reading, hidden);
    const inEdition = variant.reading === index;
    const preview = picker?.reading === index && !inEdition;
    if (!inEdition && !preview && !attestations.length) continue;
    const text = inEdition || picker ? reading.text : attestations[0].text;
    const card = el('div', 'golden-reading'), quote = el('span', text ? '' : 'muted', text || 'Text absent at this position');
    if (text) quote.lang = 'bo';
    if (picker) {
      const choose = button('', () => picker.choose(index), 'quiet golden-reading-choice');
      choose.dataset.reading = String(index);
      choose.setAttribute('aria-pressed', String(picker.reading === index));
      choose.append(quote); card.append(choose);
    } else {
      const line = el('div'); line.append(quote); card.append(line);
    }
    if (inEdition) {
      const state = variant.decision ? 'Recorded by ' + variant.decision.actor : 'In edition';
      card.append(el('span', 'muted', attestations.length ? state : state + ' · Supported only by hidden witnesses'));
    }
    if (preview) card.append(el('span', 'muted', 'Preview'));
    for (const attestation of attestations) {
      const witness = witnesses.find(w => w.witness_id === attestation.witness_id);
      const row = el('div', 'golden-attestation');
      row.append(el('p', '', witness?.name ?? attestation.witness_id));
      row.append(el('p', 'muted', attestation.locators.length ? attestation.locators.join(', ') :
        'Scalars ' + attestation.start + '–' + attestation.end));
      const links = el('div', 'golden-links');
      if (witness?.source_url) links.append(labelledLink('Text', witness.source_url));
      if (witness?.facsimile_url) links.append(labelledLink('Facsimile', witness.facsimile_url));
      if (links.childElementCount) row.append(links);
      if (attestation.text !== text && attestation.text) {
        const wording = el('p', '', attestation.text); wording.lang = 'bo'; row.append(wording);
      }
      card.append(row);
    }
    rows.push(card);
  }
  return rows;
}

function discussionPane(root: HTMLElement, host: Host, projectId: string, editionId: string, target: Discussion) {
  const pane = new PassageConversation({
    projectId, editionId, libraryId: host.libraryId, segmentId: target.segment_id,
    sourceAnchor: {start: target.start, end: target.end, text: target.text},
    prepare: async () => {},
  });
  root.append(pane.root);
  void pane.mount().catch(report);
  return pane;
}

function sourceFields(root: HTMLElement, previous: WitnessInput[] = []) {
  const rows = el('div', 'golden-input-list');
  const editors: (() => Promise<WitnessInput>)[] = [];
  function add(witness?: WitnessInput) {
    const row = el('fieldset', 'golden-witness-fields');
    const name = input(witness?.name ?? '');
    const key = input(witness?.witness_id ?? '');
    const locator = input(witness?.locator ?? '');
    const source = input(witness?.source_url ?? '');
    const facsimile = input(witness?.facsimile_url ?? '');
    const text = el('textarea', 'tibetan'); text.rows = 2;
    const from = input(witness?.begins_at ?? ''), through = input(witness?.ends_at ?? '');
    const treatment = select([{value: 'text', label: 'Use Unicode'}, {value: 'evidence', label: 'Keep as evidence'},
      {value: 'extract', label: 'Extract Unicode from PDF'}], witness?.extract ? 'extract' : witness && !witness.include ? 'evidence' : 'text');
    const read = async () => {
      let content = text.value || undefined;
      if (treatment.value !== 'extract' && !content && witness?.text_ref) {
        const response = await fetch('/api/artifacts/' + witness.text_ref);
        if (!response.ok) throw new Error('The saved witness text could not be loaded.');
        content = await response.text();
      }
      return {witness_id: key.value.trim() || name.value.trim(), name: name.value.trim(),
        source_url: source.value.trim(), facsimile_url: facsimile.value.trim(), locator: locator.value.trim(),
        include: treatment.value !== 'evidence', extract: treatment.value === 'extract',
        begins_at: from.value, ends_at: through.value, ...(content === undefined || treatment.value === 'extract' ? {} : {text: content})};
    };
    editors.push(read);
    row.append(el('legend', '', 'Witness'), field('Edition', name), field('Print witness ID', key), field('Locator', locator),
      field('Unicode URL', source), field('Facsimile URL', facsimile), field('Use', treatment),
      field('Tibetan Unicode', text, witness?.text_ref ? 'Saved Unicode is retained when this field is blank.' : undefined),
      field('First exact reading', from), field('Last exact reading', through),
      button('Remove witness', () => {editors.splice(editors.indexOf(read), 1); row.remove();}, 'quiet'));
    rows.append(row);
  }
  previous.forEach(add);
  root.append(rows, button('Add witness', () => add(), 'quiet'));
  return () => Promise.all(editors.map(read => read()));
}

export function prepareGoldenEdition(root: HTMLElement, actions: HTMLElement, context: HTMLElement,
    host: Host & {showProject: (id: string | null) => void}, options: GoldenPreparationOptions = {}) {
  root.classList.add('golden-workspace');
  const nav = el('nav', 'segmented'); nav.setAttribute('aria-label', 'Source preparation views'); nav.hidden = true;
  const viewBar = el('div', 'golden-view-bar'), viewControls = el('div', 'golden-view-controls'), activity = el('div', 'golden-view-activity');
  const filters = button('Visible witnesses', () => witnessPanel?.toggle(), 'quiet');
  const legend = highlightLegend(), legendToggle = el('input');
  legendToggle.type = 'checkbox'; legendToggle.setAttribute('role', 'switch'); legendToggle.setAttribute('aria-controls', legend.id);
  legendToggle.onchange = () => {legend.hidden = !legendToggle.checked;};
  const legendField = field('Legend', legendToggle); legendField.classList.add('golden-legend-control');
  viewControls.append(filters, legendField); viewControls.hidden = activity.hidden = true;
  viewBar.append(nav, viewControls, activity); actions.prepend(viewBar);
  const view = root.parentElement ?? root;
  const hidden = new Set<string>();
  let draft: Preparation | null = null, timer = 0, conversation: PassageConversation | null = null;
  let tab = 'Workflow', selected: number | null = null, jumpTo: number | null = null, offset = 0, discussionTab = false;
  let readerTop = 0, generation = 0, disposed = false, sheetOpen = false;
  // A page boundary can extend past the nominal length to finish a syllable.
  const previousPages = new Map<number, number>();
  let pagingCollation: string | null = null;
  let witnessPanel: FloatingPanel | null = null;
  const route = () => paths + '/' + draft!.preparation_id;
  const views = ['Text', 'Sources', 'Workflow'].map(name => {
    const control = button(name, async () => {tab = name; await draw();}, 'segment');
    nav.append(control); return {name, control};
  });

  const pageKey = (event: KeyboardEvent) => {
    const {key, target} = event;
    const direction = key === 'ArrowLeft' || key === 'ArrowUp' ? 'left' : key === 'ArrowRight' || key === 'ArrowDown' ? 'right' : null;
    if (!direction || tab !== 'Text' || event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (!(target instanceof HTMLElement) || (target !== document.body && !view.contains(target)) ||
        target.isContentEditable || target.closest('input:not([type=checkbox]), textarea, select, [role=tablist]') ||
        document.querySelector('dialog[open], .floating-panel:popover-open:not([inert])')) return;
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
    if (result.collation_ref) tab = 'Text';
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
          if (firstText) tab = 'Text';
          if (discussionTab && tab === 'Text') poll(); else await draw();
        } else poll();
      } catch (error) {report(error); poll();}
    }, 1400);
  }

  async function control(action: string, automatic?: Stage[]) {
    draft = await api<Preparation>(route() + '/control', 'POST', {expected_version: draft!.entity_version,
      action, ...(automatic ? {automatic} : {})});
    await draw();
  }

  async function draw(window?: TextWindow) {
    if (!draft || disposed) return;
    const ticket = ++generation, current = draft;
    conversation?.dispose(); conversation = null;
    witnessPanel?.dispose(); witnessPanel = null;
    host.showProject(current.project_id);
    context.textContent = current.title;
    if (/[ༀ-࿿]/u.test(current.title)) context.lang = 'bo'; else context.removeAttribute('lang');
    nav.hidden = false;
    for (const {name, control} of views) {
      control.hidden = name === 'Text' && !current.collation_ref;
      control.setAttribute('aria-pressed', String(tab === name));
    }
    root.dataset.section = tab.toLowerCase();
    viewControls.hidden = activity.hidden = tab !== 'Text';
    activity.replaceChildren();
    const stage = stages.find(([key]) => key === current.stage)?.[1];
    const active = ['queued', 'running'].includes(current.state);
    const status = el('span', 'muted golden-status', current.result ? 'Golden Edition frozen' : stage + ' · ' + current.state);
    status.setAttribute('role', 'status');
    root.replaceChildren();
    if (tab === 'Text') await drawText(current, active, status, ticket, window);
    else {
      if (tab === 'Sources') drawSources(current, active);
      else drawWorkflow(current, active, status);
    }
    poll();
  }

  function drawSources(current: Preparation, active: boolean) {
    const list = el('section', 'golden-sources');
    for (const witness of current.inputs) {
      const row = el('div', 'golden-source-row');
      row.append(el('strong', '', witness.name));
      const error = current.witness_errors[witness.witness_id];
      const verified = current.witnesses.find(w => w.witness_id === witness.witness_id);
      row.append(el('span', 'muted', error?.message ?? (verified ? 'Unicode checked' : witness.include ? 'Candidate' : 'Evidence')));
      if (witness.locator) row.append(el('p', 'muted', witness.locator));
      if (witness.source_url) row.append(labelledLink('Unicode source', witness.source_url));
      if (witness.facsimile_url) row.append(labelledLink('Facsimile', witness.facsimile_url));
      list.append(row);
    }
    if (!current.project_id && !active) list.append(button('Edit witness list', () => {
      const editor = dialog('Witnesses', true), box = el('div', 'golden-workspace');
      const read = sourceFields(box, current.inputs);
      const base = input(current.base_witness_id ?? '');
      box.append(field('Base witness ID', base), button('Save witnesses', async () => {
        draft = await api<Preparation>(route() + '/sources', 'PUT', {
          expected_version: current.entity_version, witnesses: await read(), base_witness_id: base.value.trim() || null,
        });
        editor.close(); await draw();
      }, 'primary'));
      editor.append(box);
    }, 'quiet'));
    root.append(list);
  }

  function drawWorkflow(current: Preparation, active: boolean, status: HTMLElement) {
    const form = el('div', 'golden-form');
    const activity = el('div', 'golden-actions'); activity.append(status);
    if (current.result) activity.append(button('Open translation project', () => host.openProject(current.result!.project_id), 'primary'));
    else activity.append(button(active ? 'Pause' : current.stage === 'handoff' ? 'Start translation project' : 'Run this step',
      () => control(active ? 'pause' : 'run'), active ? 'quiet' : 'primary'));
    if (!active && !current.result && ['extract', 'choose', 'review'].includes(current.stage)) {
      const accept = current.stage === 'choose' ? 'Keep base at remaining sites' :
        current.stage === 'review' ? 'Confirm as editor' : 'Confirm checked witnesses';
      activity.append(button(accept, () => control('accept'), 'quiet'));
    }
    form.append(activity);
    if (current.error) form.append(el('p', 'golden-error', current.error.message));
    for (const issue of current.review_issues) form.append(button(issue.reason, async () => {
      tab = 'Text'; jumpTo = selected = issue.variant_id || null; readerTop = 0; discussionTab = false; await draw();
    }, 'quiet golden-issue'));
    const controlled = !active && !current.result;
    const automatic = new Set(current.automatic), group = el('div', 'golden-actions');
    const set = (values: Stage[]) => control('configure', values);
    for (const [label, values] of [['Fully automated', stages.map(([key]) => key)], ['Step by step', []]] as const) {
      const preset = button(label, () => set([...values]), 'quiet');
      preset.disabled = !controlled;
      preset.setAttribute('aria-pressed', String(automatic.size === values.length)); group.append(preset);
    }
    const workflow = el('section', 'golden-stages'); workflow.append(group);
    for (const [key, title] of stages) {
      const choice = select([{value: 'automatic', label: 'Run automatically'}, {value: 'editor', label: 'Pause for editor'}],
        automatic.has(key) ? 'automatic' : 'editor');
      choice.disabled = !controlled;
      choice.onchange = () => {
        if (choice.value === 'automatic') automatic.add(key); else automatic.delete(key);
        void set([...automatic]).catch(report);
      };
      workflow.append(field(title, choice));
    }
    const strategy = strategies.find(item => item.value === current.strategy)?.label ?? current.strategy;
    workflow.append(el('p', 'muted', strategy));
    form.append(workflow); root.append(form);
  }

  async function drawText(current: Preparation, active: boolean, status: HTMLElement, ticket: number, loaded?: TextWindow) {
    const reveal = jumpTo !== null;
    const params = jumpTo === null ? 'offset=' + offset : 'variant_id=' + jumpTo;
    const page = loaded ?? await api<TextWindow>(route() + '/text?' + params);
    if (ticket !== generation || disposed) return;
    jumpTo = null;
    offset = page.start;
    if (pagingCollation !== current.collation_ref) {previousPages.clear(); pagingCollation = current.collation_ref;}
    const desk = el('div', 'golden-desk'), documentPane = el('section', 'golden-document');
    const navigate = async (start: number, control: HTMLButtonElement) => {
      const focused = document.activeElement === control;
      offset = start; selected = null; readerTop = 0; sheetOpen = discussionTab = false; await draw();
      if (focused && !disposed) {
        const same = root.querySelector<HTMLButtonElement>(`[data-action="${control.dataset.action}"]`);
        (same && !same.disabled ? same : root.querySelector<HTMLButtonElement>('.golden-turn:not(:disabled)'))?.focus({preventScroll: true});
      }
    };
    const previous = iconButton('left', 'Previous page', () => navigate(previousPages.get(page.start) ?? Math.max(0, page.start - 1200), previous));
    const next = iconButton('right', 'Next page', async () => {
      if (page.next_offset === null) return;
      previousPages.set(page.next_offset, page.start);
      await navigate(page.next_offset, next);
    });
    previous.disabled = page.start === 0; next.disabled = page.next_offset === null;
    previous.classList.add('golden-turn'); next.classList.add('golden-turn');
    previous.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowUp');
    next.setAttribute('aria-keyshortcuts', 'ArrowRight ArrowDown');
    previous.dataset.shortcut = '← / ↑'; next.dataset.shortcut = '→ / ↓';
    witnessPanel = new FloatingPanel(filters, 'Visible witnesses');
    witnessPanel.body.classList.add('golden-witness-popover');
    witnessPanel.body.append(witnessFilter(current.witnesses, hidden, () => {
      exhausted.clear(); updateComparison();
    }));
    activity.append(status);
    if (current.result) activity.append(button('Open translation project', () => host.openProject(current.result!.project_id), 'primary'));
    if (active) activity.append(button('Pause', () => control('pause'), 'quiet'));
    if (current.error || current.review_issues.length) activity.append(button('Review findings', async () => {
      tab = 'Workflow'; await draw();
    }, 'quiet'));

    const canvas = el('div', 'golden-canvas'), scroll = el('div', 'pane-body golden-document-body'), reader = el('article', 'golden-reader');
    const text = el('div', 'tibetan golden-text'); text.lang = 'bo'; text.tabIndex = -1;
    reader.append(text); scroll.append(reader);
    canvas.append(previous, legend, scroll, next); documentPane.append(canvas);
    scroll.addEventListener('scroll', () => {if (scroll.isConnected) readerTop = scroll.scrollTop;});

    const panel = el('aside', 'inspector golden-variant-panel');
    panel.setAttribute('aria-label', 'Variant inspector');
    panel.dataset.open = String(sheetOpen);
    const header = el('header', 'pane-header inspector-header'), heading = el('div', 'pane-heading');
    const panelTitle = el('h3', 'pane-title golden-variant-heading');
    panelTitle.tabIndex = -1; heading.append(panelTitle);
    const panelActions = el('div', 'pane-actions');
    const previousVariant = iconButton('up', 'Previous variant', () => stepVariant(-1, previousVariant));
    const nextVariant = iconButton('down', 'Next variant', () => stepVariant(1, nextVariant));
    const close = iconButton('close', 'Close variant inspector', closeSheet);
    close.classList.add('golden-sheet-close'); panelActions.append(previousVariant, nextVariant, close);
    header.append(heading, panelActions);
    const tabs = el('div', 'inspector-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Variant inspector');
    const body = el('div', 'pane-body'), footer = el('footer', 'pane-footer inspector-footer golden-decision');
    body.id = 'golden-variant-content'; body.setAttribute('role', 'tabpanel');
    const readings = el('div', 'golden-readings');
    const controls = ['Readings', 'Discussion'].map((label, index) => {
      const control = button(label, () => {discussionTab = index === 1; update();}, 'inspector-tab');
      control.id = 'golden-variant-tab-' + index;
      control.setAttribute('role', 'tab'); control.setAttribute('aria-controls', body.id); tabs.append(control); return control;
    });
    tabs.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      discussionTab = event.key === 'Home' ? false : event.key === 'End' ? true : !discussionTab;
      update(); controls[Number(discussionTab)].focus();
    });
    panel.append(header, tabs, body, footer);
    desk.append(documentPane, panel); root.append(desk);
    let variant = page.variants.find(v => v.variant_id === selected), preview: number | null = null;
    let reasonDraft = variant?.decision?.reason ?? '';
    let stepping = false;
    const exhausted = new Set<number>();
    const canChoose = !active && !current.result && ['choose', 'review', 'handoff'].includes(current.stage);
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape' && matchMedia(compact).matches && !event.defaultPrevented) {
        event.stopPropagation(); closeSheet();
      }
    });

    function closeSheet() {
      sheetOpen = false; panel.dataset.open = 'false';
      (text.querySelector<HTMLElement>('[aria-pressed=true]') ?? text).focus({preventScroll: true});
    }
    function choose(next: Variant) {
      const focused = text.contains(document.activeElement);
      const top = scroll.scrollTop;
      if (variant?.variant_id !== next.variant_id) {preview = null; reasonDraft = next.decision?.reason ?? ''; exhausted.clear();}
      variant = next; selected = next.variant_id;
      sheetOpen = true; panel.dataset.open = 'true'; update();
      scroll.scrollTop = top;
      if (matchMedia(compact).matches) panelTitle.focus({preventScroll: true});
      else if (focused) text.querySelector<HTMLElement>('[aria-pressed=true]')?.focus({preventScroll: true});
    }
    function revealVariant() {
      const line = text.querySelector('[aria-pressed=true]')?.getClientRects()[0];
      if (!line) return;
      const top = scroll.getBoundingClientRect().top + scroll.clientTop;
      const bottom = top + scroll.clientHeight;
      if (line.top < top) scroll.scrollTop += line.top - top;
      else if (line.bottom > bottom) scroll.scrollTop += line.bottom - bottom;
    }
    function nearest(window: TextWindow, from: number, step: -1 | 1) {
      const entries = step === 1 ? window.variants : [...window.variants].reverse();
      return entries.find(site => (site.variant_id - from) * step > 0 && markState(site, hidden).visible);
    }
    function edge(window: TextWindow, step: -1 | 1) {
      return (step === 1 ? window.variants.at(-1) : window.variants[0])?.variant_id;
    }
    function inEdition(id: number) {return id >= 1 && id <= current.variant_count;}
    function syncVariantNavigation() {
      for (const [step, control] of [[-1, previousVariant], [1, nextVariant]] as const) {
        const boundary = edge(page, step);
        control.disabled = stepping || exhausted.has(step) || (step === -1 && !variant) ||
          boundary === undefined || !(nearest(page, variant?.variant_id ?? 0, step) || inEdition(boundary + step));
      }
    }
    async function stepVariant(step: -1 | 1, control: HTMLButtonElement) {
      if (stepping || control.disabled) return;
      const from = variant?.variant_id ?? 0, focused = document.activeElement === control;
      const nearby = nearest(page, from, step);
      if (nearby) {
        choose(nearby); revealVariant();
        if (focused) (control.disabled ? panelTitle : control).focus({preventScroll: true});
        return;
      }
      const currentEdge = edge(page, step);
      if (currentEdge === undefined) return;
      let boundary: number = currentEdge;
      const hiddenBefore = JSON.stringify([...hidden]);
      stepping = true; syncVariantNavigation();
      try {
        while (inEdition(boundary + step)) {
          const anchor = boundary + step;
          const window = await api<TextWindow>(route() + '/text?variant_id=' + anchor);
          if (disposed || generation !== ticket || current.entity_version !== draft?.entity_version ||
              (variant?.variant_id ?? 0) !== from || JSON.stringify([...hidden]) !== hiddenBefore) return;
          const target = nearest(window, boundary, step);
          if (target) {
            jumpTo = selected = target.variant_id; readerTop = 0; sheetOpen = true;
            await draw(window);
            if (focused) (root.querySelector<HTMLElement>(`[aria-label="${control.getAttribute('aria-label')}"]:enabled`) ??
              root.querySelector<HTMLElement>('.golden-variant-panel .pane-title'))?.focus({preventScroll: true});
            return;
          }
          boundary = edge(window, step) ?? anchor;
          // A clipped window can omit its anchor. Always advance at least one site.
          if ((boundary - anchor) * step < 0) boundary = anchor;
        }
        exhausted.add(step);
      } finally {stepping = false; syncVariantNavigation();}
    }
    function updateComparison() {
      const shown = variant && preview !== null ? previewReading(page, variant, preview) : page;
      sourceRow(text, shown.text, shown.variants, variant?.variant_id ?? null, hidden, next => {
        const site = page.variants.find(v => v.variant_id === next.variant_id);
        if (site) choose(site);
      });
      readings.replaceChildren(...(variant ? readingRows(variant, current.witnesses, hidden,
        canChoose ? {reading: preview ?? variant.reading, choose: selectReading} : undefined) : []));
      syncVariantNavigation();
    }
    function selectReading(reading: number) {
      if (!variant) return;
      const top = body.scrollTop;
      if (reading !== (preview ?? variant.reading)) reasonDraft = reading === variant.reading ? variant.decision?.reason ?? '' : '';
      preview = reading === variant.reading ? null : reading;
      updateComparison(); updateDecision(variant);
      body.scrollTop = top;
      readings.querySelector<HTMLElement>(`[data-reading="${reading}"]`)?.focus({preventScroll: true});
    }
    function updateDecision(site: Variant) {
      footer.replaceChildren(); footer.hidden = !canChoose;
      if (!canChoose) return;
      const reading = preview ?? site.reading;
      const reason = input(reasonDraft);
      const record = button('Record reading', async () => {
        record.disabled = true;
        try {
          draft = await api<Preparation>(route() + '/reading', 'PUT', {
            expected_version: current.entity_version, variant_id: site.variant_id, reading, reason: reasonDraft,
          });
          await draw();
        } finally {syncRecord();}
      }, 'primary');
      const syncRecord = () => {record.disabled = reading !== 0 && (current.strategy === 'faithful' || !reasonDraft.trim());};
      if (reading !== 0 && current.strategy !== 'faithful') {
        footer.append(field('Editorial reason', reason));
        reason.addEventListener('input', () => {reasonDraft = reason.value; syncRecord();});
      }
      if (reading !== 0 && current.strategy === 'faithful') footer.append(el('p', 'muted', 'This strategy keeps the base reading.'));
      footer.append(record); syncRecord();
    }
    function update() {
      conversation?.dispose(); conversation = null;
      const currentVariant = variant;
      updateComparison();
      body.replaceChildren(); body.scrollTop = 0; footer.replaceChildren(); footer.hidden = true;
      const locus = currentVariant?.discussion.text.trim();
      panelTitle.textContent = locus || (currentVariant ? 'Insertion point' : '');
      panelTitle.hidden = !currentVariant;
      if (locus) panelTitle.lang = 'bo'; else panelTitle.removeAttribute('lang');
      tabs.hidden = !currentVariant;
      if (!currentVariant) {
        body.append(el('p', 'pane-empty', page.variants.length ? 'Select a highlighted variant.' : 'No variants on this page.'));
        return;
      }
      for (const [index, control] of controls.entries()) {
        const selected = index === Number(discussionTab);
        control.setAttribute('aria-selected', String(selected)); control.tabIndex = selected ? 0 : -1;
      }
      body.setAttribute('aria-labelledby', controls[Number(discussionTab)].id);
      if (discussionTab && current.project_id && current.discussion_edition_id) {
        conversation = discussionPane(body, host, current.project_id, current.discussion_edition_id, currentVariant.discussion);
        return;
      }
      body.append(readings);
      updateDecision(currentVariant);
    }
    update(); scroll.scrollTop = readerTop;
    if (reveal) revealVariant();
  }

  async function start() {
    if (options.preparationId) {await load(options.preparationId); return;}
    const pending = (await api<Preparation[]>(paths)).filter(item => item.state !== 'completed');
    if (disposed) return;
    const form = el('div', 'golden-form');
    root.append(form);
    if (pending.length) {
      const list = el('div', 'golden-actions');
      for (const item of pending) list.append(button('Resume ' + item.title, () => load(item.preparation_id), 'quiet'));
      form.append(list);
    }
    const title = input(options.title ?? ''), author = input(options.author ?? ''), work = input('', 'WA…');
    const strategy = select(strategies, 'exceptions');
    const mode = select([{value: 'auto', label: 'Fully automated'}, {value: 'manual', label: 'Step by step'}], 'auto');
    const base = input('');
    const fields = el('div', 'model-fields');
    fields.append(field('Title', title), field('Author', author), field('BDRC work ID', work),
      field('Editorial strategy', strategy), field('Automation', mode), field('Base witness ID', base));
    form.append(fields);
    const witnesses = sourceFields(form);
    const submit = el('div', 'golden-actions');
    submit.append(button('Prepare Golden Edition', async () => {
      const result = await api<Preparation>(paths, 'POST', {
        title: title.value, author: author.value, work_id: work.value, strategy: strategy.value,
        automatic: mode.value === 'auto' ? stages.map(([key]) => key) : [], witnesses: await witnesses(),
        base_witness_id: base.value.trim() || null,
      });
      draft = result;
      await draw();
    }, 'primary'));
    form.append(submit);
  }
  void start().catch(report);
  return () => {
    disposed = true; clearTimeout(timer); document.removeEventListener('keydown', pageKey);
    conversation?.dispose(); witnessPanel?.dispose();
  };
}

export async function showSourceEvidence(host: Host, projectId: string, editionId: string, segmentId: number, tibetan: string) {
  const modal = dialog('Golden Edition readings', true), root = el('div', 'golden-workspace');
  modal.append(root);
  const evidence = await api<Evidence | null>('/editions/' + editionId + '/segments/' + segmentId + '/source-evidence');
  if (!modal.open) return;
  if (!evidence) {root.append(el('p', 'muted', 'This passage has no Golden Edition evidence.')); return;}
  const hidden = new Set<string>();
  let active = evidence.variants[0], pane: PassageConversation | null = null;
  modal.addEventListener('close', () => pane?.dispose());
  const mode = strategies.find(item => item.value === evidence.strategy)?.label;
  const text = el('div', 'tibetan golden-text'), detail = el('aside', 'golden-variant-panel');
  const readings = el('div', 'golden-readings');
  const supportKey = el('p', 'muted', 'A dashed top edge marks support from hidden witnesses only.');
  text.lang = 'bo';
  const reader = el('div', 'golden-reader'), split = el('div', 'golden-split');
  reader.append(witnessFilter(evidence.witnesses, hidden, updateComparison), text, supportKey);
  split.append(reader, detail);
  root.append(el('p', 'muted', (mode ?? evidence.strategy) + ' · Reviewed by ' + evidence.review.actor), split);
  function updateComparison() {
    sourceRow(text, tibetan, evidence!.variants, active?.variant_id ?? null, hidden, next => {active = next; show();});
    supportKey.hidden = !text.querySelector('[data-hidden-support="true"]');
    if (active) {
      readings.replaceChildren(...readingRows(active, evidence!.witnesses, hidden));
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
    pane?.dispose(); pane = null;
    updateComparison();
    detail.replaceChildren();
    const variant = active;
    if (variant) {
      detail.append(readings);
      if (variant.decision?.reason) detail.append(el('p', '', variant.decision.reason));
      detail.append(button('Discussion', () => {
        pane?.dispose();
        const thread = el('div'); detail.replaceChildren(button('Readings', show, 'quiet'), thread);
        pane = discussionPane(thread, host, projectId, evidence!.discussion_edition_id, variant.discussion);
      }, 'quiet'));
    } else detail.append(el('p', 'muted', 'No alternative readings in this passage.'), readings);
  }
  show();
}
