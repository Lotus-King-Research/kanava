import {el, field, select} from './client';
import type {ProcessingSettings, RetainedProcessing, TranslationApproach} from './types';

export const approachLabels: Record<TranslationApproach, string> = {
  word: 'Word',
  balanced: 'Balanced',
  expressive: 'Expressive'
};

/** A setting saved before translation groups opens as the mode it now works as. */
const currentProcessingMode = (
  settings?: ProcessingSettings | RetainedProcessing
): ProcessingSettings['mode'] => (settings?.mode === 'whole' ? 'whole' : 'group');

/** How agent work reaches the model, and how closely it keeps the English to the Tibetan's words. */
export function processingControls(
  settings?: ProcessingSettings | RetainedProcessing,
  approach: TranslationApproach = 'balanced'
) {
  const mode = select(
    [
      {value: 'group', label: 'By translation group'},
      {value: 'whole', label: 'Whole text'}
    ],
    currentProcessingMode(settings)
  );
  const chosen = select(
    (['word', 'balanced', 'expressive'] as const).map(value => ({value, label: approachLabels[value]})),
    approach
  );
  const container = el('div', 'form-columns');
  container.append(
    field(
      'Processing mode',
      mode,
      'Shared by Auto-translate, Auto-review and Auto-fix. A translation group is the passages that belong together, marked when the text is divided into passages.'
    ),
    field(
      'Translation approach',
      chosen,
      'How closely Auto-translate, Auto-review, Auto-fix and Final edit keep the English to the Tibetan’s words: Word stays close to them, Expressive writes natural English, Balanced is between. The glossary applies in all three.'
    )
  );
  return {
    container,
    fields: [mode, chosen],
    value: (): ProcessingSettings => ({mode: mode.value as ProcessingSettings['mode']}),
    approach: () => chosen.value as TranslationApproach,
    set: (next: ProcessingSettings | RetainedProcessing, nextApproach?: TranslationApproach) => {
      mode.value = currentProcessingMode(next);
      if (nextApproach) chosen.value = nextApproach;
    }
  };
}

/** How many times Auto-fix may repeat a correction for one passage and edition. */
export function autoFixRounds(initial = 3) {
  return select(
    [1, 2, 3, 4, 5].map(n => ({value: String(n), label: String(n)})),
    String(initial)
  );
}
