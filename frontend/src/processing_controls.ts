import {el, field, select} from './client';
import type {AutoFixSettings, ProcessingSettings} from './types';

export function processingControls(settings?: ProcessingSettings, hint?: string) {
  const mode = select([
    {value: 'segment', label: 'Segment by segment'},
    {value: 'batch', label: 'Batch'},
    {value: 'whole', label: 'Whole text'},
  ], settings?.mode ?? 'segment');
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
    value.textContent = size.value + ' segments';
  };
  mode.addEventListener('change', sync);
  size.addEventListener('input', sync);
  sync();
  const container = el('div', 'form-columns');
  container.append(field('Processing mode', mode, hint), sizeField);
  return {
    container,
    fields: [mode, size],
    value: (): ProcessingSettings => ({mode: mode.value as ProcessingSettings['mode'], batch_size: size.valueAsNumber}),
  };
}


export function autoFixRounds(initial = 3) {
  return select([1, 2, 3, 4, 5].map(n => ({value: String(n), label: String(n)})), String(initial));
}

export function autoFixControls(settings?: AutoFixSettings) {
  const enabled = el('input'); enabled.type = 'checkbox'; enabled.checked = settings?.enabled ?? false;
  const rounds = autoFixRounds(settings?.rounds);
  const limit = field('Maximum correction repeats per passage and edition', rounds);
  const sync = () => {limit.hidden = !enabled.checked;};
  enabled.addEventListener('change', sync); sync();
  const container = el('div', 'form-columns');
  container.append(field('Auto-fix AI review findings', enabled,
    'Includes uncertain reviews. At the limit, keep remaining findings and continue to final editing.'), limit);
  return {container, fields: [enabled, rounds],
    value: (): AutoFixSettings => ({enabled: enabled.checked, rounds: Number(rounds.value)})};
}
