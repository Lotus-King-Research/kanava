import {api, button, el, field, input, report, select} from './client';
import type {Parameter, Preferences, Settings, Values} from './types';

export class Appearance {
  parameters: Parameter[] = []; values: Values = {}; private version = 0; private saved: Preferences = {schema_version: 1, values: {}};
  private timer?: number; private saveFlight: Promise<void> | null = null; private dirty = false;
  async load() {
    const [registry, setting] = await Promise.all([api<{parameters: Parameter[]}>('/appearance/registry'), api<Settings<Preferences>>('/settings/global/appearance')]);
    this.parameters = registry.parameters; this.saved = {...setting.data, schema_version: setting.data.schema_version ?? 1, values: setting.data.values ?? {}}; this.version = setting.version; this.values = {...this.saved.values}; this.apply();
  }
  effective(key: string): string | number { return this.values[key] ?? this.parameters.find(p => p.key === key)!.default; }
  apply() {
    const active = document.querySelector('.segment-row.active') as HTMLElement | null; const top = active?.getBoundingClientRect().top;
    for (const p of this.parameters) { const value = this.effective(p.key); document.documentElement.style.setProperty(p.css, p.type === 'number' ? value + p.unit : String(value)); }
    if (active && top !== undefined) requestAnimationFrame(() => { const parent = active.closest('.text-scroll'); if (parent) parent.scrollTop += active.getBoundingClientRect().top - top; });
  }
  private change(key: string, value: number | string | undefined) {
    if (value === undefined) delete this.values[key]; else this.values[key] = value;
    this.apply(); this.dirty = true; clearTimeout(this.timer); this.timer = window.setTimeout(() => void this.save().catch(report), 350);
  }
  async save(): Promise<void> {
    if (this.saveFlight) { await this.saveFlight; if (this.dirty) await this.save(); return; }
    if (!this.dirty) return; this.dirty = false; const values = {...this.values};
    this.saveFlight = (async () => { try { const result = await api<Settings<Preferences>>('/settings/global/appearance', 'PUT', {expected_version: this.version, data: {...this.saved, values}}); this.version = result.version; this.saved = result.data; } catch (error) { this.dirty = true; throw error; } finally { this.saveFlight = null; } })();
    await this.saveFlight; if (this.dirty) await this.save();
  }
  panel(container: HTMLElement) {
    container.replaceChildren(); const intro = el('p', 'muted', 'Global typography and appearance. Changes apply live.'); container.append(intro);
    const controls = el('div', 'panel-actions'); controls.append(button('Reset all', () => { this.values = {}; this.dirty = true; this.apply(); this.panel(container); return this.save(); }, 'quiet'), button('Export', () => {
      const url = URL.createObjectURL(new Blob([JSON.stringify({schema_version: 1, values: this.values}, null, 2)], {type: 'application/json'})); const link = el('a'); link.href = url; link.download = 'kanava-appearance.json'; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    }, 'quiet'));
    const upload = el('input'); upload.type = 'file'; upload.accept = '.json'; upload.hidden = true;
    upload.addEventListener('change', () => void (async () => { if (!upload.files?.[0]) return; const data = JSON.parse(await upload.files[0].text()) as Preferences; const result = await api<Settings<Preferences>>('/settings/global/appearance', 'PUT', {expected_version: this.version, data}); this.saved = result.data; this.version = result.version; this.values = {...result.data.values}; this.apply(); this.panel(container); })().catch(report));
    controls.append(button('Import', () => upload.click(), 'quiet'), upload); container.append(controls);
    for (const group of [...new Set(this.parameters.map(p => p.group))]) {
      const details = el('details', 'control-group'); details.open = ['Tibetan', 'Translation'].includes(group); details.append(el('summary', '', group));
      const reset = button('Reset group', () => { this.parameters.filter(p => p.group === group).forEach(p => delete this.values[p.key]); this.dirty = true; this.apply(); this.panel(container); return this.save(); }, 'quiet'); details.append(reset);
      for (const p of this.parameters.filter(p => p.group === group)) {
        let control: HTMLElement;
        if (p.type === 'select') { const menu = select(p.options!.map(v => ({label: v, value: v})), String(this.effective(p.key))); menu.onchange = () => this.change(p.key, menu.value); control = menu; }
        else if (p.type === 'color') { const value = input(String(this.effective(p.key))); value.type = 'color'; value.oninput = () => this.change(p.key, value.value); control = value; }
        else {
          const wrap = el('span', 'slider-control'); const slider = input(); slider.type = 'range'; const numeric = input(); numeric.type = 'number';
          for (const n of [slider, numeric]) { n.min = String(p.minimum); n.max = String(p.maximum); n.step = String(p.step); n.value = String(this.effective(p.key)); n.setAttribute('aria-label', p.label); }
          slider.oninput = () => { numeric.value = slider.value; this.change(p.key, slider.valueAsNumber); };
          numeric.onchange = () => { if (numeric.validity.valid && Number.isFinite(numeric.valueAsNumber)) { slider.value = numeric.value; this.change(p.key, numeric.valueAsNumber); } else numeric.value = String(this.effective(p.key)); };
          wrap.append(slider, numeric, el('span', 'unit', p.unit)); control = wrap;
        }
        const row = field(p.label, control); row.dataset.parameter = p.key; row.title = p.rule; details.append(row);
      }
      container.append(details);
    }
  }
}
