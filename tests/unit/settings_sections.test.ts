import {describe, expect, it} from 'vitest';
import {
  isSettingsSection,
  projectParts,
  settingsGroups,
  settingsSections
} from '../../frontend/src/settings_sections';

describe('settings sections', () => {
  it('knows each section by its key', () => {
    expect(isSettingsSection('connections')).toBe(true);
    expect(isSettingsSection('shortcuts')).toBe(true);
    expect(isSettingsSection('everything')).toBe(false);
    expect(isSettingsSection('')).toBe(false);
    expect(isSettingsSection(undefined)).toBe(false);
  });
  it('lists each section once, in its group’s order', () => {
    const keys = settingsSections.map(([key]) => key);
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys).toEqual(settingsGroups.flatMap(group => group.sections.map(([key]) => key)));
  });
  it('shows a project’s own parts only in the Project group', () => {
    const project = settingsGroups.find(group => group.group === 'project')?.sections.map(([key]) => key);
    expect(Object.keys(projectParts)).toEqual(project);
  });
});
