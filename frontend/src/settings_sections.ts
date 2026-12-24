import type {ProjectSection} from './management';

/** Every setting, in one place, grouped by whom it applies to: one project, every project in this library, or you. The
 * AI models and the sign-ins they run on are your account's, whichever library is open. */
export type SettingsSection =
  | 'general'
  | 'access'
  | 'processing'
  | 'sources'
  | 'editions'
  | 'models'
  | 'connections'
  | 'dictionaries'
  | 'backups'
  | 'appearance'
  | 'workspace'
  | 'agents'
  | 'shortcuts';
export type SettingsGroup = 'project' | 'library' | 'ai' | 'personal';
export const settingsGroups: {group: SettingsGroup; title: string; sections: [SettingsSection, string][]}[] =
  [
    {
      group: 'project',
      title: 'Project',
      sections: [
        ['general', 'General'],
        ['access', 'Access'],
        ['processing', 'Processing'],
        ['sources', 'Sources'],
        ['editions', 'Editions']
      ]
    },
    {
      group: 'library',
      title: 'Library',
      sections: [
        ['dictionaries', 'Dictionaries'],
        ['backups', 'Backups']
      ]
    },
    {
      group: 'ai',
      title: 'AI models',
      sections: [
        ['models', 'Models'],
        ['connections', 'Connections']
      ]
    },
    {
      group: 'personal',
      title: 'Personal',
      sections: [
        ['appearance', 'Appearance'],
        ['workspace', 'Workspace'],
        ['agents', 'Agent access'],
        ['shortcuts', 'Keyboard shortcuts']
      ]
    }
  ];
export const settingsSections = settingsGroups.flatMap(group => group.sections);
export const isSettingsSection = (value: string | undefined): value is SettingsSection =>
  !!value && settingsSections.some(([key]) => key === value);
/** Project settings' sections each show one or more of the project settings' own parts. */
export const projectParts: Partial<Record<SettingsSection, ProjectSection[]>> = {
  general: ['project', 'archive'],
  access: ['access'],
  processing: ['processing'],
  sources: ['sources'],
  editions: ['editions']
};
