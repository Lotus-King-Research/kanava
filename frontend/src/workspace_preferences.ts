import {api, ApiError, button, dialog, el, field, input, notify} from './client';

export interface WorkspacePreferences {
  view: 'editor' | 'reader'; editionId: string | null; projectSourceId: string | null;
  projectSourceVersion: string | null; sourceDraftId: string | null;
  searchQuery: string; searchScope: string; passageFilter: string;
  sidebar_width: number | null; inspector_width: number | null; sidebar_collapsed: boolean;
}
interface Saved {preferences: WorkspacePreferences; version: number}
interface State extends Saved {base: WorkspacePreferences; dirty: boolean; key: string; timer?: ReturnType<typeof setTimeout>; flight?: Promise<void>}
const states = new Map<string, State>();
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const keys = (value: WorkspacePreferences) => Object.keys(value) as (keyof WorkspacePreferences)[];
export const workspacePending = () => [...states.values()].some(s => s.dirty || s.flight);
function retain(state: State) { try { localStorage.setItem(state.key, JSON.stringify({base: state.base, preferences: state.preferences, version: state.version})); } catch { notify('Workspace recovery could not be journaled in this browser.', true); } }
async function mergeChoices(base: WorkspacePreferences, local: WorkspacePreferences, remote: WorkspacePreferences) {
  const merged = {...remote}, conflicts: (keyof WorkspacePreferences)[] = [];
  for (const key of keys(local)) {
    if (equal(local[key], base[key])) continue;
    if (!equal(remote[key], base[key]) && !equal(remote[key], local[key])) conflicts.push(key);
    else Object.assign(merged, {[key]: local[key]});
  }
  if (!conflicts.length) return merged;
  return new Promise<WorkspacePreferences>((resolve, reject) => {
    const modal = dialog('Review workspace preference conflicts', true); let committed = false;
    modal.append(el('p', 'muted', 'Independent changes have been combined. Choose a value for each field changed in both windows.'));
    for (const key of conflicts) {
      const choices = document.createElement('select');
      for (const [value, label] of [['saved', 'Saved: ' + String(remote[key])], ['local', 'This window: ' + String(local[key])]]) { const option = document.createElement('option'); option.value = value; option.textContent = label; choices.append(option); }
      choices.onchange = () => Object.assign(merged, {[key]: choices.value === 'local' ? local[key] : remote[key]});
      modal.append(field(key.replaceAll('_', ' '), choices));
    }
    modal.append(button('Save reviewed workspace choices', () => { committed = true; modal.close(); resolve(merged); }, 'primary'));
    modal.addEventListener('close', () => { if (!committed) reject(new Error('Workspace conflicts remain unresolved. Local choices are retained.')); });
  });
}
export async function loadWorkspace(projectId: string, libraryId: string): Promise<Saved> {
  const remote = await api<Saved>(`/projects/${projectId}/workspace`), key = `kanava-workspace-journal:${libraryId}:${projectId}`;
  let preferences = remote.preferences, dirty = false;
  const old = states.get(projectId);
  if (old?.dirty) { preferences = await mergeChoices(old.base, old.preferences, remote.preferences); dirty = !equal(preferences, remote.preferences); }
  else {
    let journal: {base: WorkspacePreferences; preferences: WorkspacePreferences} | null = null;
    try {journal = JSON.parse(localStorage.getItem(key) ?? 'null');}
    catch {throw new Error('The workspace recovery journal is unreadable. It has been retained rather than overwritten.');}
    if (journal && !equal(journal.preferences, remote.preferences)) {
      if (!journal.base || !journal.preferences) throw new Error('The workspace recovery journal has an unsupported shape and was retained.');
      const useLocal = await new Promise<boolean>((resolve, reject) => {
        const modal = dialog('Recover workspace choices'); let decided = false;
        modal.append(el('p', '', 'This browser retained workspace choices that were not acknowledged by the library.'),
          button('Review recovered choices', () => {decided = true; modal.close(); resolve(true);}, 'primary'),
          button('Use library choices', () => {decided = true; modal.close(); resolve(false);}, 'quiet'));
        modal.addEventListener('close', () => {if (!decided) reject(new Error('Workspace recovery is still pending. The local journal was retained.'));});
      });
      if (useLocal) {preferences = await mergeChoices(journal.base, journal.preferences, remote.preferences); dirty = !equal(preferences, remote.preferences);}
    }
  }
  const state: State = {...remote, preferences, base: structuredClone(remote.preferences), key, dirty}; states.set(projectId, state);
  if (dirty) retain(state); else localStorage.removeItem(key);
  return {preferences, version: remote.version};
}
export function updateWorkspace(projectId: string, patch: Partial<WorkspacePreferences>) {
  const state = states.get(projectId); if (!state) return;
  state.preferences = {...state.preferences, ...patch}; state.dirty = !equal(state.preferences, state.base);
  clearTimeout(state.timer);
  if (!state.dirty) {
    if (state.flight) retain(state); else localStorage.removeItem(state.key);
    return;
  }
  retain(state);
  state.timer = setTimeout(() => void saveWorkspace(projectId).catch(error => notify(error instanceof Error ? error.message : 'Workspace save failed.', true)), 350);
}
async function saveWorkspace(projectId: string): Promise<void> {
  const state = states.get(projectId); if (!state) return; clearTimeout(state.timer);
  if (state.flight) {await state.flight; if (state.dirty) await saveWorkspace(projectId); return;}
  state.flight = (async () => {
    while (state.dirty) {
      const sent = structuredClone(state.preferences), base = structuredClone(state.base);
      try {
        const result = await api<Saved>(`/projects/${projectId}/workspace`, 'PUT', {expected_version: state.version, preferences: sent});
        state.version = result.version; state.base = result.preferences;
        state.dirty = !equal(state.preferences, sent);
        if (state.dirty) retain(state); else localStorage.removeItem(state.key);
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 409) {retain(state); throw error;}
        const remote = await api<Saved>(`/projects/${projectId}/workspace`);
        const merged = await mergeChoices(base, sent, remote.preferences);
        for (const key of keys(state.preferences)) if (!equal(state.preferences[key], sent[key])) Object.assign(merged, {[key]: state.preferences[key]});
        state.preferences = merged; state.base = remote.preferences; state.version = remote.version;
        state.dirty = !equal(merged, remote.preferences); retain(state);
      }
    }
  })();
  try {await state.flight;} finally {state.flight = undefined;}
}
export async function flushWorkspace() {await Promise.all([...states.keys()].map(saveWorkspace));}
export function applyWorkspace(projectId: string, sidebar: HTMLElement, inspector: HTMLElement) {
  const prefs = states.get(projectId)?.preferences; if (!prefs) return;
  sidebar.hidden = prefs.sidebar_collapsed;
  if (prefs.sidebar_width === null) sidebar.style.removeProperty('width'); else sidebar.style.width = prefs.sidebar_width + 'px';
  if (prefs.inspector_width === null) inspector.style.removeProperty('width'); else inspector.style.width = prefs.inspector_width + 'px';
}
export function workspaceDialog(projectId: string, sidebar: HTMLElement, inspector: HTMLElement, closed: () => void) {
  const state = states.get(projectId); if (!state) return;
  const modal = dialog('Workspace layout');
  const set = (patch: Partial<WorkspacePreferences>) => {updateWorkspace(projectId, patch); applyWorkspace(projectId, sidebar, inspector);};
  for (const [key, label, min, max, node] of [['sidebar_width', 'Library pane width', 180, 480, sidebar], ['inspector_width', 'Context pane width', 300, 900, inspector]] as const) {
    const control = input(String(state.preferences[key] ?? Math.round(node.getBoundingClientRect().width || (key === 'sidebar_width' ? 260 : 420))));
    control.type = 'range'; control.min = String(min); control.max = String(max); control.step = '1';
    const value = el('output', '', control.value + ' px');
    control.oninput = () => {value.textContent = control.value + ' px'; set({[key]: Number(control.value)});};
    modal.append(field(label, control, 'Arrow keys resize one pixel at a time. Unset values inherit appearance settings.'), value,
      button('Inherit ' + label.toLowerCase(), () => set({[key]: null}), 'quiet'));
  }
  const collapsed = document.createElement('input'); collapsed.type = 'checkbox'; collapsed.checked = state.preferences.sidebar_collapsed;
  collapsed.onchange = () => set({sidebar_collapsed: collapsed.checked}); modal.append(field('Hide library pane', collapsed),
    button('Save workspace layout', async () => {await flushWorkspace(); modal.close();}, 'primary'));
  modal.addEventListener('close', closed);
}
