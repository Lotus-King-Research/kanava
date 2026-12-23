import {el} from './client';
import {renderText} from './text';
import type {Mark} from './types';
import {type VoiceClip, voicePlayer, voiceSource} from './voice_notes';

export interface NoteBody {
  body: string;
  body_marks?: Mark[];
  package_id?: string;
  assets?: {path: string; media_type: string}[];
  /** A voice note's recording; its body is then the line written with it, or nothing. */
  voice?: VoiceClip;
  project_id?: string;
  annotation_id?: string;
}

export function renderNoteBody(note: NoteBody, className = 'thread-prose') {
  const root = el('div'),
    body = el('div', className);
  body.dataset.noteField = 'body';
  renderText(body, note.body, note.body_marks ?? []);
  if (note.voice && note.project_id && note.annotation_id) {
    const {project_id, annotation_id} = note;
    root.append(voicePlayer(note.voice, () => voiceSource(project_id, annotation_id)));
    body.hidden = !note.body.trim();
  }
  root.append(body);
  if (note.package_id)
    for (const asset of note.assets ?? []) {
      const url = `/api/completed-packages/${encodeURIComponent(note.package_id)}/files/${asset.path.split('/').map(encodeURIComponent).join('/')}`;
      const details = el('details', 'note-evidence');
      details.append(el('summary', '', asset.path));
      const link = el('a', '', 'Open retained evidence');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener';
      details.append(link);
      if (['image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(asset.media_type)) {
        const image = el('img');
        image.src = url;
        image.alt = asset.path;
        image.loading = 'lazy';
        details.append(image);
      }
      root.append(details);
    }
  return root;
}
