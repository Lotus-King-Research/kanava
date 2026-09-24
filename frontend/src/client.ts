import {iconButton} from './navigation_icons';
export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public diagnostics: unknown[] = []) { super(message); }
}
export const clientId = sessionStorage.getItem('kanava-client') ?? crypto.randomUUID();
sessionStorage.setItem('kanava-client', clientId);
export const operation = () => crypto.randomUUID();
export async function api<T>(path: string, method = 'GET', body?: unknown, op: string = operation()): Promise<T> {
  const response = await fetch('/api' + path, { method, headers: { 'Content-Type': 'application/json', 'X-Kanava-Client': clientId, 'X-Operation-Id': op }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!response.ok) {
    const data = await response.json().catch(() => ({code: 'CONNECTION_ERROR', message: 'The local service could not complete this operation.'}));
    throw new ApiError(data.code, data.message, response.status, data.diagnostics);
  }
  return response.json() as Promise<T>;
}
export function notify(message: string, error = false) {
  const box = document.createElement('div'); box.className = 'notice' + (error ? ' error' : ''); box.textContent = message;
  document.querySelector('#notifications')!.append(box); setTimeout(() => box.remove(), error ? 14000 : 5000);
}
export function report(error: unknown) { notify(error instanceof Error ? error.message : 'The operation did not complete.', true); }
export function el<K extends keyof HTMLElementTagNameMap>(tag: K, className = '', text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag); node.className = className; if (text !== undefined) node.textContent = text; return node;
}
export function button(label: string, action: (event: MouseEvent) => void | Promise<void>, className = '') {
  const node = el('button', className, label); node.type = 'button'; node.addEventListener('click', event => { Promise.resolve().then(() => action(event)).catch(report); }); return node;
}
export function field(label: string, control: HTMLElement, hint?: string) {
  const wrap = el('label', 'field'); const name = el('span', 'field-label', label); name.id = 'label-' + crypto.randomUUID(); control.setAttribute('aria-labelledby', name.id); wrap.append(name, control); if (hint) { const help = el('small', '', hint); help.id = 'hint-' + crypto.randomUUID(); control.setAttribute('aria-describedby', help.id); wrap.append(help); } return wrap;
}
export function input(value = '', placeholder = '') { const node = el('input'); node.value = value; node.placeholder = placeholder; return node; }
export function select(options: {label: string; value: string}[], value: string) { const node = el('select'); for (const option of options) { const child = el('option', '', option.label); child.value = option.value; node.append(child); } node.value = value; return node; }
export function dialog(title: string, wide = false) {
  const node = el('dialog', wide ? 'modal wide' : 'modal'); const origin = document.activeElement as HTMLElement | null;
  const top = el('header', 'modal-header'); const heading = el('h2', '', title); heading.id = 'dialog-' + crypto.randomUUID(); node.setAttribute('aria-labelledby', heading.id); top.append(heading, iconButton('close', 'Close', () => node.close())); node.append(top);
  node.addEventListener('click', event => { if (event.target === node) { const r = node.getBoundingClientRect(); if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) node.close(); } });
  node.addEventListener('close', () => { node.remove(); origin?.focus(); }); document.body.append(node); node.showModal(); return node;
}
