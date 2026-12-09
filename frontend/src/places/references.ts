import type {Workbench, PlaceView} from '../main';
import {button, el} from '../client';

// References: the bibliography and witnesses the notes cite. Its code loads when References first opens (#438).
/** References: the project's bibliography and its witnesses, the sources its notes cite. */
export async function referencesPlace(
  this: Workbench,
  body: HTMLElement,
  view: PlaceView,
  kind: 'bibliography' | 'witness'
) {
  if (!this.project || !this.edition) return;
  const tools = this.noteTools(),
    choices = el('div', 'segmented'),
    content = el('div', 'references-list');
  choices.setAttribute('role', 'group');
  choices.setAttribute('aria-label', 'References');
  let ticket = 0;
  const show = async (next: 'bibliography' | 'witness') => {
    const own = ++ticket;
    view.section = next === 'witness' ? 'witnesses' : 'bibliography';
    for (const choice of choices.querySelectorAll<HTMLElement>('[data-kind]'))
      choice.setAttribute('aria-pressed', String(choice.dataset.kind === next));
    content.replaceChildren();
    content.setAttribute('aria-label', next === 'witness' ? 'Witnesses' : 'Bibliography');
    await tools.mountResources(content, next);
    // Adding to the list is the place's own action, in its header beside the list it adds to.
    if (own === ticket) {
      view.actions.querySelector('.references-new')?.remove();
      const create = content.querySelector<HTMLElement>('.references-new');
      if (create) choices.after(create);
    }
    if (
      own === ticket &&
      view.root.isConnected &&
      this.fullscreen === view &&
      !this.restoring &&
      view.root.dataset.mounted
    )
      this.remember();
  };
  for (const [value, label] of [
    ['bibliography', 'Bibliography'],
    ['witness', 'Witnesses']
  ] as const) {
    const choice = button(label, () => show(value), 'segment');
    choice.dataset.kind = value;
    choices.append(choice);
  }
  content.setAttribute('role', 'region');
  view.actions.prepend(choices);
  body.replaceChildren(content);
  const golden = this.project.golden_versions?.length
    ? el(
        'p',
        'muted references-golden',
        'Collation witnesses for the Golden Edition are in its Sources view.'
      )
    : null;
  if (golden) body.append(golden);
  this.referencesShow = show;
  view.dispose = () => {
    ticket++;
    if (this.referencesShow === show) this.referencesShow = null;
  };
  await show(kind);
  view.root.dataset.mounted = 'true';
}
