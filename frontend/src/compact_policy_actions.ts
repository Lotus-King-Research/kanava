import {setIcon, type NavigationIcon} from './navigation_icons';

const icons: Record<string, NavigationIcon> = {
  'Save policy revision':'check', 'Discard unsaved changes':'close',
  'Compare with saved policy':'research', 'Retry draft save':'refresh',
  'Save as separate draft':'copy', 'Duplicate collection':'copy',
  'Export collection':'download', 'Import collection':'upload',
  'Revision history':'history', 'Used by':'info',
  'Recover policy drafts':'undo', 'Recovery history':'history',
  'Undo policy change':'undo', 'Redo policy change':'redo',
  'Policy impact':'research', 'Apply shared collections':'check',
  '+ Add term':'plus', 'Add reference':'plus', 'Remove reference':'close',
};

/** Retain each existing command and accessible name while quieting legacy controls. */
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
    if (!root.isConnected) { observer.disconnect(); return; }
    if (!pending) { pending = true; requestAnimationFrame(render); }
  });
  observer.observe(root, {childList:true, subtree:true});
  render();
}
