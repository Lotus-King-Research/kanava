import {recoveryStorage} from './account';
/** A response belongs to its submitted operation, not to an obsolete form instance. */
const eventName = 'kanava:form-recovery';
export interface RecoveryNotice<T> {
  value: T;
  message: string;
  saved?: unknown;
}
export function bindFormRecovery<T>(
  root: HTMLElement,
  key: string,
  receive: (notice: RecoveryNotice<T>) => void
) {
  root.dataset.recoveryKey = key;
  root.addEventListener(eventName, event => receive((event as CustomEvent<RecoveryNotice<T>>).detail));
}
export function settleFormRecovery<T>(
  key: string,
  owns: (value: T) => boolean,
  update: (value: T) => T,
  message: string,
  saved?: unknown
): boolean {
  const raw = recoveryStorage.getItem(key);
  if (raw === null) return false;
  const current = JSON.parse(raw) as T;
  // Another form may have already confirmed this operation and started a new one.
  if (!owns(current)) return false;
  const value = update(current);
  recoveryStorage.setItem(key, JSON.stringify(value));
  for (const form of document.querySelectorAll<HTMLElement>('[data-recovery-key]')) {
    if (form.dataset.recoveryKey === key)
      form.dispatchEvent(new CustomEvent<RecoveryNotice<T>>(eventName, {detail: {value, message, saved}}));
  }
  return true;
}
