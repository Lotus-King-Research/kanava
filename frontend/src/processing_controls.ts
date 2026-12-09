import {el, field, select} from './client';
import type {ProcessingSettings} from './types';

export function processingControls(settings?: ProcessingSettings) {
  const mode = select(
    [
      {value: 'segment', label: 'Passage by passage'},
      {value: 'batch', label: 'Batch'},
      {value: 'whole', label: 'Whole text'}
    ],
    settings?.mode ?? 'segment'
  );
  const size = el('input');
  size.type = 'range';
  size.min = '1';
  size.max = '100';
  size.step = '1';
  size.value = String(settings?.batch_size ?? 30);
  const value = el('output');
  const sizeField = field('Batch size', size);
  sizeField.append(value);
  const sync = () => {
    sizeField.hidden = mode.value !== 'batch';
    value.textContent = size.value + (size.value === '1' ? ' passage' : ' passages');
  };
  mode.addEventListener('change', sync);
  size.addEventListener('input', sync);
  sync();
  const container = el('div', 'form-columns');
  container.append(
    field('Processing mode', mode, 'Shared by Auto-translate, Auto-review and Auto-fix.'),
    sizeField
  );
  return {
    container,
    fields: [mode, size],
    value: (): ProcessingSettings => ({
      mode: mode.value as ProcessingSettings['mode'],
      batch_size: size.valueAsNumber
    }),
    set: (next: ProcessingSettings) => {
      mode.value = next.mode;
      size.value = String(next.batch_size);
      sync();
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
