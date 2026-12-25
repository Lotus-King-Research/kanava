/** Hosted identity changes storage scope, never translation behavior. Local mode retains its existing keys. */
export const hostedAccount =
  typeof document === 'undefined'
    ? (self.name ?? '')
    : (document.querySelector<HTMLMetaElement>('meta[name="kanava-account"]')?.content ?? '');
const prefix = hostedAccount ? `kanava-account:${hostedAccount}:` : '';
export const accountDatabase = (name: string) => (hostedAccount ? `${name}:${hostedAccount}` : name);
export const recoveryStorage = {
  getItem: (key: string) => localStorage.getItem(prefix + key),
  setItem: (key: string, value: string) => localStorage.setItem(prefix + key, value),
  removeItem: (key: string) => localStorage.removeItem(prefix + key),
  /** The keys that start with these words. */
  keys: (start: string) =>
    Object.keys(localStorage)
      .filter(key => key.startsWith(prefix + start))
      .map(key => key.slice(prefix.length))
};
