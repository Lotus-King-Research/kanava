import {button, el, field} from './client';
import {autoFixRounds} from './processing_controls';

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

/** The stages that are on, in the translator's words, for places that show the pipeline without changing it. */
export function pipelineSummary(state: PipelineState) {
  const on = pipelineStages.filter(([key]) => state[key]).map(([, label]) => label);
  return on.length ? on.join(' · ') : 'Every stage is off';
}

/** The one set of pipeline controls (New translation and Project settings): a switch per stage, and Auto-fix's
 * rounds beside it while Auto-fix is on. `rounds` is the select's starting value; read it from `.rounds`. */
export function pipelineControls(state: PipelineState, toggle: (stage: PipelineStage, enabled: boolean) => boolean | Promise<boolean>, options: {rounds?: number; disabled?: boolean} = {}) {
  const section = el('section', 'pipeline-controls');
  section.setAttribute('aria-label', 'Pipeline');
  section.append(el('h4', 'pipeline-heading', 'Pipeline'));
  const rounds = autoFixRounds(options.rounds);
  const limit = field('Auto-fix rounds', rounds, 'Correction repeats per passage and edition, uncertain reviews included. At the limit, remaining findings stay and final editing goes ahead.');
  limit.classList.add('pipeline-rounds');
  const sync = () => {limit.hidden = !state.auto_fix;};
  for (const [key, label] of pipelineStages) {
    const track = pipelineSwitch(state[key]);
    const row = button('', async () => {
      row.setAttribute('aria-busy', 'true');
      try {
        const enabled = await toggle(key, row.getAttribute('aria-checked') !== 'true');
        state[key] = enabled;
        row.setAttribute('aria-checked', String(enabled));
        track.dataset.on = String(enabled);
        sync();
      } finally {row.removeAttribute('aria-busy');}
    }, 'quiet pipeline-row');
    row.setAttribute('role', 'switch');
    row.setAttribute('aria-checked', String(state[key]));
    row.disabled = !!options.disabled;
    row.append(el('span', '', label), track);
    section.append(row);
    if (key === 'auto_fix') section.append(limit);
  }
  rounds.disabled = !!options.disabled;
  sync();
  return {section, rounds};
}
