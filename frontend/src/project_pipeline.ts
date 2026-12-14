import {button, el, field} from './client';
import {autoFixRounds} from './processing_controls';

export const pipelineStages = [
  ['auto_translate', 'Auto-translate'],
  ['auto_review', 'Auto-review'],
  ['auto_fix', 'Auto-fix'],
  ['final_edit', 'Final edit'],
  ['prepare_signoff', 'Prepare for sign-off']
] as const;

export type PipelineStage = (typeof pipelineStages)[number][0];
/** Word matching is the project's own setting, not an automation stage: Fully automatic leaves it alone. */
export type PipelineSetting = PipelineStage | 'word_matching';
export type PipelineState = Record<PipelineStage, boolean> & {word_matching?: boolean};

export const wordMatchingHint =
  'Links each English word to its Tibetan words. When off, passages are accepted, marked Ready and published without word links, and no AI time goes into making them.';

export function pipelineDefaults(): PipelineState {
  return {
    auto_translate: true,
    auto_review: true,
    auto_fix: false,
    final_edit: false,
    prepare_signoff: false
  };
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

/** Pipeline settings save each switch through `toggle`. A new project edits the switches together in the form. */
export function pipelineControls(
  state: PipelineState,
  toggle?: (stage: PipelineStage, enabled: boolean) => boolean | Promise<boolean>,
  options: {rounds?: number; disabled?: boolean} = {}
) {
  const section = el('section', 'pipeline-controls');
  section.setAttribute('aria-label', 'Pipeline');
  section.append(el('h4', 'pipeline-heading', 'Pipeline'));
  const allEnabled = () => pipelineStages.every(([key]) => state[key]);
  const automatic = toggle ? null : el('input');
  if (automatic) {
    automatic.type = 'checkbox';
    automatic.disabled = !!options.disabled;
    automatic.onchange = () => {
      for (const [key] of pipelineStages) state[key] = automatic.checked;
      sync();
    };
    const preset = field('Fully automatic', automatic, 'Turn all pipeline stages on or off together.');
    preset.classList.add('pipeline-preset');
    section.append(preset);
  }
  const rounds = autoFixRounds(options.rounds);
  const limit = field(
    'Auto-fix rounds',
    rounds,
    'Correction repeats per passage and edition, uncertain reviews included. At the limit, remaining findings stay and final editing goes ahead.'
  );
  limit.classList.add('pipeline-rounds');
  const rows = pipelineStages.map(([key, label]) => {
    const track = pipelineSwitch(state[key]);
    const row = button(
      '',
      async () => {
        row.setAttribute('aria-busy', 'true');
        try {
          const enabled = !state[key];
          state[key] = toggle ? await toggle(key, enabled) : enabled;
          sync();
        } finally {
          row.removeAttribute('aria-busy');
        }
      },
      'quiet pipeline-row'
    );
    row.setAttribute('role', 'switch');
    row.disabled = !!options.disabled;
    row.append(el('span', '', label), track);
    section.append(row);
    if (key === 'auto_fix') section.append(limit);
    return {key, row, track};
  });
  function sync() {
    for (const {key, row, track} of rows) {
      row.setAttribute('aria-checked', String(state[key]));
      track.dataset.on = String(state[key]);
    }
    if (automatic) automatic.checked = allEnabled();
    limit.hidden = !state.auto_fix;
  }
  rounds.disabled = !!options.disabled;
  sync();
  return {
    section,
    rounds,
    get fullyAutomatic() {
      return allEnabled();
    }
  };
}

/** The project's Word matching switch, saved through `toggle` like a pipeline switch; New project keeps it in the form. */
export function wordMatchingControl(
  enabled: boolean,
  toggle: (enabled: boolean) => boolean | Promise<boolean>,
  disabled = false,
  hint = wordMatchingHint
) {
  const section = el('section', 'pipeline-controls word-matching');
  section.setAttribute('aria-label', 'Word matching');
  let on = enabled;
  const track = pipelineSwitch(on);
  const row = button(
    '',
    async () => {
      row.setAttribute('aria-busy', 'true');
      try {
        on = await toggle(!on);
        sync();
      } finally {
        row.removeAttribute('aria-busy');
      }
    },
    'quiet pipeline-row'
  );
  row.setAttribute('role', 'switch');
  row.disabled = disabled;
  row.append(el('span', '', 'Word matching'), track);
  section.append(row, el('p', 'muted pipeline-hint', hint));
  function sync() {
    row.setAttribute('aria-checked', String(on));
    track.dataset.on = String(on);
  }
  sync();
  return {
    section,
    setDefault(value: boolean) {
      on = value;
      sync();
    },
    get enabled() {
      return on;
    }
  };
}
