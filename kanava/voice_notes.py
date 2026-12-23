"""Voice notes: a recording a person leaves on a note for other people to listen to.

The recording is stored once by its SHA-256 like every other artifact and named by the note
(`voice`), which keeps it through every edit of the note's text. Nothing transcribes it, so no model
reads it: a voice note never goes to the translator, and model contexts and publications see only
the words written beside it.
"""

from __future__ import annotations

import re

from .errors import KanavaError, fail

MAX_VOICE_BYTES = 16 * 1024 * 1024
# Browsers record MP4 (Safari, Chrome) or WebM (Chrome, Firefox); Ogg comes from agents or older Firefox.
VOICE_TYPES = {'audio/mp4': 'm4a', 'audio/webm': 'webm', 'audio/ogg': 'ogg'}
_RANGE = re.compile(r'bytes=(\d*)-(\d*)')


def sniff(data: bytes) -> str | None:
    """The recording's container, read from its first bytes rather than from what the sender says it is."""
    if len(data) >= 12 and data[4:8] == b'ftyp':
        return 'audio/mp4'
    if data.startswith(b'\x1a\x45\xdf\xa3'):
        return 'audio/webm'
    if data.startswith(b'OggS'):
        return 'audio/ogg'
    return None


def checked(data: bytes) -> str:
    if not data:
        fail('SCHEMA_INVALID', 'The recording is empty. Record again.')
    if len(data) > MAX_VOICE_BYTES:
        fail('VOICE_TOO_LARGE', 'A voice note can be at most 16 MB. Record a shorter one.')
    if (media := sniff(data)) is None:
        raise KanavaError(
            'VOICE_FORMAT', 'Kanava keeps voice notes recorded as MP4 (AAC), WebM or Ogg audio.'
        )
    return media


def byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one range a player asks for (Safari always asks), as first and last byte; None for all of it."""
    if not header:
        return None
    match = _RANGE.fullmatch(header.strip())
    if not match or not (match[1] or match[2]):
        return None
    if match[1]:
        first = int(match[1])
        last = min(int(match[2]), size - 1) if match[2] else size - 1
    else:
        first, last = max(0, size - int(match[2])), size - 1
    if first >= size or first > last:
        fail('RANGE_NOT_SATISFIABLE', 'The recording is shorter than the part asked for.')
    return first, last
