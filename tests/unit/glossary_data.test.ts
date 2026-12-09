import {describe, expect, it} from 'vitest';
import {
  blankRow,
  clipboardGrid,
  csvText,
  equalCells,
  type GridRow,
  glossaryColumns,
  gridDiff,
  overlayChanges,
  parseDelimited
} from '../../frontend/src/glossary_data';

const row = (entry_id: string, ...cells: string[]): GridRow => ({
  entry_id,
  cells: [...cells, ...Array(8 - cells.length).fill('')]
});
/** A clipboard holding only plain text, as a spreadsheet or a text editor leaves it. */
const clipboard = (plain: string) =>
  ({getData: (type: string) => (type === 'text/plain' ? plain : '')}) as unknown as DataTransfer;

describe('parseDelimited', () => {
  it('reads rows and cells, with or without a last line break', () => {
    expect(parseDelimited('a\tb\tc\nd\te\tf\n')).toEqual([
      ['a', 'b', 'c'],
      ['d', 'e', 'f']
    ]);
    expect(parseDelimited('a\tb')).toEqual([['a', 'b']]);
    expect(parseDelimited('a\tb\r\nc\td\r\n')).toEqual([
      ['a', 'b'],
      ['c', 'd']
    ]);
    expect(parseDelimited('a\t\tc')).toEqual([['a', '', 'c']]);
    expect(parseDelimited('')).toEqual([]);
  });
  it('keeps delimiters, line breaks and doubled quotes inside a quoted cell', () => {
    expect(parseDelimited('"one\ttwo"\t"say ""hi"""\t"line\nbreak"\n')).toEqual([
      ['one\ttwo', 'say "hi"', 'line\nbreak']
    ]);
  });
  it('keeps a quote inside a cell as it is', () => {
    expect(parseDelimited('say "hi"\tx')).toEqual([['say "hi"', 'x']]);
  });
  it('reads commas as well as tabs', () => {
    expect(parseDelimited('a,"b, c",d', ',')).toEqual([['a', 'b, c', 'd']]);
  });
  it('drops the glossary’s own header row', () => {
    const header = glossaryColumns.map((name, index) => (index ? ` ${name} ` : `﻿${name}`)).join('\t');
    expect(parseDelimited(`${header}\nཆོས\tdharma`)).toEqual([['ཆོས', 'dharma']]);
    expect(parseDelimited('Tibetan\tEnglish\nཆོས\tdharma')).toEqual([
      ['Tibetan', 'English'],
      ['ཆོས', 'dharma']
    ]);
  });
  it('refuses a broken quoted cell, so nothing is pasted', () => {
    expect(() => parseDelimited('"open\tcell')).toThrow(
      'An unclosed quoted cell was found. Nothing was pasted.'
    );
    expect(() => parseDelimited('"closed"after')).toThrow(
      'Unexpected text after a quoted clipboard cell. Nothing was pasted.'
    );
  });
});

describe('csvText', () => {
  it('writes the header and every cell quoted, with CRLF line ends', () => {
    expect(csvText([row('e1', 'སྟོང་པ་ཉིད', 'emptiness', 'Say "empty"')])).toBe(
      `${glossaryColumns.map(name => `"${name}"`).join(',')}\r\n` +
        '"སྟོང་པ་ཉིད","emptiness","Say ""empty""","","","","",""\r\n'
    );
  });
  it('reads back as the rows it wrote', () => {
    const rows = [row('e1', 'ཆོས', 'dharma', 'line\nbreak'), row('e2', 'བྱང་ཆུབ', 'awakening, bodhi')];
    expect(parseDelimited(csvText(rows), ',')).toEqual(rows.map(r => r.cells));
  });
});

describe('gridDiff and overlayChanges', () => {
  const base = [row('e1', 'ཆོས', 'dharma'), row('e2', 'བྱང་ཆུབ', 'awakening'), row('e3', 'སེམས', 'mind')];

  it('lists changed, added and removed rows with the row each follows', () => {
    const rows = [base[0], row('e2', 'བྱང་ཆུབ', 'enlightenment'), row('e4', 'ལམ', 'path')];
    expect(gridDiff(base, rows)).toEqual([
      {entry_id: 'e2', before: base[1].cells, after: rows[1].cells, after_id: 'e1'},
      {entry_id: 'e4', before: null, after: rows[2].cells, after_id: 'e2'},
      {entry_id: 'e3', before: base[2].cells, after: null, after_id: 'e2'}
    ]);
    expect(gridDiff(base, base)).toEqual([]);
  });
  it('applies only the changed cells, so another window’s edits survive', () => {
    const edited = [base[0], row('e2', 'བྱང་ཆུབ', 'enlightenment'), base[2]],
      patches = gridDiff(base, edited),
      // Another window changed the same row's definition meanwhile.
      theirs = [base[0], row('e2', 'བྱང་ཆུབ', 'awakening', 'Their definition'), base[2]];
    expect(overlayChanges(theirs, patches)[1].cells.slice(0, 3)).toEqual([
      'བྱང་ཆུབ',
      'enlightenment',
      'Their definition'
    ]);
    expect(theirs[1].cells[1]).toBe('awakening');
  });
  it('puts an added row after the row it followed, and removes a removed one', () => {
    const rows = overlayChanges(base, [
      {entry_id: 'e4', before: null, after: row('e4', 'ལམ').cells, after_id: 'e1'},
      {entry_id: 'e5', before: null, after: row('e5', 'གཞི').cells, after_id: null},
      {entry_id: 'e3', before: base[2].cells, after: null, after_id: 'e2'}
    ]);
    expect(rows.map(r => r.entry_id)).toEqual(['e5', 'e1', 'e4', 'e2']);
  });
  it('compares rows cell by cell', () => {
    expect(equalCells(['a', 'b'], ['a', 'b'])).toBe(true);
    expect(equalCells(['a', 'b'], ['a', 'c'])).toBe(false);
    expect(equalCells(undefined, ['a'])).toBe(false);
  });
});

describe('clipboardGrid', () => {
  it('reads tab-separated text as rows', () => {
    expect(clipboardGrid(clipboard('ཆོས\tdharma\nལམ\tpath'))).toEqual([
      ['ཆོས', 'dharma'],
      ['ལམ', 'path']
    ]);
  });
  it('reads comma-separated text only when every row has the eight columns', () => {
    expect(clipboardGrid(clipboard('a,b,c,d,e,f,g,h'))).toEqual([['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']]);
    expect(clipboardGrid(clipboard('Hello, world'))).toBeNull();
    expect(clipboardGrid(clipboard('"Quoted" prose, with a comma'))).toBeNull();
  });
  it('leaves text with neither tabs nor commas to its cell', () => {
    expect(clipboardGrid(clipboard('emptiness'))).toBeNull();
  });
});

describe('blankRow', () => {
  it('starts a row with its own ID and eight empty cells', () => {
    const one = blankRow(),
      two = blankRow();
    expect(one.cells).toEqual(Array(8).fill(''));
    expect(one.entry_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(one.entry_id).not.toBe(two.entry_id);
  });
});
