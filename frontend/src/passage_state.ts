/** One vocabulary for a passage's state. The editor's gutter and status line and the
 * Reader name the same four stages, and the gutter tells states apart by shape, not by
 * hue alone (spec §20.1). Status text appears only for exceptions. A translated passage is
 * Translated whether or not the AI has reviewed it: the Review tab says how often it was
 * reviewed, and only the person's Ready ends it (cohesion C4). */
export type Stage = 'untranslated' | 'draft' | 'translated' | 'ready';
export type Activity = '' | 'saving' | 'saved' | 'failed' | 'conflict' | 'incoming';
type Shape = Stage | 'alignment' | 'finding' | 'note';

// A rubric is an instruction among the recited lines (yig chung, the small letters): set apart, never read as liturgy.
export const passageStyles = [
  ['body', 'Paragraph'],
  ['rubric', 'Rubric'],
  ['h1', 'Heading 1'],
  ['h2', 'Heading 2'],
  ['h3', 'Heading 3'],
  ['h4', 'Heading 4'],
  ['h5', 'Heading 5'],
  ['citation', 'Citation'],
  ['colophon', 'Colophon']
] as const;
// Paragraph is the default style, so only other styles are tagged in the gutter.
export const styleTags: Partial<Record<string, string>> = {
  rubric: 'Rub',
  h1: 'H1',
  h2: 'H2',
  h3: 'H3',
  h4: 'H4',
  h5: 'H5',
  citation: 'Cit',
  colophon: 'Col'
};
/** Other words a style is looked for by in the command palette. */
export const styleAliases: Partial<Record<string, string[]>> = {
  rubric: ['Instruction', 'Yig chung', 'Small letters']
};
export const stageLabels: Record<Stage, string> = {
  untranslated: 'Awaiting translation',
  draft: 'Draft',
  translated: 'Translated',
  ready: 'Ready'
};
export const stageOf = (ready: boolean, draft: boolean, translated: boolean): Stage =>
  ready ? 'ready' : draft ? 'draft' : translated ? 'translated' : 'untranslated';
// The passage filter uses the same names: a stage, or a flag that cuts across stages.
export const passageFilters = [
  ['all', 'All passages'],
  ['untranslated', stageLabels.untranslated],
  ['draft', 'Drafts'],
  ['alignment', 'Alignment needs attention'],
  ['ai_findings', 'Findings'],
  ['policy_updates', 'Instructions changed'],
  ['not_ready', 'Not Ready'],
  ['ready', stageLabels.ready]
] as const;
const activities: Partial<Record<Activity, string>> = {
  saving: 'Saving…',
  failed: 'Not saved to library · draft stored in this browser',
  conflict: 'Changed elsewhere · local draft retained',
  incoming: 'Newer edit saved · local draft retained'
};

// The icon grid (navigation_icons.ts) and its stroke, kept at 1.5 px at the glyph's small size: hollow, half and
// solid circles, a check, a dotted ring, a diamond and a note.
const stroke = 'fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"';
const ring = `<circle cx="10" cy="10" r="6.5" ${stroke}/>`;
const shapes: Record<Shape, string> = {
  untranslated: ring,
  draft: ring + '<path d="M10 3.5a6.5 6.5 0 0 0 0 13Z" fill="currentColor"/>',
  translated: '<circle cx="10" cy="10" r="7.25" fill="currentColor"/>',
  ready: `<path d="M3.75 10.5l3.75 3.75 8.75-8.75" ${stroke} stroke-linecap="round" stroke-linejoin="round"/>`,
  alignment: `<circle cx="10" cy="10" r="6.5" ${stroke} stroke-linecap="round" stroke-dasharray=".1 2.2"/>`,
  finding: '<path d="M10 1.25 18.75 10 10 18.75 1.25 10Z" fill="currentColor"/>',
  note: `<path d="M3.5 3.75h13v9.25H9L3.5 17V3.75Z" ${stroke} stroke-linejoin="round"/>`
};
export function glyph(shape: Shape) {
  const node = document.createElement('span');
  node.className = 'passage-glyph';
  node.dataset.shape = shape;
  node.innerHTML = `<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">${shapes[shape]}</svg>`;
  return node;
}

/** Off while the open project's owner has switched word matching off: then no passage waits for word links. */
export const wordLinks = {required: (): boolean => true};

/** The state a row shows: a glyph in the gutter and, for exceptions only, a line of text. */
export class PassageStatus {
  activity: Activity = '';
  constructor(
    readonly glyph: HTMLElement,
    readonly line: HTMLElement,
    public stage: Stage,
    public aligned = true
  ) {
    this.render();
  }
  get shape(): Shape {
    return this.stage === 'draft' && !this.aligned && wordLinks.required() ? 'alignment' : this.stage;
  }
  get label() {
    return this.shape === 'alignment' ? 'Draft · alignment needs review' : stageLabels[this.stage];
  }
  get text() {
    return activities[this.activity] ?? (this.stage === 'draft' ? this.label : '');
  }
  set(next: {stage?: Stage; aligned?: boolean; activity?: Activity}) {
    Object.assign(this, next);
    this.render();
  }
  private render() {
    const shape = this.shape;
    if (this.glyph.dataset.shape !== shape) this.glyph.replaceChildren(...glyph(shape).childNodes);
    this.glyph.dataset.shape = shape;
    this.glyph.setAttribute('aria-label', this.label);
    this.glyph.dataset.tooltip = this.label;
    Object.assign(this.line.dataset, {
      stage: this.stage,
      activity: this.activity,
      aligned: String(this.aligned)
    });
    if (this.line.textContent !== this.text) this.line.textContent = this.text;
  }
}
