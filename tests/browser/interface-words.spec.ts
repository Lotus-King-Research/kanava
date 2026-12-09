import {test, expect} from '@playwright/test';
import {readFileSync, readdirSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

// What people read uses the naming table's words (docs/PRODUCT.md, "One name for one thing"; #422). This reads every
// string in the interface's source, so a retired word fails here before anyone reads it. Search aliases keep old words
// on purpose, so someone typing one still arrives; API identifiers keep their names and are not prose.
const source = fileURLToPath(new URL('../../frontend/src/', import.meta.url));
const RETIRED =
  /\b(mappings?|relationships?|segments?|segmentation|threads?|polic(?:y|ies)|annotations?|posts?|posted|posting|comments?)\b|unresolved checks|ready for review/i;
// Editorial comment is a note kind; "Ready for review" is kept for agents' reports, which the interface does not write.
const KEPT = /editorial comments?/gi;
const LITERAL = /'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`/g;

/** A string people read: words with a space between them, not a class list, selector, path or identifier. */
function prose(text: string) {
  if (!/[A-Za-z]{2,} +[A-Za-z]/.test(text)) return false;
  if (/^[\w\- .:#[\]="'>*,()]+$/.test(text) && !/[A-Z]|[.!?…]$/.test(text) && text.includes('-'))
    return false;
  return !/^[/.#[]/.test(text);
}
/** The retired words in one line of source, outside comments and search aliases. */
function retired(line: string): string[] {
  if (/^\s*(\/\/|\*|\/\*)/.test(line)) return [];
  const found: string[] = [];
  for (const match of line.replace(/aliases: *\[[^\]]*\]/g, '').matchAll(LITERAL)) {
    const text = (match[1] ?? match[2] ?? match[3]).replace(/\$\{[^}]*\}/g, ' ');
    if (prose(text) && RETIRED.test(text.replace(KEPT, ''))) found.push(text);
  }
  return found;
}

test('#422: no interface string uses a retired word', () => {
  // The check finds what it is for: the strings the review found.
  for (const line of [
    `input('', 'Search posts and comments…')`,
    `setAttribute('aria-label', 'Show open threads')`,
    `{awaiting_human_review: 'ready for review'}`,
    `el('p', 'muted', 'Adoption clears the draft mapping and queues a new suggestion.')`
  ])
    expect(retired(line), line).not.toEqual([]);
  for (const line of [
    `aliases: ['Relationships', 'Mapping']`,
    `el('p', '', 'Notes: editorial comments and research references.')`,
    `el('div', 'conv-thread')`
  ])
    expect(retired(line), line).toEqual([]);
  const found: string[] = [];
  for (const file of readdirSync(source)
    .filter(name => name.endsWith('.ts'))
    .sort())
    readFileSync(join(source, file), 'utf8')
      .split('\n')
      .forEach((line, index) => {
        for (const text of retired(line))
          found.push(`frontend/src/${file}:${index + 1}: ${text.slice(0, 100)}`);
      });
  expect(found).toEqual([]);
});
