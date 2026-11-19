import {button, el} from './client';

export const pipelineStages = [
  ['auto_translate', 'Auto-translate'],
  ['auto_review', 'Auto-review'],
  ['auto_fix', 'Auto-fix'],
  ['final_edit', 'Final edit'],
] as const;

export type PipelineStage = typeof pipelineStages[number][0];
export type PipelineState = Record<PipelineStage, boolean>;

export function pipelineDefaults(): PipelineState {
  return {auto_translate: true, auto_review: true, auto_fix: false, final_edit: false};
}

export function pipelineSwitch(enabled: boolean) {
  const track = el('span', 'pipeline-switch');
  track.dataset.on = String(enabled);
  track.setAttribute('aria-hidden', 'true');
  return track;
}

export function pipelineControls(state: PipelineState, toggle: (stage: PipelineStage, enabled: boolean) => boolean | Promise<boolean>) {
  const section = el('section', 'pipeline-controls');
  section.setAttribute('aria-label', 'Project pipeline');
  section.append(el('h3', 'pipeline-heading', 'Project pipeline'));
  for (const [key, label] of pipelineStages) {
    const track = pipelineSwitch(state[key]);
    const row = button('', async () => {
      row.setAttribute('aria-busy', 'true');
      try {
        const enabled = await toggle(key, row.getAttribute('aria-checked') !== 'true');
        row.setAttribute('aria-checked', String(enabled));
        track.dataset.on = String(enabled);
      } finally {row.removeAttribute('aria-busy');}
    }, 'quiet pipeline-row');
    row.setAttribute('role', 'switch');
    row.setAttribute('aria-checked', String(state[key]));
    row.append(el('span', '', label), track);
    section.append(row);
  }
  return section;
}
