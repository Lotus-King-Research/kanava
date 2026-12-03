import {api, button, dialog, el, field, input, report, select} from './client';
import {ThreadPane} from './note_threads';
import {iconButton} from './navigation_icons';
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
interface Discussion extends SourceNoteAnchor {segment_id: number; notes?: {body: string; state: string}[]}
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
interface Host {libraryId: string; openProject: (id: string) => Promise<void>; title?: string; author?: string}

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

function sourceRow(node: HTMLElement, text: string, variants: Variant[], selected: number | null,
    hidden: ReadonlySet<string>, open: (v: Variant) => void) {
  const chars = Array.from(text), parts: Node[] = [];
  let cursor = 0;
  for (const variant of variants) {
    const start = variant.passage_start, end = variant.passage_end;
    const count = variant.readings.filter((reading, index) =>
      index !== variant.reading && visibleAttestations(reading, hidden).length > 0).length;
    const openReview = variant.needs_review ?? variant.decision === null;
    const isSelected = selected === variant.variant_id;
    const hiddenSupport = count > 0 && !visibleAttestations(variant.readings[variant.reading], hidden).length;
    if (!count && (start === end || (!openReview && !isSelected))) continue;
    parts.push(document.createTextNode(chars.slice(cursor, start).join('')));
    const mark = button(chars.slice(start, end).join(''), () => open(variant), 'golden-mark');
    mark.dataset.density = String(Math.min(3, count));
    mark.dataset.gap = String(start === end);
    mark.dataset.open = String(openReview);
    mark.dataset.hiddenSupport = String(hiddenSupport);
    mark.dataset.variant = String(variant.variant_id);
    mark.setAttribute('aria-pressed', String(isSelected));
    mark.setAttribute('aria-label', (start === end ? 'Text in another witness' : mark.textContent) +
      (count === 1 ? ', one alternative' : ', ' + count + ' alternatives') +
      (hiddenSupport ? ', chosen reading supported only by hidden witnesses' : '') +
      (openReview ? ', needs review' : ', reading reviewed'));
    parts.push(mark);
    cursor = end;
  }
  parts.push(document.createTextNode(chars.slice(cursor).join('')));
  node.replaceChildren(...parts);
}

function readingRows(variant: Variant, witnesses: Witness[], hidden: ReadonlySet<string>) {
  const rows: HTMLElement[] = [];
  for (const [index, reading] of variant.readings.entries()) {
    const attestations = visibleAttestations(reading, hidden);
    const inEdition = variant.reading === index;
    if (!inEdition && !attestations.length) continue;
    const text = inEdition ? reading.text : attestations[0].text;
    const card = el('div', 'golden-reading');
    card.append(el('div', text ? 'tibetan' : 'muted', text || 'Text absent at this position'));
    if (inEdition) card.append(el('span', 'muted',
      attestations.length ? 'In edition' : 'In edition · Supported only by hidden witnesses'));
    for (const attestation of attestations) {
      const witness = witnesses.find(w => w.witness_id === attestation.witness_id);
      const row = el('p', 'muted', (witness?.name ?? attestation.witness_id) +
        (attestation.locators.length ? ' · ' + attestation.locators.join(', ') : ' · scalars ' + attestation.start + '–' + attestation.end));
      if (witness?.source_url) row.append(' ', labelledLink('Text', witness.source_url));
      if (witness?.facsimile_url) row.append(' ', labelledLink('Facsimile', witness.facsimile_url));
      if (attestation.text !== text) row.append(el('span', 'tibetan golden-attestation', attestation.text));
      card.append(row);
    }
    rows.push(card);
  }
  return rows;
}

