/** One vocabulary for a passage's state. The editor's gutter and status line and the
 * Reader name the same four stages, and the gutter tells states apart by shape, not by
 * hue alone (spec §20.1). Status text appears only for exceptions. */
export type Stage = 'untranslated' | 'draft' | 'translated' | 'ready';
export type Activity = '' | 'saving' | 'saved' | 'failed' | 'conflict' | 'incoming';
type Shape = Stage | 'alignment' | 'finding' | 'note';

export const passageStyles = [['body', 'Paragraph'], ['h1', 'Heading 1'], ['h2', 'Heading 2'], ['h3', 'Heading 3'], ['h4', 'Heading 4'], ['h5', 'Heading 5'], ['citation', 'Citation'], ['colophon', 'Colophon']] as const;
// Paragraph is the default style, so only other styles are tagged in the gutter.
export const styleTags: Partial<Record<string, string>> = {h1: 'H1', h2: 'H2', h3: 'H3', h4: 'H4', h5: 'H5', citation: 'Cit', colophon: 'Col'};
export const stageLabels: Record<Stage, string> = {untranslated: 'Awaiting translation', draft: 'Draft', translated: 'Translated · awaiting review', ready: 'Ready'};
export const stageOf = (ready: boolean, draft: boolean, translated: boolean): Stage => ready ? 'ready' : draft ? 'draft' : translated ? 'translated' : 'untranslated';
// The passage filter uses the same names: a stage, or a flag that cuts across stages.
export const passageFilters = [['all', 'All passages'], ['untranslated', stageLabels.untranslated], ['draft', 'Drafts'], ['alignment', 'Alignment needs attention'], ['ai_findings', 'AI findings'], ['policy_updates', 'Glossary / guideline updates'], ['not_ready', 'Not Ready'], ['ready', stageLabels.ready]] as const;
const activities: Partial<Record<Activity, string>> = {saving: 'Saving…', failed: 'Not saved · kept in this browser', conflict: 'Changed elsewhere · your text is kept here', incoming: 'A newer edit arrived · your text is kept here'};

// 12 × 12 shapes: hollow, half and solid circles, a check, a dotted ring, a diamond and a note.
const ring = '<circle cx="6" cy="6" r="4.25" fill="none" stroke="currentColor" stroke-width="1.5"/>';
const shapes: Record<Shape, string> = {
  untranslated: ring,
  draft: ring + '<path d="M6 1.75a4.25 4.25 0 0 0 0 8.5Z" fill="currentColor"/>',
  translated: '<circle cx="6" cy="6" r="4.5" fill="currentColor"/>',
  ready: '<path d="m2.25 6.25 2.5 2.5 5-5.5" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>',
  alignment: '<circle cx="6" cy="6" r="4.25" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-dasharray=".1 2.6"/>',
  finding: '<path d="M6 .75 11.25 6 6 11.25.75 6Z" fill="currentColor"/>',
  note: '<path d="M2 2.25h8v5.5H5.25L2 10.25Z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>',
};
export function glyph(shape: Shape) {
  const node = document.createElement('span'); node.className = 'passage-glyph'; node.dataset.shape = shape;
  node.innerHTML = `<svg viewBox="0 0 12 12" aria-hidden="true" focusable="false">${shapes[shape]}</svg>`; return node;
}

/** The state a row shows: a glyph in the gutter and, for exceptions only, a line of text. */
export class PassageStatus {
  activity: Activity = '';
  constructor(readonly glyph: HTMLElement, readonly line: HTMLElement, public stage: Stage, public aligned = true) { this.render(); }
  get shape(): Shape { return this.stage === 'draft' && !this.aligned ? 'alignment' : this.stage; }
  get label() { return this.shape === 'alignment' ? 'Draft · alignment needs review' : stageLabels[this.stage]; }
  get text() { return activities[this.activity] ?? (this.stage === 'draft' ? this.label : ''); }
  set(next: {stage?: Stage; aligned?: boolean; activity?: Activity}) { Object.assign(this, next); this.render(); }
  private render() {
    const shape = this.shape;
    if (this.glyph.dataset.shape !== shape) this.glyph.replaceChildren(...glyph(shape).childNodes);
    this.glyph.dataset.shape = shape; this.glyph.setAttribute('aria-label', this.label); this.glyph.dataset.tooltip = this.label;
    Object.assign(this.line.dataset, {stage: this.stage, activity: this.activity, aligned: String(this.aligned)});
    if (this.line.textContent !== this.text) this.line.textContent = this.text;
  }
}
