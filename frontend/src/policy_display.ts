import {el} from './client';
import {renderText} from './text';
import type {Policy} from './types';
export const policyLabels: Record<string, string> = {
  name: 'Collection name',
  active: 'Active',
  translation: 'Translation instructions',
  terminology: 'Terminology conventions',
  style: 'Style and voice',
  context: 'Usage context',
  headword: 'Tibetan term',
  preferred: 'Preferred translation',
  language: 'Target language',
  aliases: 'Aliases',
  allowed: 'Allowed renderings',
  discouraged: 'Discouraged renderings',
  definition: 'Definition',
  rationale: 'Rationale',
  references: 'References',
  phonetic: 'Phonetic exception',
  mandatory: 'Mandatory rendering',
  title: 'Reference title',
  author: 'Author',
  url: 'Reference URL',
  locator: 'Location',
  passage: 'Referenced passage'
};
export function policyValue(root: HTMLElement, value: unknown, field = '') {
  if (value === null || value === undefined) {
    root.append(el('div', 'muted', 'Removed'));
    return;
  }
  if (
    typeof value === 'object' &&
    'text' in value &&
    'marks' in value &&
    typeof value.text === 'string' &&
    Array.isArray(value.marks)
  ) {
    const prose = el('div', 'policy-prose');
    renderText(prose, value.text, value.marks);
    root.append(prose);
    return;
  }
  if (Array.isArray(value)) {
    if (!value.length) root.append(el('div', 'muted', 'None'));
    for (const item of value) {
      const group = el('div', 'policy-value-group');
      policyValue(group, item, field);
      root.append(group);
    }
    return;
  }
  if (typeof value === 'object') {
    for (const [key, item] of Object.entries(value)) {
      if (
        ['entry_id', 'prose_marks', 'passage_marks'].includes(key) ||
        item === '' ||
        (Array.isArray(item) && !item.length)
      )
        continue;
      root.append(el('p', 'caption', policyLabels[key] ?? key));
      policyValue(root, item, key);
    }
    return;
  }
  root.append(
    el(
      'div',
      'policy-prose' + (field === 'headword' ? ' tibetan' : ''),
      typeof value === 'boolean' ? (value ? 'Yes' : 'No') : String(value) || 'Empty'
    )
  );
}
export function policyConflictLabel(path: string[], policy: Policy) {
  if (path[0] === 'guidelines')
    return path[1] === 'context' ? 'Project context' : (policyLabels[path[1]] ?? path[1]);
  if (path[0] === 'entries') {
    const index = policy.entries.findIndex(e => e.entry_id === path[1]);
    return `Term ${index >= 0 ? index + 1 : 'change'} · ${path[2] ? (policyLabels[path[2]] ?? path[2]) : 'Whole entry'}`;
  }
  return policyLabels[path[0]] ?? path[0];
}
