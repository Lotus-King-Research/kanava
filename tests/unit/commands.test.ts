import {afterEach, describe, expect, it, vi} from 'vitest';

// Chords need no elements; client.ts is for the registry's error reports alone.
vi.mock('../../frontend/src/client', () => ({}));

// commands.ts reads the platform once, as it loads, so each platform gets its own copy of the module.
const on = async (platform: string) => {
  vi.stubGlobal('navigator', {platform});
  vi.resetModules();
  return import('../../frontend/src/commands');
};
const press = (event: Partial<KeyboardEvent>) =>
  ({
    key: '',
    code: '',
    metaKey: false,
    ctrlKey: false,
    altKey: false,
    shiftKey: false,
    ...event
  }) as KeyboardEvent;

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('on a Mac', () => {
  it('writes chords with the Mac symbols', async () => {
    const {display} = await on('MacIntel');
    expect(display({key: 'k', mod: true})).toBe('⌘K');
    expect(display({key: 'ArrowDown', mod: true, alt: true})).toBe('⌘⌥↓');
    expect(display({key: 'z', mod: true, shift: true})).toBe('⌘⇧Z');
    expect(display({key: 'Minus', mod: true})).toBe('⌘−');
    expect(display({key: 'F6'})).toBe('F6');
  });
  it('names the ⌘ key Meta for assistive technology', async () => {
    const {aria} = await on('MacIntel');
    expect(aria({key: 'k', mod: true})).toBe('Meta+K');
    expect(aria({key: 'Minus', mod: true})).toBe('Meta+-');
    expect(aria({key: 'Escape'})).toBe('Escape');
  });
  it('takes ⌘ alone as the modifier, since Ctrl+F, Ctrl+P and Ctrl+K move the caret', async () => {
    const {matches} = await on('MacIntel');
    const find = {key: 'k', mod: true};
    expect(matches(press({key: 'k', metaKey: true}), find)).toBe(true);
    expect(matches(press({key: 'k', ctrlKey: true}), find)).toBe(false);
    expect(matches(press({key: 'k', metaKey: true, ctrlKey: true}), find)).toBe(false);
  });
  it('takes either ⌘ or Ctrl with ⌥, and the key where ⌥ changes the character', async () => {
    const {matches} = await on('MacIntel');
    const chord = {key: 'p', mod: true, alt: true};
    expect(matches(press({key: 'π', code: 'KeyP', metaKey: true, altKey: true}), chord)).toBe(true);
    expect(matches(press({key: 'π', code: 'KeyP', ctrlKey: true, altKey: true}), chord)).toBe(true);
    expect(matches(press({key: 'p', code: 'KeyP', metaKey: true}), chord)).toBe(false);
  });
});

describe('elsewhere', () => {
  it('writes chords with the key names joined by +', async () => {
    const {display} = await on('Win32');
    expect(display({key: 'k', mod: true})).toBe('Ctrl+K');
    expect(display({key: 'ArrowDown', mod: true, alt: true})).toBe('Ctrl+Alt+↓');
    expect(display({key: 'Enter', shift: true})).toBe('Shift+↵');
  });
  it('names the modifier Control, and offers both modifiers with Alt', async () => {
    const {aria} = await on('Win32');
    expect(aria({key: 'k', mod: true})).toBe('Control+K');
    expect(aria({key: 'ArrowDown', mod: true, alt: true})).toBe('Control+Alt+ArrowDown Meta+Alt+ArrowDown');
  });
  it('takes Ctrl alone as the modifier', async () => {
    const {matches} = await on('Win32');
    const find = {key: 'k', mod: true};
    expect(matches(press({key: 'k', ctrlKey: true}), find)).toBe(true);
    expect(matches(press({key: 'K', ctrlKey: true}), find)).toBe(true);
    expect(matches(press({key: 'k', metaKey: true}), find)).toBe(false);
    expect(matches(press({key: 'k', ctrlKey: true, metaKey: true}), find)).toBe(false);
  });
});

describe('matches', () => {
  it('needs exactly the chord’s Shift and Alt', async () => {
    const {matches} = await on('Win32');
    expect(matches(press({key: 'K', ctrlKey: true, shiftKey: true}), {key: 'k', mod: true})).toBe(false);
    expect(
      matches(press({key: 'Z', ctrlKey: true, shiftKey: true}), {key: 'z', mod: true, shift: true})
    ).toBe(true);
    expect(matches(press({key: 'k', ctrlKey: true, altKey: true}), {key: 'k', mod: true})).toBe(false);
  });
  it('takes no modifier for a chord without one', async () => {
    const {matches} = await on('Win32');
    expect(matches(press({key: 'Escape'}), {key: 'Escape'})).toBe(true);
    expect(matches(press({key: 'Escape', ctrlKey: true}), {key: 'Escape'})).toBe(false);
  });
  it('finds a punctuation key by its place or by its character, whatever the layout', async () => {
    const {matches} = await on('Win32');
    const smaller = {key: 'Minus', mod: true},
      actual = {key: 'Digit0', mod: true};
    expect(matches(press({key: '-', code: 'Minus', ctrlKey: true}), smaller)).toBe(true);
    expect(matches(press({key: '-', code: 'Slash', ctrlKey: true}), smaller)).toBe(true);
    expect(matches(press({key: 'ß', code: 'Minus', ctrlKey: true}), smaller)).toBe(true);
    expect(matches(press({key: '+', code: 'Equal', ctrlKey: true}), smaller)).toBe(false);
    expect(matches(press({key: 'à', code: 'Digit0', ctrlKey: true}), actual)).toBe(true);
  });
});
