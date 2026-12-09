import {recoveryStorage} from './account';
import {
  api,
  ApiError,
  button,
  clientId,
  dialog,
  el,
  field,
  input,
  notify,
  report,
  select,
  retryRead
} from './client';
import {count} from './labels';
import {iconButton} from './navigation_icons';
import {applyTheme, resolveTheme, themeLabels} from './theme';
import type {Parameter, Preferences, Settings, Values} from './types';

/** `house` is a person's own publication typography, for every project; `publication` is one project's exceptions to it. */
type Layer = 'global' | 'project' | 'editor' | 'reader' | 'house' | 'publication';
type View = 'editor' | 'reader' | 'publication';
type LayerData = Settings<Preferences> & {scope: string; layer: Layer; record_ref: string | null};
type Preset = {
  preset_id: string;
  project_id: string | null;
  name: string;
  purpose: 'all' | View;
  preferences: Preferences;
  archived: boolean;
  entity_version: number;
};
type Context = {
  library_id: string;
  project_id: string | null;
  view: View;
  layers: Partial<Record<Layer, LayerData>>;
  presets: Preset[];
};
/** The passage the preview shows. */
type Sample = {label: string; source: string; target: string; phonetic: string};
const names: Record<Layer | 'default', string> = {
  global: 'Global',
  project: 'This project',
  editor: 'Translate',
  reader: 'Read',
  house: 'All my publications',
  publication: 'This project only',
  default: 'Default'
};
/** The layers a library keeps for its own person, whichever project is open: saved without a project. */
const personal: Layer[] = ['global', 'house'];
/** What a preset is for. */
const purposes: Record<string, string> = {
  all: 'All views',
  editor: 'Translate',
  reader: 'Read',
  publication: 'Publication'
};
/** The groups open in a panel nobody has arranged yet: the first two passes of the work, sizes and line spacing. */
const openAtFirst = ['Text size', 'Line spacing'];
const groupsKey = 'kanava-appearance-groups';

