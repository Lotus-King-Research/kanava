import type {Workbench} from '../main';
import {PolicyPane, type PolicyHost} from '../policies';
import {GlossaryPane} from '../glossary_pane';
import {api, el} from '../client';

// Glossary and Guidelines, the edition's instructions. Their code loads when either first opens (#438).
export async function policyPlace(this: Workbench, container: HTMLElement, name: 'glossary' | 'guidelines') {
  if (!this.project || !this.edition) return;
  const root = el('div', 'policy-pane');
  container.replaceChildren(root);
  if (name === 'glossary') {
    this.glossaryPane = new GlossaryPane(
      root,
      this.project.project.project_id,
      this.edition,
      this.appearance.libraryId,
      {
        table: (id, entry) => this.openGlossaryTable(id, entry),
        settings: (node, host) => mountPolicy.call(this, node, 'glossary', host),
        dictionaries: () => this.openSettings('dictionaries').then(() => {}),
        shared: !!this.project.shared_by
      }
    );
    await this.glossaryPane.mount();
    return;
  }
  if (this.project.shared_by) {
    const {effective} = await api<{
      effective: {
        collections: {policy_id: string; name: string}[];
        guidelines: {collection_id: string; sections: Record<string, string>}[];
      };
    }>(`/editions/${this.edition.translation_edition_id}/policy-context?summary=true`);
    for (const guide of effective.guidelines) {
      const section = el('section', 'settings-section');
      section.append(
        el(
          'h3',
          'settings-heading',
          effective.collections.find(item => item.policy_id === guide.collection_id)?.name ?? 'Guidelines'
        )
      );
      for (const [label, text] of Object.entries(guide.sections)) {
        section.append(el('h4', '', label[0].toUpperCase() + label.slice(1)), el('p', 'thread-prose', text));
      }
      root.append(section);
    }
    if (!effective.guidelines.length) root.append(el('p', 'muted', 'No guidelines apply to this edition.'));
  } else await mountPolicy.call(this, root, name);
}
/** Guidelines' collection editor, or the Glossary's Collection settings when `host` is the Glossary. Undo moves between
 * them with the collection it changes. */
async function mountPolicy(this: Workbench, root: HTMLElement, mode: string, host?: PolicyHost) {
  const pane = new PolicyPane(
    root,
    mode,
    this.project!.project.project_id,
    this.edition!,
    this.appearance.libraryId,
    async (mode, policyId) => {
      await this.openPanel(mode);
      if (mode === 'glossary') await this.glossaryPane?.showSettings(policyId);
    },
    async impact => {
      await this.flush();
      if (this.project?.project.project_id !== impact.project_id) await this.openProject(impact.project_id);
      await this.navigateProjectMatch({
        project_id: impact.project_id,
        kind: 'source',
        side: 'source',
        doc_key: '',
        record_id: '',
        record_ref: '',
        text_sha256: impact.source_sha256,
        text_version_id: impact.text_version_id,
        source_edition_id: impact.source_edition_id,
        translation_edition_id: impact.translation_edition_id,
        segment_id: impact.segment_id,
        start: impact.occurrences[0]?.start ?? 0,
        end: impact.occurrences[0]?.end ?? Array.from(impact.source_text).length,
        matched_text: impact.occurrences[0]?.term ?? impact.source_text,
        preview: '',
        preview_start: 0
      });
      // A policy's effect on a passage shows as findings, in Review.
      await this.openInspector('review');
    },
    host
  );
  // Guidelines shows where its draft stands in the place's save line, as Edit source does.
  if (!host && this.fullscreen?.name === 'guidelines' && this.fullscreen.save) {
    const slot = this.fullscreen.save;
    pane.placeStatus(slot);
    this.fullscreen.save = undefined;
  }
  await pane.mount();
  return pane;
}
