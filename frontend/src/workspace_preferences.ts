import {recoveryStorage} from './account';
import type {Appearance} from './appearance';
import {api, ApiError, button, dialog, el, field, input, notify, retryRead} from './client';

export interface WorkspacePreferences {
  view: 'editor' | 'reader';
  editionId: string | null;
  projectSourceId: string | null;
  projectSourceVersion: string | null;
  sourceDraftId: string | null;
  searchQuery: string;
  searchScope: string;
  passageFilter: string;
  sidebar_width: number | null;
  inspector_width: number | null;
  sidebar_collapsed: boolean;
}
interface Saved {
  preferences: WorkspacePreferences;
  version: number;
}
interface State extends Saved {
  base: WorkspacePreferences;
  dirty: boolean;
  key: string;
  timer?: ReturnType<typeof setTimeout>;
  flight?: Promise<void>;
}
const states = new Map<string, State>();
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const keys = (value: WorkspacePreferences) => Object.keys(value) as (keyof WorkspacePreferences)[];
export const workspacePending = () => [...states.values()].some(s => s.dirty || s.flight);
function retain(state: State) {
  try {
    recoveryStorage.setItem(
      state.key,
      JSON.stringify({base: state.base, preferences: state.preferences, version: state.version})
    );
  } catch {
    notify('Workspace settings could not be saved in this browser.', true);
  }
}
async function mergeChoices(
  base: WorkspacePreferences,
  local: WorkspacePreferences,
  remote: WorkspacePreferences
) {
  const merged = {...remote},
    conflicts: (keyof WorkspacePreferences)[] = [];
  for (const key of keys(local)) {
    if (equal(local[key], base[key])) continue;
    if (!equal(remote[key], base[key]) && !equal(remote[key], local[key])) conflicts.push(key);
    else Object.assign(merged, {[key]: local[key]});
  }
  if (!conflicts.length) return merged;
  return new Promise<WorkspacePreferences>((resolve, reject) => {
    const modal = dialog('Workspace choices differ', true);
    let committed = false;
    modal.append(
      el(
        'p',
        'muted',
        'Changes from both windows are combined. Choose a value for each setting changed in both.'
      )
    );
    for (const key of conflicts) {
      const choices = document.createElement('select');
      for (const [value, label] of [
        ['saved', 'Saved: ' + String(remote[key])],
        ['local', 'This window: ' + String(local[key])]
      ]) {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = label;
        choices.append(option);
      }
      choices.onchange = () =>
        Object.assign(merged, {[key]: choices.value === 'local' ? local[key] : remote[key]});
      modal.append(field(key.replaceAll('_', ' '), choices));
    }
    modal.append(
      button(
        'Use these choices',
        () => {
          committed = true;
          modal.close();
          resolve(merged);
        },
        'primary'
      )
    );
    modal.addEventListener('close', () => {
      if (!committed)
        reject(
          new Error('Workspace settings conflict between windows. Settings in this window remain active.')
        );
    });
  });
}
export function readWorkspace(projectId: string) {
  return retryRead<Saved>(`/projects/${projectId}/workspace`);
}
export async function loadWorkspace(projectId: string, libraryId: string, remote: Saved): Promise<Saved> {
  const key = `kanava-workspace-journal:${libraryId}:${projectId}`;
  let preferences = remote.preferences,
    dirty = false;
  const old = states.get(projectId);
  if (old?.dirty) {
    preferences = await mergeChoices(old.base, old.preferences, remote.preferences);
    dirty = !equal(preferences, remote.preferences);
  } else {
    let journal: {base: WorkspacePreferences; preferences: WorkspacePreferences} | null = null;
    try {
      journal = JSON.parse(recoveryStorage.getItem(key) ?? 'null');
    } catch {
      throw new Error('Local workspace settings could not be read.');
    }
    if (journal && !equal(journal.preferences, remote.preferences)) {
      if (!journal.base || !journal.preferences)
        throw new Error('Local workspace settings use an older format.');
      const useLocal = await new Promise<boolean>((resolve, reject) => {
        const modal = dialog('Recover workspace choices');
        let decided = false;
        modal.append(
          el('p', '', 'Unsaved workspace settings found in this browser.'),
          button(
            'Review recovered choices',
            () => {
              decided = true;
              modal.close();
              resolve(true);
            },
            'primary'
          ),
          button(
            'Use library choices',
            () => {
              decided = true;
              modal.close();
              resolve(false);
            },
            'quiet'
          )
        );
        modal.addEventListener('close', () => {
          if (!decided) reject(new Error('Workspace recovery pending.'));
        });
      });
      if (useLocal) {
        preferences = await mergeChoices(journal.base, journal.preferences, remote.preferences);
        dirty = !equal(preferences, remote.preferences);
      }
    }
  }
  const state: State = {...remote, preferences, base: structuredClone(remote.preferences), key, dirty};
  states.set(projectId, state);
  if (dirty) retain(state);
  else recoveryStorage.removeItem(key);
  return {preferences, version: remote.version};
}
export function updateWorkspace(projectId: string, patch: Partial<WorkspacePreferences>) {
  const state = states.get(projectId);
  if (!state) return;
  state.preferences = {...state.preferences, ...patch};
  state.dirty = !equal(state.preferences, state.base);
  clearTimeout(state.timer);
  if (!state.dirty) {
    if (state.flight) retain(state);
    else recoveryStorage.removeItem(state.key);
    return;
  }
  retain(state);
  state.timer = setTimeout(
    () =>
      void saveWorkspace(projectId).catch(error =>
        notify(error instanceof Error ? error.message : 'Workspace save failed.', true)
      ),
    350
  );
}
async function saveWorkspace(projectId: string): Promise<void> {
  const state = states.get(projectId);
  if (!state) return;
  clearTimeout(state.timer);
  if (state.flight) {
    await state.flight;
    if (state.dirty) await saveWorkspace(projectId);
    return;
  }
  state.flight = (async () => {
    while (state.dirty) {
      const sent = structuredClone(state.preferences),
        base = structuredClone(state.base);
      try {
        const result = await api<Saved>(`/projects/${projectId}/workspace`, 'PUT', {
          expected_version: state.version,
          preferences: sent
        });
        state.version = result.version;
        state.base = result.preferences;
        state.dirty = !equal(state.preferences, sent);
        if (state.dirty) retain(state);
        else recoveryStorage.removeItem(state.key);
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 409) {
          retain(state);
          throw error;
        }
        const remote = await api<Saved>(`/projects/${projectId}/workspace`);
        const merged = await mergeChoices(base, sent, remote.preferences);
        for (const key of keys(state.preferences))
          if (!equal(state.preferences[key], sent[key]))
            Object.assign(merged, {[key]: state.preferences[key]});
        state.preferences = merged;
        state.base = remote.preferences;
        state.version = remote.version;
        state.dirty = !equal(merged, remote.preferences);
        retain(state);
      }
    }
  })();
  try {
    await state.flight;
  } finally {
    state.flight = undefined;
  }
}
export async function flushWorkspace() {
  await Promise.all([...states.keys()].map(saveWorkspace));
}
/** The passage inspector's width. It is the one inspector-width appearance parameter, which dragging the inspector's edge also sets. */
export function workspacePanel(container: HTMLElement, appearance: Appearance) {
  const parameter = appearance.parameters.find(p => p.key === 'inspector-width');
  if (!parameter) {
    container.append(el('p', 'muted', 'Workspace settings are unavailable.'));
    return;
  }
  // The range comes first: a range input clamps a value set before its bounds.
  const control = input();
  control.type = 'range';
  control.min = String(parameter.minimum);
  control.max = String(parameter.maximum);
  control.step = '1';
  control.value = String(appearance.current(parameter.key));
  const value = el('output', '', control.value + ' px');
  const set = (width: number) => {
    control.value = String(width);
    value.textContent = width + ' px';
    appearance.adjust(parameter.key, width);
  };
  control.oninput = () => set(Number(control.value));
  // The width saves as it changes, like every Appearance setting; the bar shows Saving… and Saved.
  const row = el('div', 'settings-actions');
  row.append(
    value,
    button('Use the default width', () => set(Number(parameter.default)), 'quiet')
  );
  container.append(
    field(
      'Inspector width',
      control,
      'Width autosaves. Use arrow keys for one-pixel changes or drag the inspector edge.'
    ),
    row
  );
}