function discussionPane(root: HTMLElement, host: Host, projectId: string, editionId: string, target: Discussion) {
  const pane = new ThreadPane(root, {
    projectId, editionId, libraryId: host.libraryId, segmentId: target.segment_id,
    sourceAnchor: {start: target.start, end: target.end, text: target.text},
    allNotes: async () => {}, navigate: async () => {}, advanced: async () => {},
  });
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

export function prepareGoldenEdition(host: Host, preparationId?: string) {
  const modal = dialog('Prepare source', true), root = el('div', 'golden-workspace');
  modal.append(root);
  const hidden = new Set<string>();
  let draft: Preparation | null = null, timer = 0, notes: ThreadPane | null = null;
  let tab = 'Workflow', selected: number | null = null, offset = 0, noteTab = false;
  let generation = 0;
  modal.addEventListener('close', () => {clearTimeout(timer); notes?.dispose(); generation++;});
  const route = () => paths + '/' + draft!.preparation_id;

  async function load(id: string) {
    const result = await api<Preparation>(paths + '/' + id);
    if (!modal.open) return;
    draft = result;
    if (result.collation_ref) tab = 'Text';
    await draw();
  }

  function poll() {
    clearTimeout(timer);
    if (!modal.open || !draft || !['queued', 'running'].includes(draft.state)) return;
    timer = window.setTimeout(async () => {
      try {
        const current = await api<Preparation>(route());
        if (!modal.open) return;
        if (current.entity_version !== draft?.entity_version) {
          const firstText = !draft?.collation_ref && !!current.collation_ref;
          draft = current;
          if (firstText) tab = 'Text';
          if (noteTab && tab === 'Text') poll(); else await draw();
        } else poll();
      } catch (error) {report(error); poll();}
    }, 1400);
  }

  async function control(action: string, automatic?: Stage[]) {
    draft = await api<Preparation>(route() + '/control', 'POST', {expected_version: draft!.entity_version,
      action, ...(automatic ? {automatic} : {})});
    await draw();
  }

  async function draw() {
    if (!draft || !modal.open) return;
    const ticket = ++generation, current = draft;
    notes?.dispose(); notes = null;
    const header = el('header', 'golden-header');
    const strategy = strategies.find(item => item.value === current.strategy)?.label ?? '';
    header.append(el('h3', '', current.title), el('p', 'muted', strategy));
    const nav = el('nav', 'golden-actions'); nav.setAttribute('aria-label', 'Source preparation views');
    for (const name of current.collation_ref ? ['Text', 'Sources', 'Workflow'] : ['Sources', 'Workflow']) {
      const view = button(name, async () => {tab = name; await draw();}, 'quiet');
      view.setAttribute('aria-pressed', String(tab === name)); nav.append(view);
    }
    const activity = el('div', 'golden-actions'); activity.setAttribute('role', 'status');
    const stage = stages.find(([key]) => key === current.stage)?.[1];
    const active = ['queued', 'running'].includes(current.state);
    activity.append(el('span', 'muted', current.result ? 'Golden Edition frozen' : stage + ' · ' + current.state));
    if (current.result) activity.append(button('Open translation project', async () => {
      modal.close(); await host.openProject(current.result!.project_id);
    }, 'primary'));
    else activity.append(button(active ? 'Pause' : current.stage === 'handoff' ? 'Start translation project' : 'Run this step',
      () => control(active ? 'pause' : 'run'), active ? 'quiet' : 'primary'));
    if (!active && !current.result && ['extract', 'choose', 'review'].includes(current.stage)) {
      const accept = current.stage === 'choose' ? 'Keep base at remaining sites' :
        current.stage === 'review' ? 'Confirm as editor' : 'Confirm checked witnesses';
      activity.append(button(accept, () => control('accept'), 'quiet'));
    }
    root.replaceChildren(header, nav, activity);
    if (current.error) root.append(el('p', 'golden-error', current.error.message));
    for (const issue of current.review_issues) root.append(button(issue.reason, async () => {
      tab = 'Text'; selected = issue.variant_id || null; noteTab = false; await draw();
    }, 'quiet'));
    if (tab === 'Sources') drawSources(current, active);
    else if (tab === 'Workflow') drawWorkflow(current, active);
    else await drawText(current, active, ticket);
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

  function drawWorkflow(current: Preparation, active: boolean) {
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
    workflow.append(el('p', 'muted', 'The independent reviewer checks the chosen readings and coverage. Translation uses the frozen source and the selected glossary and guidelines.'));
    root.append(workflow);
  }

  async function drawText(current: Preparation, active: boolean, ticket: number) {
    const params = selected === null ? 'offset=' + offset : 'variant_id=' + selected;
    const page = await api<TextWindow>(route() + '/text?' + params);
    if (ticket !== generation || !modal.open) return;
    offset = page.start;
    const split = el('div', 'golden-split'), reader = el('article', 'golden-reader');
    const title = el('div', 'golden-actions');
    title.append(button('Previous passage', async () => {selected = null; offset = Math.max(0, page.start - 1200); await draw();}, 'quiet'),
      button('Next passage', async () => {if (page.next_offset !== null) {selected = null; offset = page.next_offset; await draw();}}, 'quiet'));
    (title.firstElementChild as HTMLButtonElement).disabled = page.start === 0;
    (title.lastElementChild as HTMLButtonElement).disabled = page.next_offset === null;
    const text = el('div', 'tibetan golden-text'); text.lang = 'bo';
    const panel = el('aside', 'golden-variant-panel'), readings = el('div', 'golden-readings');
    const legend = el('p', 'muted', 'Deeper tint shows more alternatives. Dotted underline marks an open decision. A corner marks additional text.');
    const supportKey = el('span', '', ' A dashed top edge marks support from hidden witnesses only.');
    legend.append(supportKey);
    let variant = page.variants.find(v => v.variant_id === selected) ?? page.variants[0];
    reader.append(title, witnessFilter(current.witnesses, hidden, updateComparison), text, legend);
    split.append(reader, panel); root.append(split);
    const choose = (next: Variant) => {variant = next; selected = next.variant_id; noteTab = false; update();};
    const discussed = page.variants.find(v => v.discussion.notes?.some(note => note.state === 'open'));
    if (discussed) title.append(iconButton('notes', 'Open source Notes', () => {
      variant = discussed; selected = discussed.variant_id; noteTab = true; update();
    }));
    function updateComparison() {
      sourceRow(text, page.text, page.variants, variant?.variant_id ?? null, hidden, choose);
      supportKey.hidden = !text.querySelector('[data-hidden-support="true"]');
      readings.replaceChildren(...(variant ? readingRows(variant, current.witnesses, hidden) : []));
    }
    function update() {
      notes?.dispose(); notes = null;
      const currentVariant = variant;
      updateComparison();
      panel.replaceChildren();
      if (!currentVariant) {panel.append(el('p', 'muted', 'No variants in this passage.')); return;}
      const status = currentVariant.needs_review ? 'Needs review' : currentVariant.decision ? 'Reviewed reading · ' + currentVariant.decision.actor : 'Needs review';
      const nav = el('div', 'golden-actions');
      nav.append(button('Readings', () => {noteTab = false; update();}, 'quiet'),
        button('Notes', () => {noteTab = true; update();}, 'quiet'));
      panel.append(el('h3', '', status), nav);
      if (noteTab && current.project_id && current.discussion_edition_id) {
        const thread = el('div');
        panel.append(thread);
        notes = discussionPane(thread, host, current.project_id, current.discussion_edition_id, currentVariant.discussion);
        return;
      }
      panel.append(readings);
      const canChoose = !active && !current.result && ['choose', 'review', 'handoff'].includes(current.stage);
      if (canChoose) {
        const reading = select(currentVariant.readings.map((item, index) => ({value: String(index),
          label: item.text.trim() || 'Text absent'})), String(currentVariant.reading));
        const reason = input(currentVariant.decision?.reason ?? '');
        panel.append(field('Chosen reading', reading), field('Editorial reason', reason),
          button('Record reading', async () => {
            draft = await api<Preparation>(route() + '/reading', 'PUT', {
              expected_version: current.entity_version, variant_id: currentVariant.variant_id, reading: Number(reading.value), reason: reason.value,
            });
            selected = currentVariant.variant_id; await draw();
          }, 'primary'));
      }
    }
    update();
  }

  async function start() {
    if (preparationId) {await load(preparationId); return;}
    const pending = (await api<Preparation[]>(paths)).filter(item => item.state !== 'completed');
    if (!modal.open) return;
    if (pending.length) {
      const list = el('div', 'golden-actions');
      for (const item of pending) list.append(button('Resume ' + item.title, () => load(item.preparation_id), 'quiet'));
      root.append(list);
    }
    const title = input(host.title ?? ''), author = input(host.author ?? ''), work = input('', 'WA…');
    const strategy = select(strategies, 'exceptions');
    const mode = select([{value: 'auto', label: 'Fully automated'}, {value: 'manual', label: 'Step by step'}], 'auto');
    const base = input('');
    root.append(field('Title', title), field('Author', author), field('BDRC work ID', work),
      field('Editorial strategy', strategy), field('Automation', mode), field('Base witness ID', base));
    const witnesses = sourceFields(root);
    root.append(button('Prepare Golden Edition', async () => {
      const result = await api<Preparation>(paths, 'POST', {
        title: title.value, author: author.value, work_id: work.value, strategy: strategy.value,
        automatic: mode.value === 'auto' ? stages.map(([key]) => key) : [], witnesses: await witnesses(),
        base_witness_id: base.value.trim() || null,
      });
      draft = result;
      await draw();
    }, 'primary'));
  }
  void start().catch(report);
}

export async function showSourceEvidence(host: Host, projectId: string, editionId: string, segmentId: number, tibetan: string) {
  const modal = dialog('Golden Edition readings', true), root = el('div', 'golden-workspace');
  modal.append(root);
  const evidence = await api<Evidence | null>('/editions/' + editionId + '/segments/' + segmentId + '/source-evidence');
  if (!modal.open) return;
  if (!evidence) {root.append(el('p', 'muted', 'This passage has no Golden Edition evidence.')); return;}
  const hidden = new Set<string>();
  let active = evidence.variants[0], pane: ThreadPane | null = null;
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
      detail.append(button('Source Notes', () => {
        pane?.dispose();
        const thread = el('div'); detail.replaceChildren(button('Readings', show, 'quiet'), thread);
        pane = discussionPane(thread, host, projectId, evidence!.discussion_edition_id, variant.discussion);
      }, 'quiet'));
    } else detail.append(el('p', 'muted', 'No alternative readings in this passage.'), readings);
  }
  show();
}
