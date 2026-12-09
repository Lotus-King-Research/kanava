import type {Workbench, PlaceView} from '../main';
import {hostedAccount} from '../account';
import {agentAccessPanel} from '../agent_access';
import {modelsPanel} from '../model_catalog';
import {ProjectSettings} from '../management';
import {workspacePanel} from '../workspace_preferences';
import {keyboardHelp} from '../workbench_keys';
import {DictionaryPane} from '../dictionaries';
import {BackupPane} from '../backups';
import type {SourceDraftState} from '../source_editor';
import {actionBar, api, button, el, field, input, notify, report, placeSave} from '../client';
import {passageLabel} from '../labels';
import {readText} from '../text';
import type {Project, ProjectDetail} from '../types';
import {projectParts, settingsGroups, settingsSections, type SettingsSection} from '../settings_sections';

// Settings: every setting in one place, a section at a time. Its code loads when Settings first opens (#438).
/** The AI review model's sign-in or API key, in Settings. The key is never shown again once saved. */
async function aiReviewPanel(this: Workbench, container: HTMLElement) {
  const settings = await api<{
    model: string;
    configured: boolean;
    transport?: 'antigravity' | 'cli' | 'claude';
  }>('/settings/ai-review');
  // What the section holds, said as every other section does (#428).
  container.append(
    el('p', 'muted settings-lead', 'The model that reviews translations, and how Kanava reaches it.')
  );
  if (settings.transport === 'claude') {
    container.append(
      el(
        'p',
        '',
        settings.model +
          (settings.configured ? ' · Claude Code' : ' · Sign in to Claude Code on the Kanava host.')
      )
    );
    return;
  }
  if (settings.transport === 'cli') {
    container.append(el('p', '', settings.model + ' · Codex'));
    return;
  }
  if (settings.transport === 'antigravity') {
    container.append(
      el('p', '', settings.model),
      el('p', 'muted', 'Kanava uses the managed Google sign-in through Antigravity.')
    );
    return undefined;
  }
  const state = el(
    'p',
    '',
    settings.configured ? settings.model + ' · API key configured' : settings.model + ' · API key required'
  );
  const key = input(
    '',
    settings.configured ? 'Enter a new key to replace the saved key' : 'Enter a Gemini API key'
  );
  key.type = 'password';
  key.autocomplete = 'off';
  key.spellcheck = false;
  const save = button(
    'Save API key',
    async () => {
      save.disabled = true;
      try {
        await api('/settings/ai-review', 'PUT', {api_key: key.value.trim()});
        key.value = '';
        key.placeholder = 'Enter a new key to replace the saved key';
        state.textContent = settings.model + ' · API key configured';
        notify('Gemini API key saved.');
      } finally {
        save.disabled = !key.value.trim();
      }
    },
    'primary'
  );
  save.disabled = true;
  key.oninput = () => {
    save.disabled = !key.value.trim();
  };
  key.onkeydown = event => {
    if (event.key === 'Enter' && !save.disabled) save.click();
  };
  container.append(state, field('Gemini API key', key), actionBar(save));
  return () => {
    key.value = '';
  };
}
/** The passage the Appearance preview shows: the active one, or the first in view. */
function sample(this: Workbench) {
  const id = this.active ?? this.viewport?.segmentId,
    row = id ? this.scroll.querySelector<HTMLElement>(`[data-segment="${id}"]`) : null;
  const source = row?.querySelector<HTMLElement>('[data-side="source"]'),
    target = row?.querySelector<HTMLElement>('[data-side="target"]');
  if (!id || !source || !target) return undefined;
  return {
    label: passageLabel(id),
    source: readText(source),
    target: readText(target),
    phonetic: this.phonetics.get(id)?.output_text ?? ''
  };
}
/** Publication typography has one home, in Publish beside its preview. */
async function publicationTypography(this: Workbench) {
  await this.goToMode('publish');
  if (this.publishing) await this.publication?.openTypography();
}
/** Every setting in one place, one section at a time beside a list of every section, grouped by whom it applies to:
 * one project (the open one, or another chosen in the list), every project in this library, and you. */
