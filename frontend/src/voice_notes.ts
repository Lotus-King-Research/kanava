import {accountDatabase} from './account';
import {ApiError, button, clientId, el, identity, operation, sessionEnded} from './client';
import {drawIcon} from './navigation_icons';
import {saveState} from './save_state';

/** A voice note's recording, as a note names it (note_contracts.VoiceClip): the server keeps the bytes, and the note
 * keeps their length and the waveform drawn while recording, so a thread shows the note before anyone plays it. */
export interface VoiceClip {
  ref: string;
  duration_ms: number;
  peaks: number[];
  media_type?: string;
}
/** A recording made here and not sent yet. */
export interface Recording {
  blob: Blob;
  duration_ms: number;
  peaks: number[];
}
export const MAX_VOICE_MS = 5 * 60 * 1000;
const PEAKS = 64;
/** Bars a waveform shows: two wide with two between, so it, the time played and the speed share the 302 px
 * conversation. */
const SHOWN = 32;

export const voiceSupported = () =>
  typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices?.getUserMedia;

/** m:ss, as a clock reads. */
export function clock(ms: number) {
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
/** The same length, as a screen reader says it. */
const spoken = (ms: number) => {
  const seconds = Math.max(1, Math.round(ms / 1000)),
    minutes = Math.floor(seconds / 60),
    rest = seconds % 60;
  return [
    minutes && `${minutes} minute${minutes === 1 ? '' : 's'}`,
    rest && `${rest} second${rest === 1 ? '' : 's'}`
  ]
    .filter(Boolean)
    .join(' ');
};

/** Sends a recording to the project's library; the note posted after it names the reference returned. */
export async function uploadVoice(projectId: string, blob: Blob) {
  await identity;
  let response: Response;
  try {
    response = await fetch(`/api/projects/${projectId}/voice`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Kanava-Client': clientId,
        'X-Operation-Id': operation()
      },
      body: blob
    });
  } catch (error) {
    saveState.reach(false);
    throw error;
  }
  saveState.reach(true);
  if (!response.ok) {
    const data = await response.json().catch(() => ({
      code: 'CONNECTION_ERROR',
      message: 'The recording could not be sent.'
    }));
    if (response.status === 401) sessionEnded();
    throw new ApiError(data.code, data.message, response.status, data.diagnostics);
  }
  return (await response.json()) as {voice_ref: string; media_type: string; bytes: number};
}
/** Where a voice note is listened to: the browser asks for it in parts as it plays. */
export const voiceSource = (projectId: string, noteId: string) =>
  `/api/projects/${encodeURIComponent(projectId)}/threads/${encodeURIComponent(noteId)}/voice`;

/** Records from the microphone, with its level as it goes, for at most five minutes. MP4 (AAC) where the browser
 * records it, which every browser plays back; WebM or Ogg Opus otherwise. */
export class VoiceRecorder {
  private recorder?: MediaRecorder;
  private stream?: MediaStream;
  private context?: AudioContext;
  private chunks: Blob[] = [];
  private levels: number[] = [];
  private started = 0;
  private timer = 0;
  private done?: Promise<void>;
  constructor(
    private tick: (level: number, elapsed: number) => void,
    private limit: () => void
  ) {}
  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {echoCancellation: true, noiseSuppression: true}
    });
    const type = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus'].find(value =>
      MediaRecorder.isTypeSupported(value)
    );
    this.recorder = new MediaRecorder(this.stream, {
      ...(type ? {mimeType: type} : {}),
      audioBitsPerSecond: 64000
    });
    this.recorder.ondataavailable = event => {
      if (event.data.size) this.chunks.push(event.data);
    };
    this.done = new Promise(resolve =>
      this.recorder!.addEventListener('stop', () => resolve(), {once: true})
    );
    const samples = new Float32Array(1024);
    let analyser: AnalyserNode | undefined;
    try {
      this.context = new AudioContext();
      analyser = this.context.createAnalyser();
      analyser.fftSize = samples.length;
      this.context.createMediaStreamSource(this.stream).connect(analyser);
    } catch {
      /* Without levels the recording still works; its waveform is flat. */
    }
    this.recorder.start(1000);
    this.started = performance.now();
    this.timer = window.setInterval(() => {
      let level = 0;
      if (analyser) {
        analyser.getFloatTimeDomainData(samples);
        let sum = 0;
        for (const value of samples) sum += value * value;
        level = Math.min(1, Math.sqrt(sum / samples.length) * 4);
      }
      this.levels.push(level);
      const elapsed = performance.now() - this.started;
      this.tick(level, elapsed);
      if (elapsed >= MAX_VOICE_MS) this.limit();
    }, 100);
  }
  /** Stops and gives the recording, or nothing when nothing was heard. */
  async stop(): Promise<Recording | null> {
    const duration = Math.min(MAX_VOICE_MS, Math.round(performance.now() - this.started));
    if (this.recorder?.state === 'recording') this.recorder.stop();
    await this.done;
    this.release();
    if (!this.chunks.length || duration < 500) return null;
    return {
      blob: new Blob(this.chunks, {type: this.recorder?.mimeType || 'audio/mp4'}),
      duration_ms: Math.max(1, duration),
      peaks: peaks(this.levels)
    };
  }
  cancel() {
    if (this.recorder?.state === 'recording') this.recorder.stop();
    this.chunks = [];
    this.release();
  }
  private release() {
    clearInterval(this.timer);
    this.stream?.getTracks().forEach(track => track.stop());
    void this.context?.close().catch(() => {});
  }
}
/** At most 64 bars, each the loudest moment of its share of the recording, scaled to the loudest of all. */
function peaks(levels: number[]) {
  const count = Math.min(PEAKS, levels.length);
  if (!count) return [];
  const bars = Array.from({length: count}, (_, index) =>
    Math.max(
      ...levels.slice(
        Math.floor((index * levels.length) / count),
        Math.floor(((index + 1) * levels.length) / count)
      ),
      0
    )
  );
  const top = Math.max(...bars) || 1;
  return bars.map(value => Math.round((100 * value) / top));
}
/** The bars a waveform shows, from however many peaks the note kept. */
function wave(values: number[]) {
  const root = el('div', 'voice-wave');
  root.setAttribute('aria-hidden', 'true');
  const shown = values.length
    ? Array.from({length: SHOWN}, (_, index) => values[Math.floor((index * values.length) / SHOWN)])
    : Array<number>(SHOWN).fill(0);
  for (const value of shown) {
    const bar = el('span', 'voice-bar');
    bar.style.blockSize = `${Math.max(12, value)}%`;
    root.append(bar);
  }
  return root;
}

