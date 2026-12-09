import {button, dialog, el, input, report} from './client';
import {glossaryColumns, blankRow, clipboardGrid, parseDelimited, csvText, gridDiff} from './glossary_data';
import {GlossarySession} from './glossary_session';
import {iconButton} from './navigation_icons';

export class GlossaryTable {
  readonly root = el('section', 'glossary-table-workspace');
  readonly session: GlossarySession;
  private scroll = el('div', 'glossary-grid-scroll');
  private table = el('table', 'glossary-grid');
  private body = el('tbody');
  private status = el('span', 'glossary-table-status');
  private summary = el('span', 'glossary-table-summary');
  private retry = button('Retry autosave', () => this.flush(), 'quiet');
  private compare = button('Review conflicting changes', () => this.review(), 'quiet');
  private undo = iconButton('undo', 'Undo glossary edit', () => this.travel());
  private redo = iconButton('redo', 'Redo glossary edit', () => this.travel(true));
  private selected = new Set<string>();
  private anchor: {row: string; column: number} | null = null;
  private lastChecked = 0;
  private mounted = new Map<string, HTMLTableRowElement>();
  private frame = 0;
  private rowHeight =
    parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--grid-row-height')) || 116;
  private alive = true;
  private loading: Promise<void> | null = null;
  constructor(
    policyId: string,
    library: string,
    language: string,
    private closed: () => Promise<void>,
    sharedProject?: string
  ) {
    this.session = new GlossarySession(policyId, library, language, sharedProject);
  }
  focusEntry(id: string) {
    this.focus(id, 0);
  }
  private header() {
    return this.table.tHead?.offsetHeight ?? 0;
  }
  get pending() {
    return this.session.pending;
  }
  async mount() {
    this.root.setAttribute('aria-label', 'Glossary collection table');
    this.root.tabIndex = -1;
    const header = el('header', 'glossary-table-header'),
      title = el('h2', '', 'Loading collection…'),
      tools = el('div', 'glossary-table-actions');
    const amount = input('1');
    amount.type = 'number';
    amount.min = '1';
    amount.max = '1000';
    amount.setAttribute('aria-label', 'Number of rows to add');
    const add = button(
      'Add rows',
      () => {
        const n = amount.valueAsNumber;
        if (!Number.isInteger(n) || n < 1 || n > 1000) throw new Error('Choose between 1 and 1,000 rows.');
        const rows = [...this.session.rows, ...Array.from({length: n}, blankRow)];
        const first = rows[this.session.rows.length];
        this.session.commit(gridDiff(this.session.rows, rows), first.entry_id, 0);
        this.focus(first.entry_id, 0);
      },
      'quiet'
    );
    const remove = button(
      'Remove selected rows',
      () => {
        const rows = this.session.rows.filter(r => !this.selected.has(r.entry_id));
        this.session.commit(gridDiff(this.session.rows, rows), rows[0]?.entry_id ?? '', 0);
        this.selected.clear();
        this.render();
      },
      'quiet'
    );
    const file = input();
    file.type = 'file';
    file.accept = '.csv,.tsv,text/csv,text/tab-separated-values';
    file.hidden = true;
    file.onchange = () => {
      const chosen = file.files?.[0];
      if (chosen)
        void chosen
          .arrayBuffer()
          .then(bytes => {
            if (!this.alive) return;
            const text = new TextDecoder('utf-8', {fatal: true}).decode(bytes);
            const rows = parseDelimited(text, chosen.name.toLowerCase().endsWith('.tsv') ? '\t' : ',');
            if (rows.some(r => r.length !== 8))
              throw new Error('The file must have the eight glossary columns. Nothing was imported.');
            this.pasteRows(rows, this.session.rows.length, 0);
            file.value = '';
          })
          .catch(report);
    };
    const download = button(
      'Export CSV',
      () => {
        const url = URL.createObjectURL(
            new Blob([csvText(this.session.rows)], {type: 'text/csv;charset=utf-8'})
          ),
          a = el('a');
        a.href = url;
        a.download = this.session.state.name + '.csv';
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      },
      'quiet'
    );
    const close = button(
      '',
      async () => {
        close.disabled = true;
        try {
          await this.flush();
          await this.closed();
        } finally {
          close.disabled = false;
        }
      },
      'quiet glossary-table-close'
    );
    close.textContent = '×';
    close.setAttribute('aria-label', 'Close glossary table');
    close.title = 'Close glossary table';
    this.root.setAttribute('aria-busy', 'true');
    tools.inert = true;
    this.scroll.inert = true;
    close.disabled = true;
    tools.append(
      this.undo,
      this.redo,
      amount,
      add,
      remove,
      button('Import CSV', () => file.click(), 'quiet'),
      download,
      file
    );
    header.append(title, this.status, tools, close);
    const head = el('thead'),
      tr = el('tr');
    tr.append(el('th', 'grid-row-heading', '#'));
    for (const column of glossaryColumns) {
      const th = el('th', '', column);
      th.scope = 'col';
      tr.append(th);
    }
    head.append(tr);
    this.table.append(head, this.body);
    this.scroll.append(this.table);
    const footer = el('footer', 'glossary-table-footer');
    footer.append(this.summary, this.retry, this.compare);
    this.root.append(header, this.scroll, footer);
    this.scroll.addEventListener(
      'scroll',
      () => {
        if (!this.frame)
          this.frame = requestAnimationFrame(() => {
            this.frame = 0;
            this.render();
          });
      },
      {passive: true}
    );
    this.root.addEventListener('keydown', event => this.key(event));
    this.root.addEventListener('beforeinput', event => {
      if (!event.isComposing && ['historyUndo', 'historyRedo'].includes(event.inputType)) {
        event.preventDefault();
        event.stopPropagation();
        this.travel(event.inputType === 'historyRedo');
      }
    });
    this.root.addEventListener('paste', event => {
      try {
        if (this.session.composing) return;
        const data = event.clipboardData;
        if (!data) return;
        let grid = clipboardGrid(data);
        const empty =
          this.anchor && this.session.rows.find(r => r.entry_id === this.anchor!.row)?.cells.every(v => !v);
        if (
          !grid &&
          (!(event.target instanceof HTMLTextAreaElement) ||
            this.selected.size ||
            (empty && /[\r\n]/.test(data.getData('text/plain'))))
        )
          grid = parseDelimited(data.getData('text/plain'));
        if (!grid) return;
        event.preventDefault();
        event.stopPropagation();
        const selected = this.session.rows.findIndex(r => this.selected.has(r.entry_id));
        const index =
          selected >= 0
            ? selected
            : this.anchor
              ? this.session.rows.findIndex(r => r.entry_id === this.anchor!.row)
              : this.session.rows.length;
        this.pasteRows(grid, Math.max(0, index), selected >= 0 ? 0 : (this.anchor?.column ?? 0));
      } catch (error) {
        event.preventDefault();
        report(error);
      }
    });
    this.root.addEventListener('copy', event => {
      if (!this.selected.size || !event.clipboardData) return;
      const rows = this.session.rows.filter(r => this.selected.has(r.entry_id));
      event.clipboardData.setData(
        'text/plain',
        rows
          .map(r =>
            r.cells.map(v => (/[\t\n\r"]/.test(v) ? '"' + v.replaceAll('"', '""') + '"' : v)).join('\t')
          )
          .join('\r\n')
      );
      event.preventDefault();
    });
    this.status.setAttribute('role', 'status');
    this.session.changed = () => {
      this.status.textContent = this.session.status;
      this.retry.hidden = !this.session.error;
      this.compare.hidden = !this.session.error;
      this.undo.disabled = !this.session.undo.length;
      this.redo.disabled = !this.session.redo.length;
      const incomplete = this.session.rows.filter(r => !r.cells[0].trim() || !r.cells[1].trim()).length;
      this.summary.textContent = `${this.session.rows.length} rows${incomplete ? ' · ' + incomplete + ' incomplete, saved but not applied' : ''} · Changes autosave. Tab moves across cells; Shift+Enter adds a line.`;
      remove.disabled = !this.selected.size;
      this.render();
    };
    this.loading = this.session.load();
    try {
      await this.loading;
    } finally {
      this.loading = null;
    }
    if (!this.alive) return;
    tools.inert = false;
    this.scroll.inert = false;
    close.disabled = false;
    this.root.removeAttribute('aria-busy');
    title.textContent = this.session.state.name;
    this.session.changed();
    this.root.focus({preventScroll: true});
  }
  private rowNode(id: string, index: number) {
    const tr = el('tr');
    tr.dataset.entry = id;
    const number = el('th', 'grid-row-number');
    number.scope = 'row';
    const check = input();
    check.type = 'checkbox';
    check.setAttribute('aria-label', `Select row ${index + 1}`);
    check.onclick = event => {
      const at = this.session.rows.findIndex(r => r.entry_id === id);
      if (event.shiftKey) {
        for (const row of this.session.rows.slice(
          Math.min(at, this.lastChecked),
          Math.max(at, this.lastChecked) + 1
        ))
          this.selected.add(row.entry_id);
      } else if (check.checked) this.selected.add(id);
      else this.selected.delete(id);
      this.lastChecked = at;
      this.session.changed();
    };
    number.append(check, el('span', '', String(index + 1)));
    tr.append(number);
    for (let c = 0; c < 8; c++) {
      const td = el('td'),
        control = el('textarea', c === 0 ? 'glossary-cell tibetan' : 'glossary-cell');
      control.rows = 3;
      control.spellcheck = c !== 0;
      control.lang = c === 0 ? 'bo' : this.session.language;
      control.dataset.column = String(c);
      control.setAttribute('aria-label', `${glossaryColumns[c]} row ${index + 1}`);
      const update = () => {
        const row = this.session.rows.find(r => r.entry_id === id);
        if (!row || row.cells[c] === control.value) return;
        const after = [...row.cells];
        after[c] = control.value;
        this.session.commit(
          [
            {
              entry_id: id,
              before: [...row.cells],
              after,
              after_id: this.session.rows[this.session.rows.indexOf(row) - 1]?.entry_id ?? null
            }
          ],
          id,
          c,
          `${id}:${c}`
        );
      };
      control.onfocus = () => {
        this.anchor = {row: id, column: c};
      };
      control.oninput = event => {
        if (!(event as InputEvent).isComposing && !this.session.composing) update();
      };
      control.addEventListener('compositionstart', () => {
        this.session.composing = true;
      });
      control.addEventListener('compositionend', () => {
        update();
        this.session.endComposition();
      });
      td.append(control);
      tr.append(td);
    }
    return tr;
  }
  private render() {
    if (!this.alive) return;
    const rows = this.session.rows,
      n = rows.length;
    this.table.setAttribute('aria-rowcount', String(n + 1));
    if (!n) {
      if (!this.body.querySelector('.glossary-empty')) {
        const tr = el('tr', 'glossary-empty'),
          td = el('td', '', 'No entries yet. Add rows, paste a table here, or import a CSV.');
        td.colSpan = 9;
        td.tabIndex = 0;
        tr.append(td);
        this.body.replaceChildren(tr);
        this.mounted.clear();
      }
      return;
    }
    const first = Math.max(0, Math.floor((this.scroll.scrollTop - this.header()) / this.rowHeight) - 5),
      last = Math.min(n, first + Math.ceil((this.scroll.clientHeight || 700) / this.rowHeight) + 14),
      wanted = new Set<number>();
    for (let i = first; i < last; i++) wanted.add(i);
    const focused = document.activeElement?.closest<HTMLTableRowElement>('tr[data-entry]');
    if (focused && this.body.contains(focused)) {
      const index = rows.findIndex(r => r.entry_id === focused.dataset.entry);
      if (index >= 0) wanted.add(index);
    }
    const nodes: HTMLTableRowElement[] = [];
    let previous = 0;
    const space = (height: number) => {
      if (height <= 0) return;
      const tr = el('tr', 'grid-spacer');
      tr.setAttribute('aria-hidden', 'true');
      const td = el('td');
      td.colSpan = 9;
      td.style.height = height + 'px';
      tr.append(td);
      nodes.push(tr);
    };
    for (const index of [...wanted].sort((a, b) => a - b)) {
      space((index - previous) * this.rowHeight);
      previous = index + 1;
      const row = rows[index];
      let tr = this.mounted.get(row.entry_id);
      if (!tr) {
        tr = this.rowNode(row.entry_id, index);
        this.mounted.set(row.entry_id, tr);
      }
      tr.setAttribute('aria-rowindex', String(index + 2));
      tr.dataset.selected = String(this.selected.has(row.entry_id));
      tr.dataset.incomplete = String(!row.cells[0].trim() || !row.cells[1].trim());
      const check = tr.querySelector<HTMLInputElement>('input')!;
      check.checked = this.selected.has(row.entry_id);
      check.setAttribute('aria-label', `Select row ${index + 1}`);
      tr.querySelector('th span')!.textContent = String(index + 1);
      for (const control of tr.querySelectorAll<HTMLTextAreaElement>('textarea')) {
        const c = Number(control.dataset.column);
        if (control.value !== row.cells[c] && !(this.session.composing && document.activeElement === control))
          control.value = row.cells[c];
        control.setAttribute('aria-label', `${glossaryColumns[c]} row ${index + 1}`);
      }
      nodes.push(tr);
    }
    space((n - previous) * this.rowHeight);
    const keep = new Set<Node>(nodes);
    for (const node of [...this.body.children]) if (!keep.has(node)) node.remove();
    for (const [id, node] of this.mounted) if (!keep.has(node)) this.mounted.delete(id);
    let cursor = this.body.firstChild;
    for (const node of nodes) {
      if (node === cursor) cursor = cursor.nextSibling;
      else this.body.insertBefore(node, cursor);
    }
  }
  private focus(id: string, column: number) {
    const index = this.session.rows.findIndex(r => r.entry_id === id);
    if (index < 0) return;
    this.anchor = {row: id, column};
    const y = index * this.rowHeight;
    if (
      y < this.scroll.scrollTop ||
      y + this.rowHeight > this.scroll.scrollTop + this.scroll.clientHeight - this.header()
    )
      this.scroll.scrollTop = Math.max(0, y - 80);
    this.render();
    const target = this.mounted.get(id)?.querySelectorAll('textarea')[column];
    target?.focus({preventScroll: true});
    target?.setSelectionRange(0, 0);
    if (target) {
      const box = target.getBoundingClientRect(),
        view = this.scroll.getBoundingClientRect();
      if (box.left < view.left) this.scroll.scrollLeft -= view.left - box.left;
      else if (box.right > view.right - 16) this.scroll.scrollLeft += box.right - view.right + 16;
    }
  }
  private travel(redo = false) {
    try {
      const action = this.session.travel(redo);
      if (action) {
        this.render();
        this.focus(action.row, action.column);
      }
    } catch (error) {
      report(error);
    }
  }
  private key(event: KeyboardEvent) {
    if (event.isComposing || this.session.composing) return;
    if ((event.metaKey || event.ctrlKey) && ['z', 'y', 's'].includes(event.key.toLowerCase())) {
      event.preventDefault();
      event.stopPropagation();
      if (event.key.toLowerCase() === 's') void this.flush().catch(report);
      else this.travel(event.key.toLowerCase() === 'y' || event.shiftKey);
      return;
    }
    if (!(event.target instanceof HTMLTextAreaElement)) return;
    // Esc leaves the cell first; a second Esc closes the table.
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      this.root.focus({preventScroll: true});
      return;
    }
    if (event.key === 'Tab' || (event.key === 'Enter' && !event.shiftKey && !event.altKey)) {
      event.preventDefault();
      event.stopPropagation();
      const cell = event.target,
        id = cell.closest<HTMLElement>('tr')!.dataset.entry!;
      let row = this.session.rows.findIndex(r => r.entry_id === id),
        column = Number(cell.dataset.column);
      if (event.key === 'Enter') row++;
      else {
        column += event.shiftKey ? -1 : 1;
        if (column > 7) {
          column = 0;
          row++;
        }
        if (column < 0) {
          column = 7;
          row--;
        }
      }
      if (row < 0) return;
      if (row >= this.session.rows.length) {
        const blank = blankRow();
        this.session.commit(
          [
            {
              entry_id: blank.entry_id,
              before: null,
              after: blank.cells,
              after_id: this.session.rows.at(-1)?.entry_id ?? null
            }
          ],
          blank.entry_id,
          column
        );
      }
      this.selected.clear();
      this.focus(this.session.rows[row].entry_id, column);
    }
  }
  private pasteRows(grid: string[][], start: number, column: number) {
    if (!grid.length) return;
    if (grid.some(r => r.length > 8 - column))
      throw new Error('Paste exceeds the eight glossary columns. Nothing was changed.');
    const rows = structuredClone(this.session.rows);
    start = Math.min(start, rows.length);
    // Empty slots are filled first; surplus clipboard rows are inserted before existing populated work.
    if (start < rows.length && rows[start].cells.every(v => !v)) {
      let end = start;
      while (end < rows.length && rows[end].cells.every(v => !v)) end++;
      if (grid.length > end - start)
        rows.splice(end, 0, ...Array.from({length: grid.length - (end - start)}, blankRow));
    }
    while (rows.length < start + grid.length) rows.push(blankRow());
    for (const [r, values] of grid.entries())
      for (const [c, value] of values.entries()) rows[start + r].cells[column + c] = value;
    const id = rows[start].entry_id;
    this.selected.clear();
    this.session.commit(gridDiff(this.session.rows, rows), id, column);
    this.focus(id, column);
  }
  private async review() {
    const {saved, patches} = await this.session.comparison();
    const modal = dialog('Compare glossary changes', true);
    modal.append(
      el(
        'p',
        '',
        'Collection changed in another window. Review conflicting cells. Other saved changes are kept.'
      )
    );
    const current = new Map(saved.rows.map(r => [r.entry_id, r]));
    for (const p of patches) {
      const section = el('section', 'glossary-conflict');
      for (let c = 0; c < 8; c++)
        if (p.before?.[c] !== p.after?.[c])
          section.append(
            el('h4', '', glossaryColumns[c]),
            el('p', '', `Saved: ${current.get(p.entry_id)?.cells[c] ?? '(row absent)'}`),
            el('p', '', `Local edit · ${p.after?.[c] ?? '(remove row)'}`)
          );
      modal.append(section);
    }
    for (const [label, keep] of [
      ['Use saved collection', false],
      ['Apply reviewed changes', true]
    ] as const)
      modal.append(
        button(
          label,
          async () => {
            await this.session.resolve(saved, keep);
            this.render();
            modal.close();
          },
          keep ? 'primary' : 'quiet'
        )
      );
  }
  async flush() {
    if (this.loading) await this.loading;
    await this.session.flush();
  }
  dispose() {
    this.alive = false;
    cancelAnimationFrame(this.frame);
    this.session.dispose();
    this.root.remove();
  }
}
