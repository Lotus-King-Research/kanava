import {el, field, select} from './client';
import type {ProcessingSettings, RetainedProcessing} from './types';

/** A setting saved before translation groups opens as the mode it now works as. */
const currentProcessingMode = (
  settings?: ProcessingSettings | RetainedProcessing
): ProcessingSettings['mode'] => (settings?.mode === 'whole' ? 'whole' : 'group');

export function processingControls(settings?: ProcessingSettings | RetainedProcessing) {
  const mode = select(
    [
      {value: 'group', label: 'By translation group'},
      {value: 'whole', label: 'Whole text'}
    ],
    currentProcessingMode(settings)
  );
  const container = el('div', 'form-columns');
  container.append(
    field(
      'Processing mode',
      mode,
      'Shared by Auto-translate, Auto-review and Auto-fix. A translation group is the passages that belong together, marked when the text is divided into passages.'
    )
  );
  return {
    container,
    fields: [mode],
    value: (): ProcessingSettings => ({mode: mode.value as ProcessingSettings['mode']}),
    set: (next: ProcessingSettings | RetainedProcessing) => {
      mode.value = currentProcessingMode(next);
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