/** The voice note playing now: starting another pauses it. */
let playing: HTMLAudioElement | null = null;
const speeds = [1, 1.5, 2];
let speed = 1;

/** A recording to listen to: play, its waveform (played bars in the accent, a click there moves to that moment), its
 * length or the time played, and while it plays, its speed. */
export function voicePlayer(
  clip: Pick<VoiceClip, 'duration_ms' | 'peaks'>,
  source: () => string,
  label = 'voice note'
) {
  const root = el('div', 'voice-clip'),
    play = button('', () => toggle(), 'voice-play'),
    bars = wave(clip.peaks),
    time = el('span', 'voice-time', clock(clip.duration_ms)),
    rate = button('', () => faster(), 'voice-speed');
  root.setAttribute('role', 'group');
  root.setAttribute('aria-label', `${label[0].toUpperCase()}${label.slice(1)}, ${spoken(clip.duration_ms)}`);
  rate.hidden = true;
  let audio: HTMLAudioElement | null = null;
  const show = () => {
    const on = !!audio && !audio.paused;
    play.replaceChildren(drawIcon(on ? 'pause' : 'play'));
    play.setAttribute('aria-label', `${on ? 'Pause' : 'Play'} ${label}, ${spoken(clip.duration_ms)}`);
    root.toggleAttribute('data-playing', on);
    const total = audio && Number.isFinite(audio.duration) ? audio.duration * 1000 : clip.duration_ms,
      at = audio ? audio.currentTime * 1000 : 0;
    time.textContent = audio && (on || at > 0) ? `${clock(at)} / ${clock(total)}` : clock(clip.duration_ms);
    const played = Math.round((Math.min(at, total) / total) * SHOWN);
    [...bars.children].forEach((bar, index) => bar.toggleAttribute('data-played', index < played));
    rate.hidden = !audio || at === 0;
    rate.textContent = `${speed}×`;
    rate.setAttribute('aria-label', `Playback speed ${speed} times`);
  };
  const load = () => {
    if (audio) return audio;
    audio = new Audio();
    audio.preload = 'none';
    audio.src = source();
    audio.playbackRate = speed;
    for (const event of ['play', 'pause', 'timeupdate', 'loadedmetadata'] as const)
      audio.addEventListener(event, show);
    audio.addEventListener('ended', () => {
      audio!.currentTime = 0;
      show();
    });
    audio.addEventListener('error', () => {
      time.textContent = 'Could not play';
      root.dataset.error = '';
    });
    return audio;
  };
  const toggle = async () => {
    const media = load();
    if (!media.paused) return media.pause();
    if (playing && playing !== media) playing.pause();
    playing = media;
    delete root.dataset.error;
    await media.play().catch(() => {
      time.textContent = 'Could not play';
    });
  };
  const faster = () => {
    speed = speeds[(speeds.indexOf(speed) + 1) % speeds.length];
    if (audio) audio.playbackRate = speed;
    show();
  };
  bars.addEventListener('click', event => {
    const box = bars.getBoundingClientRect(),
      media = load(),
      total = Number.isFinite(media.duration) ? media.duration : clip.duration_ms / 1000;
    media.currentTime = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * total;
    if (media.paused) void toggle();
  });
  play.addEventListener('keydown', event => {
    if (!audio || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
    event.preventDefault();
    audio.currentTime = Math.max(0, audio.currentTime + (event.key === 'ArrowLeft' ? -5 : 5));
  });
  root.append(play, bars, time, rate);
  show();
  return root;
}

/** The recording being written, kept on this device until it is sent or discarded: an unsent voice note survives a
 * reload like typed words do. It is not synced to other devices. */
const openDb = () =>
  new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(accountDatabase('kanava-voice-drafts'), 1);
    request.onupgradeneeded = () => request.result.createObjectStore('recordings');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
let database: Promise<IDBDatabase> | null = null;
async function store<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>) {
  database ??= openDb();
  const db = await database;
  return new Promise<T>((resolve, reject) => {
    const request = run(db.transaction('recordings', mode).objectStore('recordings'));
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
export const keepRecording = (key: string, recording: Recording) =>
  store('readwrite', recordings => recordings.put(recording, key)).then(
    () => true,
    () => false
  );
export const keptRecording = (key: string) =>
  store<Recording | undefined>('readonly', recordings => recordings.get(key)).catch(() => undefined);
export const dropRecording = (key: string) =>
  store('readwrite', recordings => recordings.delete(key)).catch(() => undefined);
/** Recordings whose note is now kept under another key go there. */
export async function moveRecordings(moved: (key: string) => string | null) {
  try {
    for (const key of await store('readonly', recordings => recordings.getAllKeys())) {
      const to = moved(String(key)),
        recording = to && (await keptRecording(String(key)));
      if (recording && (await keepRecording(to, recording))) await dropRecording(String(key));
    }
  } catch {
    /* A recording that could not be read stays where it was. */
  }
}