export async function settingsPlace(
  this: Workbench,
  body: HTMLElement,
  view: PlaceView,
  section?: SettingsSection
) {
  const nav = el('nav', 'settings-nav'),
    content = el('div', 'settings-content');
  nav.setAttribute('aria-label', 'Settings sections');
  body.replaceChildren(nav, content);
  let leave: (() => void) | undefined,
    ticket = 0,
    current: SettingsSection | null = null,
    mounted = false;
  let settings: ProjectSettings | null = null,
    settingsFor = '';
  const projectHost = el('div', 'settings-project');
  const picker = el('select', 'settings-project-picker');
  picker.setAttribute('aria-label', 'Project');
  const fillPicker = () => {
    const chosen = view.project ?? '',
      listed = this.projects.filter(p => !p.archived || p.project_id === chosen);
    if (chosen && !listed.some(p => p.project_id === chosen))
      listed.unshift({
        project_id: chosen,
        title: this.project?.project.project_id === chosen ? this.project.project.title : 'This project'
      } as Project);
    picker.replaceChildren(
      ...[...(chosen ? [] : [{title: 'Choose a project', project_id: ''}]), ...listed].map(p => {
        const option = el('option', '', p.title);
        option.value = p.project_id;
        if (/[ༀ-࿿]/u.test(p.title)) option.lang = 'bo';
        return option;
      })
    );
    picker.value = chosen;
    picker.disabled = !listed.length;
  };
  const mountProject = async (id: string) => {
    if (settings && settingsFor === id) return settings;
    settings?.dispose();
    settings = null;
    this.projectSettings = null;
    settingsFor = id;
    projectHost.replaceChildren(el('p', 'muted', 'Loading project settings…'));
    const detail = await api<ProjectDetail>(`/projects/${id}`);
    if (settingsFor !== id || !view.root.isConnected) return null;
    const root = el('div'),
      created = new ProjectSettings(root, detail, projectSettingsHost.call(this));
    projectHost.replaceChildren(root);
    await created.mount();
    if (settingsFor !== id) {
      created.dispose();
      return null;
    }
    settings = created;
    this.projectSettings = created;
    return created;
  };
  const show = async (next: SettingsSection) => {
    const own = ++ticket,
      moved = current !== null && current !== next;
    leave?.();
    leave = undefined;
    current = next;
    this.settingsSection = next;
    view.section = next;
    // Another section opens at its top, not at the depth the last one was read to, and with its own save line.
    if (moved) {
      body.scrollTop = 0;
      placeSave(view.save, '');
    }
    for (const link of nav.querySelectorAll<HTMLElement>('[data-section]')) {
      if (link.dataset.section === next) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    const title = settingsSections.find(([key]) => key === next)![1],
      panel = el('section', 'settings-panel'),
      parts = projectParts[next];
    // A project section's own parts are its regions (General, Processing…); other sections are one region each.
    if (!parts) panel.setAttribute('aria-label', title);
    panel.dataset.section = next;
    if (parts) {
      content.replaceChildren(panel);
      const id = view.project;
      if (!id)
        panel.append(
          el('h3', 'settings-title', title),
          el(
            'p',
            'muted',
            this.projects.length
              ? 'Choose a project in the list to see its settings.'
              : 'No projects yet. Start one with New project.'
          )
        );
      else {
        panel.append(projectHost);
        const loaded = await mountProject(id);
        if (own === ticket) loaded?.only(parts);
      }
    } else {
      content.replaceChildren(el('h3', 'settings-title', title), panel);
      const done = await settingsPanel.call(this, next, panel);
      if (own === ticket && view.root.isConnected) leave = done;
      else done?.();
    }
    if (mounted && own === ticket && !this.restoring) this.remember();
  };
  for (const group of settingsGroups) {
    const box = el('div', 'settings-group');
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', group.title);
    box.append(el('p', 'settings-group-title', group.title));
    if (group.group === 'project') box.append(picker);
    for (const [key, title] of group.sections) {
      if ((key === 'access' || key === 'agents') && !hostedAccount) continue;
      const link = button(title, () => show(key), 'quiet settings-link');
      link.dataset.section = key;
      box.append(link);
    }
    nav.append(box);
  }
  picker.onchange = async () => {
    const id = picker.value;
    if (!id || id === view.project) return;
    view.project = id;
    fillPicker();
    await show(current && projectParts[current] ? current : 'general');
  };
  fillPicker();
  this.settingsShow = show;
  this.settingsRefreshPicker = fillPicker;
  this.settingsReload = async () => {
    if (!view.root.isConnected) return;
    await this.reloadLibrary();
    fillPicker();
    const id = view.project,
      parts = current ? projectParts[current] : undefined,
      old = settings;
    if (!parts) return;
    if (!id || !old || settingsFor !== id) {
      await show(current!);
      return;
    }
    // The section stays on screen while its new state loads beside it, hidden, then changes at once where it was.
    const own = ticket,
      detail = await api<ProjectDetail>(`/projects/${id}`);
    if (own !== ticket || settingsFor !== id || settings !== old || !view.root.isConnected) return;
    const root = el('div'),
      created = new ProjectSettings(root, detail, projectSettingsHost.call(this));
    root.hidden = true;
    projectHost.append(root);
    await created.mount();
    if (own !== ticket || settingsFor !== id || settings !== old || !view.root.isConnected) {
      created.dispose();
      root.remove();
      return;
    }
    created.only(parts);
    old.dispose();
    settings = created;
    this.projectSettings = created;
    for (const node of [...projectHost.children]) if (node !== root) node.remove();
    root.hidden = false;
  };
  view.dispose = () => {
    leave?.();
    leave = undefined;
    ticket++;
    settings?.dispose();
    settings = null;
    this.projectSettings = null;
    if (this.settingsShow === show) {
      this.settingsShow = null;
      this.settingsReload = null;
      this.settingsRefreshPicker = null;
    }
  };
  await show(section ?? this.settingsSection ?? (view.project ? 'general' : 'appearance'));
  mounted = true;
}
async function settingsPanel(
  this: Workbench,
  section: SettingsSection,
  panel: HTMLElement
): Promise<(() => void) | undefined> {
  const saveAppearance = () => {
    void this.appearance.save().catch(report);
  };
  if (section === 'appearance') {
    await this.appearance.viewPanel(
      panel,
      sample.call(this),
      this.project && this.edition ? () => publicationTypography.call(this) : undefined
    );
    return saveAppearance;
  }
  if (section === 'workspace') {
    workspacePanel(panel, this.appearance);
    return saveAppearance;
  }
  if (section === 'models') {
    await modelsPanel(panel);
    return;
  }
  if (section === 'ai-review') return aiReviewPanel.call(this, panel);
  if (section === 'dictionaries') {
    await new DictionaryPane().mount(panel);
    return undefined;
  }
  if (section === 'backups') {
    await this.flush();
    await new BackupPane().mount(panel, () => this.flush(true));
    return undefined;
  }
  if (section === 'agents') {
    await agentAccessPanel(panel);
    return undefined;
  }
  keyboardHelp(this.commands, panel);
  return undefined;
}
/** What Project settings changes in the rest of the workbench. */
function projectSettingsHost(this: Workbench) {
  return {
    renamed: async (id: string) => {
      await this.reloadLibrary();
      this.settingsRefreshPicker?.();
      if (this.project?.project.project_id !== id) return;
      const detail = await api<ProjectDetail>(`/projects/${id}`);
      if (this.project?.project.project_id !== id) return;
      this.project = detail;
      this.edition =
        detail.editions.find(e => e.translation_edition_id === this.edition?.translation_edition_id) ??
        this.edition;
      this.renameBar();
    },
    changed: async (id: string, archived?: boolean) => {
      await this.flush();
      await this.reloadLibrary();
      if (this.project?.project.project_id === id && archived) {
        // The open project went to the archive: open another, or the Library when none is left.
        await this.closeFullscreen(false);
        const next = this.projects.find(p => !p.archived)?.project_id;
        if (next) await this.openProject(next);
        else {
          await this.closePanel(false);
          this.showLibraryHome();
        }
        return;
      }
      const shown =
        this.fullscreen?.name === 'settings'
          ? this.fullscreen
          : this.fullscreen?.parent?.name === 'settings'
            ? this.fullscreen.parent
            : null;
      // The project opens again under Settings, which stays where it was and reads the project again.
      if (this.project?.project.project_id === id) await this.openProject(id);
      if (shown?.project === id) await this.settingsReload?.();
    },
    pipeline: (id: string, saved: Pick<ProjectDetail, 'project' | 'pipeline'>) => {
      const project = this.project;
      if (project?.project.project_id !== id) return;
      this.pipelineWrite++;
      project.pipeline = saved.pipeline;
      project.project = saved.project;
      this.renderChipPanel();
      void this.pollProcessing().catch(() => {});
    },
    editSource: async (id: string, draft: SourceDraftState, fresh: boolean) => {
      // A new draft opens at the passage that was in view, when the draft edits the source version on screen.
      let passage: number | undefined;
      if (this.project?.project.project_id === id) {
        const root = this.fullscreen?.parent ?? this.fullscreen,
          here = this.active ?? root?.anchor?.id;
        if (fresh && draft.base_text_version_id === this.edition?.text_version_id)
          passage = here ?? undefined;
      } else {
        await this.closeFullscreen(false);
        await this.openProject(id);
      }
      await this.startSourceDraft(draft, passage);
    },
    showSource: async (id: string, sourceId: string, version: string) => {
      await this.closeFullscreen(false);
      await this.leavePublish(false);
      await this.openProject(id);
      const project = this.project;
      if (project?.project.project_id !== id) return;
      const editions = project.editions.filter(e => e.source_edition_id === sourceId && !e.archived);
      const chosen =
        editions.find(e => e.text_version_id === version && e.purpose === 'readable') ??
        editions.find(e => e.text_version_id === version);
      // Never another version in its place: one with no unarchived edition says so.
      if (!chosen) {
        notify(
          'No unarchived edition translates that source version. Restore one in Project settings › Editions.',
          true
        );
        return;
      }
      if (this.edition?.translation_edition_id !== chosen.translation_edition_id) {
        await this.flush();
        this.edition = chosen;
        this.publication?.follow(project, chosen);
        this.rememberView();
        this.renderHeader();
        await this.loadRows();
      }
    },
    policies: async (id: string, editionId: string, place: 'glossary' | 'guidelines') => {
      // Glossary and Guidelines open from Settings as its child: Close returns to the edition they came from.
      if (this.project?.project.project_id !== id) {
        await this.closeFullscreen(false);
        await this.openProject(id);
      }
      if (this.project?.project.project_id !== id) return;
      if (this.edition?.translation_edition_id !== editionId) await this.switchEdition(editionId);
      await this.openFullscreen(place, {child: true});
    },
    current: (id: string) => (this.project?.project.project_id === id ? this.edition : null)
  };
}
