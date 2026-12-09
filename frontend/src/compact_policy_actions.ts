import {setIcon, type NavigationIcon} from './navigation_icons';

// The draft's own commands in the Glossary's Collection settings; the Glossary carries the collection actions.
const icons: Record<string, NavigationIcon> = {
  'Apply changes': 'check',
  'Discard changes': 'close',
  'Compare with saved version': 'research',
  'Retry draft save': 'refresh',
  'Keep as a separate draft': 'copy',
  'Undo change': 'undo',
  'Redo change': 'redo',
  'Affected passages': 'research',
  '+ Add term': 'plus',
  'Add reference': 'plus',
  'Remove reference': 'close'
};

/** Retain each command and accessible name while matching the Glossary's icon controls. */
export function compactPolicyActions(root: HTMLElement) {
  let pending = false;
  const render = () => {
    pending = false;
    if (!root.isConnected) return;
    for (const control of root.querySelectorAll<HTMLButtonElement>('button')) {
      if (control.querySelector('svg')) continue;
      const label = control.textContent?.trim() ?? '';
      const icon = icons[label];
      if (!icon) continue;
      control.setAttribute('aria-label', label);
      control.dataset.tooltip = label;
      control.classList.add('icon-control');
      setIcon(control, icon);
    }
  };
  const observer = new MutationObserver(() => {
    if (!root.isConnected) {
      observer.disconnect();
      return;
    }
    if (!pending) {
      pending = true;
      requestAnimationFrame(render);
    }
  });
  observer.observe(root, {childList: true, subtree: true});
  render();
}