export class Appearance {
  parameters: Parameter[] = [];
  values: Values = {};
  private version = 0;
  private saved: Preferences = {schema_version: 1, values: {}};
  private timer?: number;
  private saveFlight: Promise<void> | null = null;
  private dirty = false;
  private touched = new Set<string>();
  private conflict = false;
  private context!: Context;
  private editing: Layer = 'global';
  private sequence = 0;
  private panelNode: HTMLElement | null = null;
  private statusNode = el('p', 'muted');
  private message = 'Saved';
  private preview = el('div');
  private selectedPreset = '';
  private bookmark: Range | null = null;
  private backward = false;
  private scrollRevision = 0;
  private sampleText: Sample | undefined;
  /** Inherited layers with a change waiting to save, each with its timer (0 once a save failed). */
  private layerWrites = new Map<Layer, number>();
  private layerFlight: Promise<void> | null = null;
  /** Each inherited layer's count of changes made here, so a save knows whether one came while it was under way. */
  private layerEdits = new Map<Layer, number>();
  /** Settings › Appearance offers Publish's typography from here; Publish itself edits it. */
  private publishLink: (() => unknown) | undefined;
  /** Publish's preview follows a publication's typography as it is set here, before it is saved. */
  private watchers = new Set<(values: Values) => void>();
  /** Each drawn control's way of showing the value now in effect. */
  private rows = new Map<string, (value: string | number) => void>();
  /** Publish's line about the settings this project keeps for itself. */
  private notice: HTMLElement | null = null;
  /** Whether a publication's typography is being edited: a person's own, or this project's exceptions to it. */
  get publishing() {
    return this.editing === 'house' || this.editing === 'publication';
  }
  get libraryId() {
    return this.context.library_id;
  }
  get projectId() {
    return this.context?.project_id ?? null;
  }
  get pending() {
    return this.dirty || this.layerWrites.size > 0 || !!this.layerFlight;
  }
  static readInitial() {
    return Promise.all([
      retryRead<{parameters: Parameter[]}>('/appearance/registry'),
      retryRead<Context>('/appearance/context')
    ]);
  }
  load([registry, context]: Awaited<ReturnType<typeof Appearance.readInitial>>) {
    this.parameters = registry.parameters;
    this.install(context);
    this.recoverInherited();
    this.apply();
    document.addEventListener('selectionchange', () => {
      const selection = getSelection();
      const node = (
        selection?.anchorNode instanceof HTMLElement
          ? selection.anchorNode
          : selection?.anchorNode?.parentElement
      )?.closest('[data-side]');
      if (node && selection?.rangeCount) {
        this.bookmark = selection.getRangeAt(0).cloneRange();
        this.backward =
          !selection.isCollapsed &&
          selection.anchorNode === this.bookmark.endContainer &&
          selection.anchorOffset === this.bookmark.endOffset;
      }
    });
    for (const type of ['wheel', 'touchmove'])
      document.addEventListener(
        type,
        () => {
          this.scrollRevision++;
        },
        {passive: true}
      );
    document.addEventListener('keydown', event => {
      if (['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown'].includes(event.key))
        this.scrollRevision++;
    });
  }
  static readContext(projectId: string | null, view: View) {
    return retryRead<Context>(
      '/appearance/context?' + new URLSearchParams({...(projectId ? {project_id: projectId} : {}), view})
    );
  }
  prepareContext(projectId: string, view: View) {
    if (this.pending || this.saveFlight) return;
    const context = this.context,
      version = this.version;
    const revisions = () =>
      Object.values(context.layers)
        .map(layer => layer.version)
        .join(',');
    const before = revisions(),
      read = Appearance.readContext(projectId, view);
    void read.catch(() => {});
    return () =>
      this.context === context && this.version === version && revisions() === before ? read : undefined;
  }
  async setContext(projectId: string | null, view: View, prefetched?: Promise<Context>) {
    const sequence = ++this.sequence;
    const read = this.pending || this.saveFlight ? undefined : prefetched;
    await this.save().catch(report);
    const context = await (read ?? Appearance.readContext(projectId, view));
    if (sequence !== this.sequence) return;
    this.install(context);
    this.recoverInherited();
    this.apply();
    if (this.panelNode?.isConnected) this.panel(this.panelNode);
  }
  private install(context: Context) {
    this.context = context;
    const remembered = recoveryStorage.getItem(this.scopeKey()) as Layer | null;
    if (remembered && context.layers[remembered]) this.editing = remembered;
    if (!context.layers[this.editing]) this.editing = 'global';
    const layer = context.layers[this.editing]!;
    this.version = layer.version;
    this.saved = layer.data;
    this.values = {...layer.data.values};
    this.dirty = false;
    this.touched.clear();
    this.conflict = false;
    this.message = 'Saved';
    const raw = recoveryStorage.getItem(this.cacheKey()) ?? this.takeShared(this.editing);
    if (raw) {
      try {
        const pending = JSON.parse(raw) as {version: number; data: Preferences; touched: string[]};
        if (!pending.data?.values || typeof pending.data.values !== 'object')
          throw new Error('Invalid saved appearance values.');
        // Values of controls the registry has since retired are set aside, as the server does.
        const retired = Object.fromEntries(
          Object.entries(pending.data.values).filter(([key]) => !this.parameters.some(p => p.key === key))
        );
        pending.data = {
          ...pending.data,
          values: Object.fromEntries(
            Object.entries(pending.data.values).filter(([key]) => !(key in retired))
          ),
          retired_values: {...pending.data.retired_values, ...retired}
        };
        pending.touched = (pending.touched ?? []).filter(key => !(key in retired));
        if (!Object.entries(pending.data.values).every(([key, value]) => this.valid(key, value)))
          throw new Error('Invalid saved appearance values.');
        this.values = {...pending.data.values};
        this.saved = pending.data;
        this.touched = new Set(pending.touched);
        this.dirty = true;
        this.conflict = pending.version !== layer.version;
        this.message = this.conflict
          ? 'Recovered local changes conflict with saved settings. Compare before applying.'
          : 'Recovered local appearance changes.';
        if (!this.conflict) this.schedule();
      } catch {
        this.message = 'A local recovery copy could not be applied. It remains in browser storage.';
      }
    }
  }
  /** Publish's typography, judged in Publish's own preview. It is the person's own, kept for every project, unless they
   * chose to set this project's alone, which the project remembers. */
  async publicationPanel(container: HTMLElement) {
    await this.save();
    if (!this.publishing) recoveryStorage.setItem(this.viewScopeKey(), this.editing);
    this.editing =
      recoveryStorage.getItem(this.publishScopeKey()) === 'publication' ? 'publication' : 'house';
    recoveryStorage.setItem(this.scopeKey(), this.editing);
    this.install(this.context);
    this.recoverInherited(false);
    this.apply();
    this.panel(container);
  }
  /** Publish's preview is told the publication typography whenever it may have changed, saved or not. */
  watchPublication(listener: (values: Values) => void) {
    this.watchers.add(listener);
    return () => {
      this.watchers.delete(listener);
    };
  }
  /** A publication's typography as it stands here: the person's own over the project's appearance, then the project's exceptions. */
  publicationValues() {
    return this.resolved('publication').values;
  }
  private tell() {
    if (!this.watchers.size || !this.context?.project_id) return;
    const values = this.publicationValues();
    for (const listener of this.watchers) listener(values);
  }
  /** Settings › Appearance: Global, the project and each view. Publication typography is in Publish, which this links to. */
  async viewPanel(container: HTMLElement, sample?: Sample, publish?: () => unknown) {
    if (this.publishing) {
      await this.save();
      const previous = recoveryStorage.getItem(this.viewScopeKey()) as Layer | null,
        view = this.context.view as Layer;
      const screen = (layer: Layer | null): layer is Layer =>
        !!layer && layer !== 'house' && layer !== 'publication' && !!this.context.layers[layer];
      this.editing = screen(previous) ? previous : screen(view) ? view : 'global';
      recoveryStorage.setItem(this.scopeKey(), this.editing);
      this.install(this.context);
      this.recoverInherited(false);
      this.apply();
    }
    this.publishLink = publish;
    this.panel(container, sample);
  }
  private valid(key: string, value: string | number) {
    const p = this.parameters.find(p => p.key === key);
    if (!p) return false;
    return p.type === 'number'
      ? typeof value === 'number' && Number.isFinite(value) && value >= p.minimum && value <= p.maximum
      : p.type === 'select'
        ? p.options!.includes(String(value))
        : typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value);
  }
  private scopeKey() {
    return `kanava-appearance-scope:${this.context.library_id}:${this.context.project_id ?? 'global'}`;
  }
  /** The layer Settings edited last, kept while Publish edits a publication's. */
  private viewScopeKey() {
    return `${this.scopeKey()}:view`;
  }
  /** Whose typography Publish edited last in this project: the person's own, or the project's alone. */
  private publishScopeKey() {
    return `${this.scopeKey()}:publish`;
  }
  /** The name the versions before #285 kept a layer's unsaved changes under, one for every window. */
  private sharedKey(layer: Layer) {
    return `kanava-appearance:${this.context.library_id}:${this.context.layers[layer]!.scope}`;
  }
  /** This window's unsaved changes to the layer it edits, which no other window reads, takes up or removes (#285). */
  private cacheKey() {
    return `${this.sharedKey(this.editing)}:${clientId}`;
  }
  /** A copy of the layer's unsaved changes under the shared name, moved to this window's own: one kept before windows had
   * their own, or this window's. A copy that names another window is that window's, and stays. Removed only once this
   * window's copy is written, so a full store leaves it where it was. */
  private takeShared(layer: Layer) {
    try {
      const shared = this.sharedKey(layer),
        raw = recoveryStorage.getItem(shared);
      if (!raw) return null;
      const client = (JSON.parse(raw) as {client?: unknown} | null)?.client;
      if (client !== undefined && client !== clientId) return null;
      recoveryStorage.setItem(`${shared}:${clientId}`, raw);
      recoveryStorage.removeItem(shared);
      return raw;
    } catch {
      return null;
    }
  }
  /** This window's changes to a layer this view inherits that have not saved yet: for each control, the value it replaced
   * and the value set, kept apart from the edited layer's copy and from other windows' (#221). */
  private inheritedKey(layer: Layer) {
    return `kanava-appearance-inherited:${this.context.library_id}:${this.context.layers[layer]!.scope}:${clientId}`;
  }
  private inherited(layer: Layer): Record<string, [Values[string] | null, Values[string]]> {
    try {
      return JSON.parse(recoveryStorage.getItem(this.inheritedKey(layer)) ?? '{}') ?? {};
    } catch {
      return {};
    }
  }
  private keepInherited(layer: Layer, changes: Record<string, [Values[string] | null, Values[string]]>) {
    try {
      if (Object.keys(changes).length)
        recoveryStorage.setItem(this.inheritedKey(layer), JSON.stringify(changes));
      else recoveryStorage.removeItem(this.inheritedKey(layer));
    } catch {
      this.message =
        'Browser recovery storage is unavailable. Keep this window open until settings are saved.';
    }
  }
  /** After a load, or when another layer is edited, this window's unsaved changes to the layers this view now inherits are
   * applied again where the library still holds the value each replaced, and saved; one changed elsewhere since is named
   * instead. A layer edited directly keeps them until it is inherited again. `fresh` is a load: a change the library already
   * holds is done. Otherwise the layers may hold this window's changes still saving, which keep their copy until saved. */
  private recoverInherited(fresh = true) {
    const elsewhere: string[] = [];
    for (const layer of Object.keys(this.context.layers) as Layer[]) {
      if (layer === this.editing) continue;
      const target = this.context.layers[layer]!,
        changes = this.inherited(layer);
      let queued = false;
      this.adoptInherited(layer, changes);
      for (const [key, [before, after]] of Object.entries(changes)) {
        const now = target.data.values[key] ?? null;
        if (!this.valid(key, after)) delete changes[key];
        else if (now === after) {
          if (fresh) delete changes[key];
        } else if (now !== before) {
          delete changes[key];
          elsewhere.push(this.parameters.find(p => p.key === key)?.name ?? key);
        } else {
          target.data = {...target.data, values: {...target.data.values, [key]: after}};
          queued = true;
        }
      }
      this.keepInherited(layer, changes);
      if (queued) {
        this.edited(layer);
        this.queueLayer(layer);
      }
    }
    if (elsewhere.length)
      notify(
        `Changed in another window, so unsaved changes here were not recovered: ${elsewhere.join(', ')}.`,
        true
      );
  }
  /** Unsaved changes kept in a layer's own copy, taken up into this window's changes to it once the layer is inherited, while
   * the library still holds the version they were made on: this window's draft from editing the layer itself, and a copy
   * the versions before #221 kept under the layer's shared name. Otherwise, or when this window's copy cannot be written,
   * they stay there for the layer's own comparison when it is edited. So does a copy that clears an override, which this
   * window's changes cannot hold, and a copy that names another window: it is that window's to recover. This window's
   * draft is newer than its changes to the layer from before it edited it; a copy from before #221 is older (#285). */
  private adoptInherited(layer: Layer, changes: Record<string, [Values[string] | null, Values[string]]>) {
    const target = this.context.layers[layer]!,
      shared = this.sharedKey(layer);
    for (const name of [`${shared}:${clientId}`, shared]) {
      try {
        const kept = JSON.parse(recoveryStorage.getItem(name) ?? 'null') as {
          version?: number;
          data?: Preferences;
          touched?: string[];
          client?: string;
        } | null;
        if (
          !kept?.data?.values ||
          kept.version !== target.version ||
          !Array.isArray(kept.touched) ||
          (kept.client !== undefined && kept.client !== clientId)
        )
          continue;
        const values = kept.data.values;
        if (kept.touched.some(key => values[key] === undefined)) continue;
        const newer = kept.client === clientId,
          taken = {...changes};
        for (const key of kept.touched)
          if (newer || !(key in taken))
            taken[key] = [key in taken ? taken[key][0] : (target.data.values[key] ?? null), values[key]];
        recoveryStorage.setItem(this.inheritedKey(layer), JSON.stringify(taken));
        recoveryStorage.removeItem(name);
        Object.assign(changes, taken);
      } catch {
        /* The copy stays where it is. */
      }
    }
  }
  private edited(layer: Layer) {
    this.layerEdits.set(layer, (this.layerEdits.get(layer) ?? 0) + 1);
  }
  /** The edited layer's unsaved changes, in this window's own copy, which also names it. */
  private cache() {
    try {
      if (this.dirty)
        recoveryStorage.setItem(
          this.cacheKey(),
          JSON.stringify({
            version: this.version,
            data: {...this.saved, values: this.values},
            touched: [...this.touched],
            client: clientId
          })
        );
      else recoveryStorage.removeItem(this.cacheKey());
    } catch {
      this.message =
        'Browser recovery storage is unavailable. Keep this window open until settings are saved.';
    }
  }
  /** This window's unsaved changes to `layer` that the library now holds are done, so none of them can later write over an
   * edit back to the value it replaced. */
  private settleInherited(layer: Layer, values: Values) {
    const changes = this.inherited(layer);
    let settled = false;
    for (const [key, [, after]] of Object.entries(changes))
      if ((values[key] ?? null) === after) {
        delete changes[key];
        settled = true;
      }
    if (settled) this.keepInherited(layer, changes);
  }
  /** A publication takes the person's own publication typography over the project's appearance, then the project's exceptions.
   * The person's own typography is theirs alone: no project's exception shows in it. */
  private order(layer: Layer): Layer[] {
    return layer === 'global'
      ? ['global']
      : layer === 'project'
        ? ['global', 'project']
        : layer === 'house'
          ? ['global', 'project', 'house']
          : layer === 'publication'
            ? ['global', 'project', 'house', 'publication']
            : ['global', 'project', layer];
  }
  resolved(layer: Layer = this.context.project_id ? this.context.view : 'global') {
    const values: Values = Object.fromEntries(this.parameters.map(p => [p.key, p.default]));
    const origins: Record<string, string> = Object.fromEntries(this.parameters.map(p => [p.key, 'default']));
    for (const key of this.order(layer)) {
      const source = key === this.editing ? this.values : (this.context.layers[key]?.data.values ?? {});
      Object.assign(values, source);
      for (const parameter of Object.keys(source)) origins[parameter] = key;
    }
    return {values, origins};
  }
  effective(key: string): string | number {
    return this.resolved(this.editing).values[key];
  }
  /** Another view's typography on one element: Edit source sets the source in Translate's type over any mode. */
  scope(node: HTMLElement, layer: Layer | null) {
    if (!layer || !this.context.project_id || layer === this.context.view) {
      for (const p of this.parameters) node.style.removeProperty(p.css);
      return;
    }
    this.css(node, this.resolved(layer).values);
  }
  private css(node: HTMLElement, values: Values) {
    for (const p of this.parameters)
      node.style.setProperty(p.css, p.type === 'number' ? values[p.key] + p.unit : String(values[p.key]));
  }
  apply() {
    const scroll = document.querySelector<HTMLElement>('.text-scroll');
    const bounds = scroll?.getBoundingClientRect();
    document.dispatchEvent(new Event('kanava:before-appearance'));
    const anchor =
      bounds && !scroll?.dataset.virtualized
        ? [...scroll!.querySelectorAll<HTMLElement>('.segment-row')].find(
            row => row.getBoundingClientRect().bottom > bounds.top
          )
        : null;
    const top = anchor?.getBoundingClientRect().top;
    const revision = this.scrollRevision;
    let expectedScroll = scroll?.scrollTop;
    const values = this.resolved().values;
    this.css(document.documentElement, values);
    applyTheme(String(values.theme ?? 'dark'));
    document.dispatchEvent(new Event('kanava:after-appearance'));
    const adjust = () => {
      if (
        scroll &&
        anchor?.isConnected &&
        top !== undefined &&
        revision === this.scrollRevision &&
        scroll.scrollTop === expectedScroll
      ) {
        scroll.scrollTop += anchor.getBoundingClientRect().top - top;
        expectedScroll = scroll.scrollTop;
      }
    };
    requestAnimationFrame(() => {
      adjust();
      void document.fonts.ready.then(adjust);
    });
    this.previewApply();
    this.state();
    this.tell();
  }
  retainCaret() {
    document.dispatchEvent(new CustomEvent('kanava:retain-selection', {detail: this.bookmark}));
  }
  restoreCaret() {
    document.dispatchEvent(new CustomEvent('kanava:retain-selection', {detail: null}));
    const range = this.bookmark;
    const surface = (
      range?.startContainer instanceof HTMLElement
        ? range.startContainer
        : range?.startContainer.parentElement
    )?.closest<HTMLElement>('[data-side]');
    if (!range?.startContainer.isConnected || !range.endContainer.isConnected || !surface) return false;
    if (!surface.hasAttribute('contenteditable')) surface.tabIndex = -1;
    surface.focus({preventScroll: true});
    const selection = getSelection();
    if (this.backward)
      selection?.setBaseAndExtent(
        range.endContainer,
        range.endOffset,
        range.startContainer,
        range.startOffset
      );
    else {
      selection?.removeAllRanges();
      selection?.addRange(range);
    }
    return true;
  }
  private schedule() {
    clearTimeout(this.timer);
    this.timer = window.setTimeout(() => void this.save().catch(report), 350);
  }
  /** The value in use in the current view. */
  current(key: string) {
    return this.resolved().values[key];
  }
  /** Sets a number where its value comes from (the layer that supplies it, or Global for a default), so the change
   * takes effect in this view. The display changes at once; the layer is saved once the changes stop. */
  adjust(key: string, value: number) {
    const parameter = this.parameters.find(p => p.key === key);
    if (parameter?.type !== 'number' || !Number.isFinite(value)) return;
    this.write(key, Math.min(parameter.maximum, Math.max(parameter.minimum, value)));
  }
  /** Chooses an option, such as the theme, where its value comes from, as adjust() does for numbers. */
  choose(key: string, value: string) {
    const parameter = this.parameters.find(p => p.key === key);
    if (parameter?.type !== 'select' || !parameter.options?.includes(value)) return;
    this.write(key, value);
  }
  private write(key: string, value: number | string) {
    const origin = this.resolved().origins[key],
      layer = (origin === 'default' ? 'global' : origin) as Layer;
    if (layer === this.editing) {
      this.change(key, value);
      return;
    }
    const target = this.context.layers[layer];
    if (!target) return;
    const changes = this.inherited(layer);
    changes[key] = [key in changes ? changes[key][0] : (target.data.values[key] ?? null), value];
    this.keepInherited(layer, changes);
    target.data = {...target.data, values: {...target.data.values, [key]: value}};
    this.edited(layer);
    this.apply();
    this.queueLayer(layer);
  }
  private queueLayer(layer: Layer) {
    clearTimeout(this.layerWrites.get(layer));
    this.layerWrites.set(
      layer,
      window.setTimeout(() => void this.writeLayer().catch(report), 350)
    );
  }
  /** Saves every inherited layer with a change waiting, one after another. */
  private async writeLayer() {
    const previous = this.layerFlight;
    if (!this.layerWrites.size) {
      await previous;
      return;
    }
    const layers = [...this.layerWrites.keys()];
    for (const timer of this.layerWrites.values()) clearTimeout(timer);
    this.layerWrites.clear();
    const flight = (async () => {
      await previous?.catch(() => {});
      let failure: unknown;
      for (const layer of layers) {
        const current = this.context.layers[layer];
        if (!current) continue;
        const edits = this.layerEdits.get(layer) ?? 0;
        try {
          const result = await api<Settings<Preferences>>('/appearance/preferences', 'PUT', {
            project_id: this.home(layer),
            layer,
            expected_version: current.version,
            data: current.data
          });
          // A change made while this one was saving is kept, to go with the new version (#221), even when its own save
          // has already taken it from the queue.
          const shown = this.context.layers[layer]!,
            later = (this.layerEdits.get(layer) ?? 0) !== edits;
          this.context.layers[layer] = {...shown, ...result, ...(later ? {data: shown.data} : {})};
          // What the library now holds is each change's baseline: a saved change is done, and one made since replaces the
          // value saved, not the one this window first replaced.
          const changes = this.inherited(layer);
          for (const [key, [, after]] of Object.entries(changes)) {
            const saved = result.data.values[key] ?? null;
            if (saved === after) delete changes[key];
            else changes[key] = [saved, after];
          }
          this.keepInherited(layer, changes);
        } catch (error) {
          // Unsaved, the change waits for the next save; one in conflict waits in recovery for the next load (#120, #221).
          if (
            !(error instanceof ApiError && error.code === 'REVISION_CONFLICT') &&
            !this.layerWrites.has(layer)
          )
            this.layerWrites.set(layer, 0);
          failure ??= error;
        }
      }
      if (failure) throw failure;
    })();
    this.layerFlight = flight;
    try {
      await flight;
    } finally {
      if (this.layerFlight === flight) this.layerFlight = null;
    }
  }
  /** The project a layer is saved with: none for a person's own layers, which their library keeps whichever project is open. */
  private home(layer: Layer) {
    return personal.includes(layer) ? null : this.context.project_id;
  }
  /** After a change to the edited layer. The workbench draws the layers it resolves; a publication's show only in Publish's
   * preview, so the page is left alone and each step of a slider costs the preview its change and nothing else. */
  private refresh() {
    if (this.publishing) {
      this.state();
      this.tell();
    } else this.apply();
  }
  /** What this project sets for itself in a publication, over the person's own typography. */
  private exceptions(): Values {
    return this.context.layers.publication?.data.values ?? {};
  }
  /** A control set, or put back, for all of a person's publications takes effect in this one too: the project's own
   * setting for it goes. The project's layer is saved after the change that replaces it. */
  private dropExceptions(keys: string[]) {
    const target = this.context.layers.publication;
    if (this.editing !== 'house' || !target) return;
    const held = keys.filter(key => Object.hasOwn(target.data.values, key));
    if (!held.length) return;
    const values = {...target.data.values};
    for (const key of held) delete values[key];
    target.data = {...target.data, values};
    this.edited('publication');
    this.queueLayer('publication');
  }
  private change(key: string, value: number | string | undefined) {
    if (value !== undefined && !this.valid(key, value)) return;
    if (value === undefined) delete this.values[key];
    else this.values[key] = value;
    this.touched.add(key);
    this.dirty = true;
    this.message = this.conflict ? 'Local changes need comparison with saved settings.' : 'Unsaved changes';
    this.cache();
    this.dropExceptions([key]);
    this.refresh();
    if (!this.conflict) this.schedule();
  }
  private replace(values: Values, retired = this.saved.retired_values) {
    for (const key of new Set([...Object.keys(this.values), ...Object.keys(values)]))
      if (this.values[key] !== values[key]) this.touched.add(key);
    this.values = {...values};
    this.saved = {...this.saved, retired_values: retired};
    this.dirty = true;
    this.cache();
    this.refresh();
  }
  async save(): Promise<void> {
    await this.writeLayer();
    if (this.saveFlight) {
      await this.saveFlight;
      if (this.dirty) await this.save();
      return;
    }
    if (!this.dirty) return;
    if (this.conflict) throw new Error('Compare the local and saved appearance settings before continuing.');
    this.dirty = false;
    const data = {...this.saved, values: {...this.values}};
    const layer = this.editing,
      projectId = this.home(layer);
    this.message = 'Saving…';
    this.state();
    this.saveFlight = (async () => {
      try {
        const result = await api<Settings<Preferences>>('/appearance/preferences', 'PUT', {
          project_id: projectId,
          layer,
          expected_version: this.version,
          data
        });
        this.version = result.version;
        this.saved = result.data;
        this.context.layers[layer] = {...this.context.layers[layer]!, ...result};
        this.settleInherited(layer, result.data.values);
        if (!this.dirty) this.touched.clear();
        this.message = this.dirty ? 'Unsaved changes' : 'Saved';
        this.cache();
      } catch (error) {
        this.dirty = true;
        this.conflict = error instanceof ApiError && error.code === 'REVISION_CONFLICT';
        this.message = error instanceof Error ? error.message : 'Settings were not saved.';
        this.cache();
        throw error;
      } finally {
        this.saveFlight = null;
        this.state();
      }
    })();
    await this.saveFlight;
    if (this.dirty) await this.save();
  }
  private state() {
    if (this.statusNode.textContent !== this.message) this.statusNode.textContent = this.message;
    this.statusNode.setAttribute('role', 'status');
    const resolved = this.resolved(this.editing),
      active = this.resolved(),
      own = this.editing === 'house' ? this.exceptions() : {};
    let kept = 0;
    for (const row of this.panelNode?.querySelectorAll<HTMLElement>('[data-parameter]') ?? []) {
      const key = row.dataset.parameter!,
        set = Object.hasOwn(this.values, key),
        project = Object.hasOwn(own, key);
      if (project) kept++;
      const from = !set
        ? `Inherited · ${this.source(resolved.origins[key])}`
        : this.publishing
          ? `Set for ${this.editing === 'house' ? 'all my publications' : 'this project only'}`
          : `${names[this.editing]} override${active.values[key] !== resolved.values[key] ? ` · current view uses ${active.values[key]}` : ''}`;
      // The person's own value shows; a project that keeps another says which, as its publication uses that.
      const origin = project ? `${from} · this project keeps ${this.shown(key, own[key])}` : from;
      const note = row.querySelector('.parameter-origin'),
        name = row.querySelector<HTMLElement>('.field-label');
      if (note && note.textContent !== origin) note.textContent = origin;
      if (name && name.title !== origin) name.title = origin;
      // Set here, the control has its way back; kept by this project over a person's own, it is marked.
      row.toggleAttribute('data-own', set);
      row.toggleAttribute('data-project', project);
      this.rows.get(key)?.(resolved.values[key]);
    }
    for (const group of this.panelNode?.querySelectorAll<HTMLElement>('details.control-group') ?? []) {
      const reset = group.querySelector<HTMLElement>(':scope > .control-group-reset');
      if (reset) reset.hidden = !group.querySelector('[data-own]');
    }
    if (this.notice) {
      this.notice.hidden = !kept;
      const line = this.notice.querySelector('p'),
        text = `This project keeps its own setting for ${count(kept, 'control')}.`;
      if (line && line.textContent !== text) line.textContent = text;
    }
    const conflict = this.panelNode?.querySelector<HTMLElement>('.appearance-conflict');
    if (conflict) conflict.hidden = !this.conflict;
  }
  private async compare() {
    if (this.saveFlight) await this.saveFlight.catch(() => {});
    const remote = await api<Context>(
      '/appearance/context?' +
        new URLSearchParams({
          ...(this.context.project_id ? {project_id: this.context.project_id} : {}),
          view: this.context.view
        })
    );
    const layer = remote.layers[this.editing]!;
    const modal = dialog('Compare appearance settings', true);
    const table = el('table', 'appearance-comparison');
    const header = el('tr');
    for (const title of ['Control', 'Saved', 'Local']) header.append(el('th', '', title));
    table.append(header);
    for (const key of this.touched) {
      const p = this.parameters.find(p => p.key === key)!;
      const row = el('tr');
      for (const text of [
        p.name,
        String(layer.data.values[key] ?? 'Inherited'),
        String(this.values[key] ?? 'Inherited')
      ])
        row.append(el('td', '', text));
      table.append(row);
    }
    const actions = el('div', 'panel-actions');
    actions.append(
      button(
        'Use saved values',
        () => {
          recoveryStorage.removeItem(this.cacheKey());
          this.install(remote);
          this.apply();
          if (this.panelNode) this.panel(this.panelNode);
          modal.close();
        },
        'quiet'
      ),
      button(
        'Keep local changes',
        async () => {
          const changed = new Set(this.touched);
          const local = {...this.values};
          const merged = {...layer.data.values};
          for (const key of changed) {
            if (Object.hasOwn(local, key)) merged[key] = local[key];
            else delete merged[key];
          }
          recoveryStorage.removeItem(this.cacheKey());
          this.install(remote);
          this.replace(merged, {...layer.data.retired_values, ...this.saved.retired_values});
          this.touched = changed;
          this.conflict = false;
          await this.save();
          this.apply();
          if (this.panelNode) this.panel(this.panelNode);
          modal.close();
        },
        'primary'
      )
    );
    modal.append(el('p', 'muted', 'Local edits replace only the controls shown.'), table, actions);
  }
  private previewApply() {
    if (!this.preview) return;
    const values = this.resolved(this.editing).values;
    this.css(this.preview, values);
    this.preview.dataset.theme = resolveTheme(String(values.theme ?? 'dark'));
  }
  private presetDialog(mode: 'create' | 'rename' | 'duplicate' | 'update', preset?: Preset) {
    const modal = dialog(
      mode === 'rename'
        ? 'Rename appearance preset'
        : mode === 'update'
          ? 'Update appearance preset'
          : mode === 'duplicate'
            ? 'Duplicate appearance preset'
            : 'New appearance preset'
    );
    const verb = {
      create: 'Create preset',
      duplicate: 'Create copy',
      rename: 'Rename preset',
      update: 'Update preset'
    }[mode];
    const name = input(preset ? preset.name + (mode === 'duplicate' ? ' copy' : '') : '');
    const scope = select(
      [
        {label: 'All projects', value: 'global'},
        ...(this.context.project_id ? [{label: 'This project', value: 'project'}] : [])
      ],
      preset?.project_id || (!preset && !personal.includes(this.editing)) ? 'project' : 'global'
    );
    const purpose = select(
      Object.entries(purposes).map(([value, label]) => ({value, label})),
      preset?.purpose ??
        (this.publishing
          ? 'publication'
          : this.editing === 'editor' || this.editing === 'reader'
            ? this.editing
            : 'all')
    );
    if (mode === 'rename' || mode === 'update') scope.disabled = true;
    modal.append(
      field('Preset name', name),
      field('Available in', scope),
      field('Purpose', purpose),
      button(
        verb,
        async () => {
          await this.save();
          const update = mode === 'rename' || mode === 'update';
          const data =
            mode === 'rename' || mode === 'duplicate'
              ? preset!.preferences
              : {
                  schema_version: 1,
                  values: this.resolved(this.editing).values,
                  retired_values: this.saved.retired_values
                };
          const saved = await api<Preset>(
            '/appearance/presets' + (update ? '/' + preset!.preset_id : ''),
            update ? 'PUT' : 'POST',
            {
              name: name.value,
              project_id: scope.value === 'project' ? this.context.project_id : null,
              purpose: purpose.value,
              expected_version: update ? preset!.entity_version : 0,
              data
            }
          );
          this.context.presets = this.context.presets
            .filter(p => p.preset_id !== saved.preset_id)
            .concat(saved);
          this.selectedPreset = saved.preset_id;
          modal.close();
          if (this.panelNode) this.panel(this.panelNode);
          notify(
            {
              create: 'Preset created.',
              duplicate: 'Copy created.',
              rename: 'Preset renamed.',
              update: 'Preset updated.'
            }[mode]
          );
        },
        'primary'
      )
    );
    name.focus();
  }
  panel(container: HTMLElement, sample?: Sample) {
    if (sample) this.sampleText = sample;
    this.panelNode = container;
    container.replaceChildren();
    this.rows.clear();
    this.notice = null;
    // A publication's typography is edited in Publish, beside the publication's own preview; everything else is edited here.
    const publishing = this.publishing;
    if (publishing) container.append(this.publishScope(container));
    else {
      const scopes = (Object.keys(this.context.layers) as Layer[]).filter(
        value => value !== 'house' && value !== 'publication'
      );
      const layer = select(
        scopes.map(value => ({value, label: names[value]})),
        this.editing
      );
      layer.onchange = () =>
        void (async () => {
          const target = layer.value as Layer;
          await this.save();
          this.editing = target;
          recoveryStorage.setItem(this.scopeKey(), target);
          recoveryStorage.setItem(this.viewScopeKey(), target);
          this.install(this.context);
          this.recoverInherited(false);
          this.apply();
          this.panel(container);
        })().catch(error => {
          layer.value = this.editing;
          report(error);
        });
      container.append(
        field('Edit appearance for', layer),
        el(
          'p',
          'muted',
          'Global → project → view. A control set here has a way back to the value it inherits.'
        )
      );
      if (this.context.layers.publication) {
        const pointer = el('div', 'appearance-publication');
        pointer.append(
          el('p', 'muted', 'Publication typography is set in Publish, beside the publication’s preview.')
        );
        if (this.publishLink)
          pointer.append(
            button('Open publication typography', () => {
              void this.publishLink?.();
            })
          );
        container.append(pointer);
      }
    }
    this.statusNode = el('p', 'muted appearance-status');
    const compare = button(
      'Compare local and saved settings',
      () => this.compare(),
      'quiet appearance-conflict'
    );
    container.append(this.statusNode, compare);
    // The preview shows the passage you are working on, so a change is judged on your own text. Publish has the publication's own.
    const shown = this.sampleText ?? {
      label: '',
      source: 'ཆོས་ཀྱི་དབྱིངས།',
      target: 'The expanse of reality.',
      phonetic: 'chö kyi ying'
    };
    this.preview = el('div', 'appearance-preview');
    this.preview.append(
      el('p', 'caption', names[this.editing] + ' preview' + (shown.label ? ' · ' + shown.label : '')),
      el('p', 'sample-tibetan', shown.source),
      el('p', 'sample-target', shown.target || 'Not translated yet')
    );
    if (shown.phonetic) this.preview.append(el('p', 'sample-phonetic', shown.phonetic));
    // A rubric is rarely the passage at hand, so the preview carries one of its own for the rubric controls.
    this.preview.append(el('p', 'sample-rubric', 'Rubric: recite this three times.'));
    this.preview.querySelector('.sample-tibetan')!.setAttribute('lang', 'bo');
    if (!publishing) container.append(this.preview);
    // The groups follow the work: every kind of text is sized, then given its line spacing, then the space round it, and
    // only then its letters and faces. A layer shows the controls it can hold; each group stays open or closed as it was left.
    const offered = this.parameters.filter(p => !p.scope || p.scope.includes(this.editing)),
      key = this.groupsKey(),
      opened = this.openGroups(key);
    for (const group of [...new Set(offered.map(p => p.group))]) {
      const members = offered.filter(p => p.group === group),
        details = el('details', 'control-group'),
        list = el('div', 'parameter-list');
      details.dataset.group = group;
      details.open = opened ? opened.includes(group) : openAtFirst.includes(group);
      details.addEventListener('toggle', () => this.keepGroups(container, key));
      for (const p of members) list.append(this.row(p));
      const reset = button(
        'Reset group',
        async () => {
          const values = {...this.values};
          for (const p of members) delete values[p.key];
          this.dropExceptions(members.map(p => p.key));
          this.replace(values);
          await this.save();
        },
        'quiet control-group-reset'
      );
      reset.setAttribute('aria-label', `Reset ${group}`);
      details.append(el('summary', '', group), list, reset);
      container.append(details);
    }
    const presetBox = el('details', 'appearance-presets');
    presetBox.append(el('summary', '', 'Named presets'));
    const presets = this.context.presets.filter(p => !p.archived);
    if (!presets.some(p => p.preset_id === this.selectedPreset))
      this.selectedPreset = presets[0]?.preset_id ?? '';
    const menu = select(
      presets.map(p => ({
        value: p.preset_id,
        label: `${p.name} · ${p.project_id ? 'project' : 'shared'} · ${p.purpose}`
      })),
      this.selectedPreset
    );
    menu.onchange = () => {
      this.selectedPreset = menu.value;
    };
    const chosen = () => this.context.presets.find(p => p.preset_id === menu.value);
    const presetActions = el('div', 'panel-actions');
    presetActions.append(
      button('Create preset', () => this.presetDialog('create'), 'quiet'),
      button(
        'Apply preset',
        async () => {
          const preset = chosen();
          if (!preset) return;
          await this.save();
          const result = await api<Settings<Preferences>>(
            `/appearance/presets/${preset.preset_id}/apply`,
            'POST',
            {
              project_id: this.home(this.editing),
              layer: this.editing,
              expected_version: this.version,
              expected_preset_version: preset.entity_version
            }
          );
          this.context.layers[this.editing] = {...this.context.layers[this.editing]!, ...result};
          this.install(this.context);
          this.apply();
          this.panel(container);
        },
        'quiet'
      ),
      button(
        'Rename preset',
        () => {
          const p = chosen();
          if (p) this.presetDialog('rename', p);
        },
        'quiet'
      ),
      button(
        'Duplicate preset',
        () => {
          const p = chosen();
          if (p) this.presetDialog('duplicate', p);
        },
        'quiet'
      ),
      button(
        'Update from current appearance',
        () => {
          const p = chosen();
          if (p) this.presetDialog('update', p);
        },
        'quiet'
      )
    );
    const presetUpload = input();
    presetUpload.type = 'file';
    presetUpload.accept = '.json';
    presetUpload.hidden = true;
    presetUpload.addEventListener(
      'change',
      () =>
        void (async () => {
          const file = presetUpload.files?.[0];
          if (!file) return;
          if (file.size > 2 * 1024 ** 2) throw new Error('Preset import exceeds 2 MB.');
          const saved = await api<Preset>('/appearance/presets/import', 'POST', {
            project_id: personal.includes(this.editing) ? null : this.context.project_id,
            document: JSON.parse(await file.text())
          });
          this.context.presets.push(saved);
          this.selectedPreset = saved.preset_id;
          this.panel(container);
          notify('Appearance preset imported.');
        })().catch(report)
    );
    presetActions.append(
      button(
        'Export preset',
        async () => {
          const preset = chosen();
          if (!preset) return;
          const document = await api(`/appearance/presets/${preset.preset_id}/export`);
          const url = URL.createObjectURL(
            new Blob([JSON.stringify(document, null, 2)], {type: 'application/json'})
          );
          const link = el('a');
          link.href = url;
          link.download = 'kanava-preset.json';
          link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        },
        'quiet'
      ),
      button('Import preset', () => presetUpload.click(), 'quiet'),
      presetUpload
    );
    presetBox.append(field('Saved preset', menu), presetActions);
    const controls = el('div', 'panel-actions');
    controls.append(
      button(
        'Reset all',
        async () => {
          this.dropExceptions(Object.keys(this.values));
          this.replace({});
          await this.save();
        },
        'quiet'
      ),
      button(
        'Export',
        () => {
          const url = URL.createObjectURL(
            new Blob([JSON.stringify({...this.saved, schema_version: 1, values: this.values}, null, 2)], {
              type: 'application/json'
            })
          );
          const link = el('a');
          link.href = url;
          link.download = `kanava-appearance-${this.editing}.json`;
          link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        },
        'quiet'
      )
    );
    const upload = el('input');
    upload.type = 'file';
    upload.accept = '.json';
    upload.hidden = true;
    upload.addEventListener(
      'change',
      () =>
        void (async () => {
          const file = upload.files?.[0];
          if (!file) return;
          if (file.size > 2 * 1024 ** 2) throw new Error('Appearance import exceeds 2 MB.');
          const data = JSON.parse(await file.text()) as Preferences;
          await this.save();
          const result = await api<Settings<Preferences>>('/appearance/preferences', 'PUT', {
            project_id: this.home(this.editing),
            layer: this.editing,
            expected_version: this.version,
            data
          });
          this.context.layers[this.editing] = {...this.context.layers[this.editing]!, ...result};
          this.install(this.context);
          this.apply();
          this.panel(container);
        })().catch(report)
    );
    controls.append(
      button('Import', () => upload.click(), 'quiet'),
      upload
    );
    // Presets and files are for now and then, so they come after the controls themselves.
    container.append(presetBox, controls);
    this.previewApply();
    this.state();
  }
  /** Whose typography Publish sets: the person's own, kept for every project they publish, or this project's alone. */
  private publishScope(container: HTMLElement) {
    const box = el('div', 'publish-scope'),
      choices = el('div', 'segmented'),
      label = el('span', 'field-label', 'Typography for');
    label.id = 'label-' + crypto.randomUUID();
    choices.setAttribute('role', 'group');
    choices.setAttribute('aria-labelledby', label.id);
    for (const layer of ['house', 'publication'] as const) {
      const choice = button(names[layer], () => this.publishAs(layer, container), 'segment');
      choice.setAttribute('aria-pressed', String(this.editing === layer));
      choices.append(choice);
    }
    box.append(
      label,
      choices,
      el(
        'p',
        'muted publish-scope-hint',
        this.editing === 'house'
          ? 'Kept for every project you publish, so you set it once.'
          : 'Kept for this project alone, over your own typography.'
      )
    );
    if (this.editing === 'house') {
      // A project can keep its own setting for a control; changing that control here makes yours apply to it as well.
      this.notice = el('div', 'publish-exceptions');
      this.notice.hidden = true;
      this.notice.append(
        el('p', 'muted'),
        button(
          'Use mine here too',
          () => {
            this.dropExceptions(Object.keys(this.exceptions()));
            this.state();
            this.tell();
          },
          'quiet'
        )
      );
      box.append(this.notice);
    }
    return box;
  }
  private async publishAs(layer: 'house' | 'publication', container: HTMLElement) {
    if (this.editing === layer) return;
    await this.save();
    this.editing = layer;
    recoveryStorage.setItem(this.scopeKey(), layer);
    recoveryStorage.setItem(this.publishScopeKey(), layer);
    this.install(this.context);
    this.recoverInherited(false);
    this.refresh();
    this.panel(container);
    container
      .querySelector<HTMLElement>('.publish-scope .segment[aria-pressed=true]')
      ?.focus({preventScroll: true});
  }
  /** One control on one line: its name, the control, and a way back to the value it inherits, shown once it is set here.
   * Where the value in effect comes from is read with the control, and shown when its name is pointed at. */
  private row(p: Parameter) {
    const row = el('div', 'parameter-row'),
      id = `parameter-${p.key}-${crypto.randomUUID().slice(0, 8)}`,
      value = String(this.effective(p.key));
    const name = el('label', 'field-label', p.label),
      origin = el('small', 'parameter-origin visually-hidden');
    name.htmlFor = id;
    origin.id = `${id}-origin`;
    row.dataset.parameter = p.key;
    const named = <T extends HTMLElement>(node: T) => {
      node.setAttribute('aria-label', p.name);
      node.setAttribute('aria-describedby', origin.id);
      return node;
    };
    // A control being used is not set from outside: a number half typed stays as it is.
    const idle = (node: HTMLElement) => node !== document.activeElement;
    let control: HTMLElement, show: (value: string | number) => void;
    if (p.type === 'select') {
      const menu = named(
        select(
          p.options!.map(v => ({label: p.key === 'theme' ? (themeLabels[v] ?? v) : v, value: v})),
          value
        )
      );
      menu.id = id;
      menu.onchange = () => this.change(p.key, menu.value);
      control = menu;
      show = next => {
        if (menu.value !== String(next)) menu.value = String(next);
      };
    } else if (p.type === 'color') {
      const swatch = named(input(value));
      swatch.type = 'color';
      swatch.id = id;
      swatch.oninput = () => this.change(p.key, swatch.value);
      control = swatch;
      show = next => {
        if (idle(swatch) && swatch.value.toLowerCase() !== String(next).toLowerCase())
          swatch.value = String(next);
      };
    } else {
      const wrap = el('span', 'slider-control'),
        slider = input(),
        numeric = input();
      slider.type = 'range';
      numeric.type = 'number';
      slider.id = id;
      for (const node of [slider, numeric]) {
        node.min = String(p.minimum);
        node.max = String(p.maximum);
        node.step = String(p.step);
        node.value = value;
        named(node);
      }
      slider.oninput = () => {
        numeric.value = slider.value;
        this.change(p.key, slider.valueAsNumber);
      };
      // A number typed in takes effect as soon as it is one the control allows; leaving the field puts back one it does not.
      const allowed = () =>
        numeric.value !== '' && numeric.validity.valid && Number.isFinite(numeric.valueAsNumber);
      numeric.oninput = () => {
        if (allowed()) {
          slider.value = numeric.value;
          this.change(p.key, numeric.valueAsNumber);
        }
      };
      numeric.onchange = () => {
        if (!allowed()) numeric.value = String(this.effective(p.key));
      };
      wrap.append(slider, numeric, el('span', 'unit', p.unit || p.suffix || ''));
      control = wrap;
      show = next => {
        for (const node of [slider, numeric])
          if (idle(node) && node.value !== String(next)) node.value = String(next);
      };
    }
    const reset = iconButton('undo', `Inherit ${p.name}`, () => {
      const focused = document.activeElement === reset;
      this.change(p.key, undefined);
      if (!this.conflict) void this.save().catch(report);
      // The way back goes once used, so the keyboard stays on the control it put back.
      if (focused) row.querySelector<HTMLElement>('input, select')?.focus({preventScroll: true});
    });
    reset.classList.add('parameter-inherit');
    row.append(name, control, reset, origin);
    this.rows.set(p.key, show);
    return row;
  }
  /** A value as its control shows it, with its unit. */
  private shown(key: string, value: string | number) {
    const p = this.parameters.find(parameter => parameter.key === key);
    if (p?.type === 'number') return `${value}${p.unit || p.suffix || ''}`;
    return p?.key === 'theme' ? (themeLabels[String(value)] ?? String(value)) : String(value);
  }
  /** Where an inherited value comes from, named for the panel it is read in. */
  private source(origin: string) {
    if (!this.publishing) return names[origin as Layer | 'default'] ?? origin;
    return (
      (
        {
          global: 'Global appearance',
          project: 'This project’s appearance',
          house: 'All my publications',
          publication: 'This project only',
          default: 'Default'
        } as Record<string, string>
      )[origin] ?? origin
    );
  }
  private groupsKey() {
    return `${groupsKey}:${this.publishing ? 'publish' : 'settings'}`;
  }
  private openGroups(key: string): string[] | null {
    try {
      const value = JSON.parse(recoveryStorage.getItem(key) ?? 'null');
      return Array.isArray(value) ? value.map(String) : null;
    } catch {
      return null;
    }
  }
  private keepGroups(container: HTMLElement, key: string) {
    try {
      recoveryStorage.setItem(
        key,
        JSON.stringify(
          [...container.querySelectorAll<HTMLElement>('details.control-group[open]')].map(
            node => node.dataset.group
          )
        )
      );
    } catch {
      /* The groups open as they did at first. */
    }
  }
}
