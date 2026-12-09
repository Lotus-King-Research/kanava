import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {
  PassageStatus,
  passageFilters,
  passageStyles,
  stageLabels,
  stageOf,
  styleTags,
  type Stage,
  wordLinks
} from '../../frontend/src/passage_state';

/** As much of an element as a passage status writes: its data, attributes, children and text. */
class PlainElement {
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  childNodes: unknown[] = [];
  className = '';
  innerHTML = '';
  textContent = '';
  redrawn = 0;
  replaceChildren(...nodes: unknown[]) {
    this.childNodes = nodes;
    this.redrawn++;
  }
  setAttribute(name: string, value: string) {
    this.attributes.set(name, value);
  }
}
const status = (stage: Stage, aligned = true) => {
  const glyph = new PlainElement(),
    line = new PlainElement();
  return {glyph, line, status: new PassageStatus(glyph as never, line as never, stage, aligned)};
};

describe('stages', () => {
  it('takes Ready over a draft, and a draft over a translation', () => {
    expect(stageOf(true, true, true)).toBe('ready');
    expect(stageOf(false, true, true)).toBe('draft');
    expect(stageOf(false, false, true)).toBe('translated');
    expect(stageOf(false, false, false)).toBe('untranslated');
  });
  it('tags every passage style but Paragraph in the gutter', () => {
    for (const [style] of passageStyles) expect(Boolean(styleTags[style])).toBe(style !== 'body');
  });
  it('filters by the stages’ own names', () => {
    const names = new Map<string, string>(passageFilters);
    expect(names.get('untranslated')).toBe(stageLabels.untranslated);
    expect(names.get('ready')).toBe(stageLabels.ready);
  });
});

describe('PassageStatus', () => {
  beforeEach(() => {
    vi.stubGlobal('document', {createElement: () => new PlainElement()});
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    wordLinks.required = () => true;
  });

  it('shows a translated passage by its glyph alone', () => {
    const {glyph, line} = status('translated');
    expect(glyph.dataset.shape).toBe('translated');
    expect(glyph.attributes.get('aria-label')).toBe('Translated');
    expect(glyph.dataset.tooltip).toBe('Translated');
    expect(line.dataset).toEqual({stage: 'translated', activity: '', aligned: 'true'});
    expect(line.textContent).toBe('');
  });
  it('says Draft on a draft’s line', () => {
    const {glyph, line} = status('draft');
    expect(glyph.dataset.shape).toBe('draft');
    expect(line.textContent).toBe('Draft');
  });
  it('marks a draft whose words are not linked, unless word matching is off', () => {
    const {glyph, line} = status('draft', false);
    expect(glyph.dataset.shape).toBe('alignment');
    expect(glyph.attributes.get('aria-label')).toBe('Draft · alignment needs review');
    expect(line.textContent).toBe('Draft · alignment needs review');
    wordLinks.required = () => false;
    expect(status('draft', false).glyph.dataset.shape).toBe('draft');
  });
  it('says what is happening to the passage while it lasts', () => {
    const {status: passage, line} = status('translated');
    passage.set({activity: 'saving'});
    expect(line.textContent).toBe('Saving…');
    expect(line.dataset.activity).toBe('saving');
    passage.set({activity: 'failed'});
    expect(line.textContent).toBe('Not saved to library · draft stored in this browser');
    passage.set({activity: 'saved'});
    expect(line.textContent).toBe('');
  });
  it('redraws the glyph only when its shape changes', () => {
    const {status: passage, glyph} = status('draft');
    expect(glyph.redrawn).toBe(1);
    passage.set({activity: 'saving'});
    expect(glyph.redrawn).toBe(1);
    passage.set({stage: 'ready', activity: ''});
    expect(glyph.redrawn).toBe(2);
    expect(glyph.dataset.shape).toBe('ready');
  });
});
