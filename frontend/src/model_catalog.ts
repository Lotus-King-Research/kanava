import {actionBar, announceSave, apart, api, button, el, field, input, notify, select} from './client';
import {connection} from './connections';
import {exactly} from './dates';
import {usageSummary} from './processing_history';

interface Choice {
  provider: string;
  model: string;
  reasoning: string;
}
interface Catalog {
  version: number;
  available: Choice[];
  custom: Choice[];
  slots: Record<string, string>;
  roles: Record<string, string>;
  role_labels: Record<string, string>;
  providers: Record<string, string[]>;
  model_patterns: Record<string, string>;
  efforts: string[];
  refreshed: Record<string, string>;
  warnings: string[];
}

const key = (c: Choice) => [c.provider, c.model, c.reasoning].join('/');
const label = (c: Choice) => c.model + ' · ' + c.reasoning;
const title = (s: string) => s[0].toUpperCase() + s.slice(1);

/** Settings › Models: the account's choice of models, the same in each of its libraries. */
export async function modelsPanel(panel: HTMLElement, openConnections: () => unknown) {
  let saved = await api<Catalog>('/settings/models');
  let draft = structuredClone(saved);
  const form = el('fieldset', 'model-settings');
  const slots = el('div', 'model-fields'),
    roles = el('div', 'model-roles');
  const message = el('p', 'muted'),
    count = el('p', 'muted');
  message.setAttribute('role', 'status');
  // A form, not exact details: its summary reads as the other disclosures that open a form do (cohesion C17).
  const custom = el('div'),
    addForm = el('details', 'model-add');
  const provider = select(
    Object.keys(saved.model_patterns).map(value => ({label: title(value), value})),
    'codex'
  );
  const model = input('', 'Provider model name');
  const choices = () => new Map([...draft.available, ...draft.custom].map(c => [key(c), c]));
  const defaultEffort = () =>
    Array.from(choices().values()).find(
      c => c.provider === provider.value && Object.values(draft.slots).includes(key(c))
    )?.reasoning ?? saved.efforts[0];
  const effort = select(
    saved.efforts.map(value => ({value, label: value})),
    defaultEffort()
  );
  provider.onchange = () => {
    effort.value = defaultEffort();
  };
  const describe = (id: string) => {
    const choice = choices().get(id);
    return choice ? label(choice) : id + ' (unavailable)';
  };
  const payload = (v: Catalog) => ({
    expected_version: v.version,
    slots: v.slots,
    roles: v.roles,
    custom: v.custom
  });
  async function update(refresh: boolean) {
    form.disabled = true;
    message.textContent = refresh ? 'Checking available models…' : 'Saving assignments…';
    try {
      saved = refresh
        ? await api<Catalog>('/settings/models/refresh', 'POST', {expected_version: saved.version})
        : await api<Catalog>('/settings/models', 'PUT', payload(draft));
      draft = structuredClone(saved);
      draw();
      if (!saved.warnings.length) notify(refresh ? 'Model catalog refreshed.' : 'Model assignments saved.');
    } catch (error) {
      message.textContent = error instanceof Error ? error.message : String(error);
    } finally {
      form.disabled = false;
    }
  }
  const save = button('Save changes', () => update(false), 'primary');
  const reset = button('Discard changes', () => {
    draft = structuredClone(saved);
    draw();
  });
  const refresh = button('Refresh catalog', () => update(true));
  const add = button('Add model', () => {
    const entry = {provider: provider.value, model: model.value.trim(), reasoning: effort.value};
    if (!entry.model) {
      model.focus();
      return;
    }
    if (!new RegExp(saved.model_patterns[entry.provider]).test(entry.model)) {
      message.textContent = 'This model family is disabled in Kanava.';
      return;
    }
    if (choices().has(key(entry))) {
      message.textContent = 'This model and effort are already in the catalog.';
      return;
    }
    draft.custom.push(entry);
    model.value = '';
    draw();
  });
  function status() {
    const dirty = JSON.stringify(payload(draft)) !== JSON.stringify(payload(saved));
    const missing = Object.keys(draft.slots).filter(s => !choices().has(draft.slots[s]));
    const incompatible = Object.keys(draft.roles).filter(role => {
      const choice = choices().get(draft.slots[draft.roles[role]]);
      return choice && !saved.providers[role].includes(choice.provider);
    });
    const duplicate = new Set(Object.values(draft.slots)).size !== Object.keys(draft.slots).length;
    save.disabled = !dirty || duplicate || !!missing.length || !!incompatible.length;
    reset.disabled = !dirty;
    // Models save on purpose, so the place says when there is something to save.
    announceSave(form, dirty ? 'Unsaved changes' : '', dirty ? 'unsaved' : 'saved');
    refresh.disabled = dirty;
    message.textContent = [
      ...saved.warnings,
      duplicate ? 'Choose a different model or effort for each slot.' : '',
      ...missing.map(s => 'Choose an available model for ' + title(s) + '.'),
      ...incompatible.map(r => saved.role_labels[r] + ' needs a compatible slot.'),
      dirty ? 'Save or discard your changes before refreshing.' : ''
    ]
      .filter(Boolean)
      .join(' ');
  }
  // A slot whose provider is not connected cannot run: say so where it is chosen, with the way to connect it.
  const unconnected = el('div'),
    checked = new Map<string, string>();
  function connections() {
    const used = [...new Set(Object.values(draft.slots).map(value => choices().get(value)?.provider ?? ''))];
    const missing = used.map(provider => checked.get(provider)).filter(Boolean);
    unconnected.replaceChildren();
    if (missing.length) {
      const notice = el('div', 'settings-notice');
      notice.append(
        el(
          'p',
          '',
          `Not connected: ${missing.join(', ')}. Work that needs them waits until you connect them.`
        ),
        button('Open Connections', () => void openConnections())
      );
      unconnected.append(notice);
    }
    for (const provider of used) {
      if (!provider || checked.has(provider)) continue;
      checked.set(provider, '');
      void connection(provider).then(
        status => {
          if (status.signed_in !== false) return;
          checked.set(provider, status.name);
          if (form.isConnected) connections();
        },
        () => checked.delete(provider)
      );
    }
  }
  function draw() {
    slots.replaceChildren();
    roles.replaceChildren();
    custom.replaceChildren();
    const entries = choices();
    const options = Array.from(entries, ([value, choice]) => ({
      value,
      label: title(choice.provider) + ' · ' + label(choice)
    }));
    const dates = Object.entries(saved.refreshed).map(([p, at]) => title(p) + ' refreshed ' + exactly(at));
    count.textContent = [entries.size + ' model and effort combinations', ...dates].join(' · ');
    for (const [slot, value] of Object.entries(draft.slots)) {
      const control = select(
        entries.has(value) ? options : [{value, label: describe(value)}, ...options],
        value
      );
      control.onchange = () => {
        draft.slots[slot] = control.value;
        draw();
        slots.querySelectorAll('select')[Object.keys(draft.slots).indexOf(slot)].focus();
      };
      slots.append(field(title(slot), control));
    }
    // One line for each role: its name, the slot it uses, and that slot's model beside it (weak spots X3). The slots
    // name their models once, above.
    for (const [role, name] of Object.entries(saved.role_labels)) {
      const control = select(
        Object.keys(draft.slots).map(slot => ({value: slot, label: title(slot)})),
        draft.roles[role]
      );
      for (const option of Array.from(control.options)) {
        const choice = entries.get(draft.slots[option.value]);
        option.disabled = !choice || !saved.providers[role].includes(choice.provider);
        if (choice && option.disabled) option.textContent += ' · not for this role';
      }
      const line = field(name, control, describe(draft.slots[draft.roles[role]])),
        model = line.querySelector('small')!;
      control.onchange = () => {
        draft.roles[role] = control.value;
        model.textContent = describe(draft.slots[control.value]);
        status();
      };
      roles.append(line);
    }
    for (const choice of draft.custom) {
      const row = el('div', 'settings-actions');
      const remove = button(
        'Remove',
        () => {
          draft.custom = draft.custom.filter(c => key(c) !== key(choice));
          draw();
        },
        'quiet'
      );
      remove.disabled = Object.values(draft.slots).includes(key(choice));
      remove.setAttribute('aria-label', 'Remove ' + label(choice));
      row.append(el('span', '', title(choice.provider) + ' · ' + label(choice)), remove);
      custom.append(row);
    }
    connections();
    status();
  }
  // One action bar at the foot of the form, kept in view: Discard apart, Refresh, then Save, last (coherence review A3).
  reset.classList.add('quiet');
  refresh.classList.add('quiet');
  const actions = actionBar(apart(reset), refresh, save);
  actions.classList.add('settings-actions', 'model-actions');
  addForm.append(
    el('summary', '', 'Add a model manually'),
    el(
      'p',
      'muted',
      'GPT supports Sol, and Astra from 6.3. Gemini supports Hydrogen, Carbon and Neon. Claude excludes Fable.'
    ),
    field('Provider', provider),
    field('Model name', model),
    field('Reasoning effort', effort),
    add
  );
  form.append(
    el(
      'p',
      'settings-lead',
      'Choose three models for your account. Each role uses its assigned slot when the next attempt starts, including queued work and retries.'
    ),
    el('h4', '', 'Model slots'),
    slots,
    unconnected,
    count,
    custom,
    addForm,
    el('h4', '', 'Role assignments'),
    roles,
    message,
    actions
  );
  panel.append(form);
  draw();
  // What every model call in the library reported, all projects' and any outside one (#412); each project's own
  // count is in its Processing. A usage read that fails leaves the models.
  const usage = el('section', 'library-usage');
  usage.setAttribute('aria-label', 'Usage across the library');
  usage.append(el('h4', '', 'Usage across the library'));
  panel.append(usage);
  void api<Parameters<typeof usageSummary>[0]>('/library/token-usage?limit=1').then(
    result => {
      if (usage.isConnected) usage.append(usageSummary(result));
    },
    () => {
      if (usage.isConnected) usage.append(el('p', 'muted processing-usage', 'Tokens · could not be read'));
    }
  );
}
