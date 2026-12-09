export const glossaryColumns = [
  'Tibetan',
  'English',
  'Meaning and scope',
  'Allowed grammatical forms',
  'Contextual exceptions',
  'Related entries',
  'Rationale and sources',
  'Status and open questions'
] as const;
export const glossaryFields = [
  'headword',
  'preferred',
  'definition',
  'grammatical_forms',
  'context',
  'related_entries',
  'rationale',
  'status'
] as const;
export interface GridRow {
  entry_id: string;
  cells: string[];
}
export interface GridState {
  policy_id: string;
  name: string;
  revision: number;
  version: number;
  columns: string[];
  rows: GridRow[];
  incomplete: number;
}
export interface GridPatch {
  entry_id: string;
  before: string[] | null;
  after: string[] | null;
  after_id: string | null;
}
export const blankRow = (): GridRow => ({entry_id: crypto.randomUUID(), cells: Array(8).fill('')});
export const equalCells = (a: string[] | undefined, b: string[] | undefined) =>
  JSON.stringify(a) === JSON.stringify(b);
export function gridDiff(base: GridRow[], rows: GridRow[]): GridPatch[] {
  const old = new Map(base.map(r => [r.entry_id, r])),
    patches: GridPatch[] = [];
  for (const [index, row] of rows.entries()) {
    const before = old.get(row.entry_id);
    if (!equalCells(before?.cells, row.cells))
      patches.push({
        entry_id: row.entry_id,
        before: before?.cells ?? null,
        after: [...row.cells],
        after_id: rows[index - 1]?.entry_id ?? null
      });
    old.delete(row.entry_id);
  }
  for (const row of old.values())
    patches.push({
      entry_id: row.entry_id,
      before: [...row.cells],
      after: null,
      after_id: base[base.indexOf(row) - 1]?.entry_id ?? null
    });
  return patches;
}
/** Rebase only changed cells; independent edits from another window survive. */
export function overlayChanges(base: GridRow[], patches: GridPatch[]): GridRow[] {
  const rows = structuredClone(base);
  for (const p of patches) {
    const at = rows.findIndex(r => r.entry_id === p.entry_id);
    if (p.after === null) {
      if (at >= 0) rows.splice(at, 1);
      continue;
    }
    if (at < 0) {
      const index = p.after_id ? rows.findIndex(r => r.entry_id === p.after_id) + 1 : 0;
      rows.splice(index, 0, {entry_id: p.entry_id, cells: [...p.after]});
    } else
      for (let c = 0; c < 8; c++) if (!p.before || p.before[c] !== p.after[c]) rows[at].cells[c] = p.after[c];
  }
  return rows;
}
export function parseDelimited(text: string, delimiter = '\t'): string[][] {
  const rows: string[][] = [];
  let row: string[] = [],
    cell = '',
    quoted = false,
    closed = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i++;
        } else {
          quoted = false;
          closed = true;
        }
      } else cell += ch;
      continue;
    }
    if (ch === '"' && !cell && !closed) {
      quoted = true;
      continue;
    }
    if (ch === delimiter) {
      row.push(cell);
      cell = '';
      closed = false;
      continue;
    }
    if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
      closed = false;
      continue;
    }
    if (closed) throw new Error('Unexpected text after a quoted clipboard cell. Nothing was pasted.');
    cell += ch;
  }
  if (quoted) throw new Error('An unclosed quoted cell was found. Nothing was pasted.');
  if (row.length || cell || closed) rows.push([...row, cell]);
  if (
    rows[0]?.length === 8 &&
    rows[0].every((v, i) => v.replace(/^\uFEFF/, '').trim() === glossaryColumns[i])
  )
    rows.shift();
  return rows;
}
export function clipboardGrid(data: DataTransfer): string[][] | null {
  const html = data.getData('text/html');
  if (html) {
    const document = new DOMParser().parseFromString(html, 'text/html'),
      table = document.querySelector('table');
    if (table) {
      if (
        [...table.querySelectorAll('td,th')].some(
          n => Number(n.getAttribute('colspan') ?? 1) > 1 || Number(n.getAttribute('rowspan') ?? 1) > 1
        )
      )
        throw new Error('Unmerge spreadsheet cells before pasting. Nothing was changed.');
      table.querySelectorAll('script,style').forEach(n => n.remove());
      table.querySelectorAll('br').forEach(n => n.replaceWith('\n'));
      const rows = [...table.querySelectorAll('tr')].map(tr =>
        [...tr.querySelectorAll(':scope > td,:scope > th')].map(td => td.textContent ?? '')
      );
      if (rows.some(row => row.length > 8))
        throw new Error('Paste has more than eight columns. Nothing was changed.');
      if (rows[0]?.length === 8 && rows[0].every((v, i) => v.trim() === glossaryColumns[i])) rows.shift();
      return rows;
    }
  }
  const plain = data.getData('text/plain');
  if (plain.includes('\t')) return parseDelimited(plain);
  if (plain.includes(',')) {
    try {
      const rows = parseDelimited(plain, ',');
      if (rows.length && rows.every(r => r.length === 8)) return rows;
    } catch {
      /* Ordinary prose can contain quotes and commas; keep it in its cell. */
    }
  }
  return null;
}
export function csvText(rows: GridRow[]): string {
  const escape = (value: string) => '"' + value.replaceAll('"', '""') + '"';
  return (
    [Array.from(glossaryColumns), ...rows.map(r => r.cells)].map(r => r.map(escape).join(',')).join('\r\n') +
    '\r\n'
  );
}
