import {el, field, select} from './client';
import type {ProcessingSettings} from './types';

export function processingControls(settings?: ProcessingSettings) {
  const mode = select(
    [
      {value: 'group', label: 'By translation group'},
      {value: 'whole', label: 'Whole text'}
    ],
    settings?.mode ?? 'group'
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
    set: (next: ProcessingSettings) => {
      // A form saved before translation groups recovers as one.
      mode.value = next.mode === 'whole' ? 'whole' : 'group';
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
