import {hostedAccount} from './account';
import {
  actionBar,
  api,
  button,
  clientId,
  el,
  field,
  input,
  notify,
  operation,
  report,
  sessionEnded
} from './client';
import {autosave, formSave} from './autosave';
import {exactly, stamped, timestamp} from './dates';

type Task = {
  task_id: string;
  action: 'create' | 'restore';
  automatic: boolean;
  available?: boolean;
  incremental?: boolean;
  state: string;
  stage: string;
  directory: string;
  destination: string | null;
  archive_bytes: number;
  archive_path: string | null;
  created_at: string;
  updated_at: string;
  error: {message: string} | null;
};
type Status = {
  git_backup?: {state: string; completed_at?: number};
  preferences: {schema_version: 1; enabled: boolean; directory: string; interval_minutes: number};
  version: number;
  tasks: Task[];
  last_success: Task | null;
  last_failure: Task | null;
  worker_error: string | null;
  library: string;
  restore_directory: string;
};

export class BackupPane {
  private container!: HTMLElement;
  private activity = el('div', 'backup-activity');
  private status = el('p', 'muted');
  private data!: Status;
  private preferencesVersion = 0;
  private flush: () => Promise<void> = async () => {};
  async mount(container: HTMLElement, flush: () => Promise<void>) {
    this.flush = flush;
    this.container = container;
    this.data = await api<Status>('/backups');
    this.preferencesVersion = this.data.version;
    container.append(
      el(
        'p',
        'muted',
        'Automatic backups share unchanged data in one file. Keep that file intact. Download any restore point as a complete portable archive. Manual backups also create complete archives.'
      )
    );
    const enabled = input();
    enabled.type = 'checkbox';
    enabled.checked = this.data.preferences.enabled;
    const directory = input(this.data.preferences.directory);
    const interval = input(String(this.data.preferences.interval_minutes));
    interval.type = 'number';
    interval.min = '15';
    interval.max = '10080';
    // The settings save themselves (H2); the bar shows Saving… and Saved.
    const valid = () => interval.checkValidity() && !!directory.value.trim();
    const preferences = formSave(`kanava-settings:backups:${this.data.library}`, {
      values: () => ({
        enabled: enabled.checked,
        directory: directory.value,
        interval_minutes: Number(interval.value)
      }),
      version: () => this.preferencesVersion,
      request: values => ({data: {schema_version: 1, ...values}, expected_version: this.preferencesVersion}),
      send: (request, operation) => api<{version: number}>('/backups/preferences', 'PUT', request, operation),
      saved: result => {
        this.preferencesVersion = Math.max(this.preferencesVersion, result.version);
      },
      labels: {
        enabled: 'Automatic backups',
        directory: 'Backup directory',
        interval_minutes: 'Interval (minutes)'
      },
      valid
    });
    // Recovering unsaved preferences may first send a request again; the other controls do not wait for it, and the
    // preferences stay disabled until it settles.
    const fields = [enabled, directory, interval];
    for (const control of fields) control.disabled = true;
    const toggle = field('Automatic backups', enabled);
    toggle.classList.add('backup-toggle');
    container.append(
      toggle,
      field('Backup directory', directory, 'Choose a location outside the library.'),
      field('Interval (minutes)', interval),
      this.status
    );
    container.append(
      actionBar(
        button(
          'Back up now',
          async () => {
            await flush();
            await api('/backups', 'POST');
            notify('Backup queued.');
            await this.refresh();
          },
          'primary'
        )
      )
    );
    const restore = el('details', 'backup-restore');
    restore.append(el('summary', '', 'Restore a portable archive'));
    const file = input();
    file.type = 'file';
    file.accept = '.kanava,.zip';
    const destination = input(this.data.restore_directory);
    const result = el('p', 'muted');
    const start = button(
      'Restore as a new library',
      async () => {
        const archive = file.files?.[0];
        if (!archive) {
          notify('Choose a Kanava archive.', true);
          return;
        }
        start.disabled = true;
        result.textContent = 'Uploading archive…';
        try {
          const response = await fetch('/api/backups/import', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/octet-stream',
              'X-Kanava-Client': clientId,
              'X-Operation-Id': operation()
            },
            body: archive
          });
          if (response.status === 401) sessionEnded();
          const data = await response.json();
          if (!response.ok) throw new Error(data.message);
          await api('/backups/restore', 'POST', {upload_id: data.upload_id, destination: destination.value});
          result.textContent = 'Restore queued. Current library stays open.';
          await this.refresh();
        } finally {
          start.disabled = false;
        }
      },
      'primary'
    );
    restore.append(
      el('p', 'muted', 'Processing starts paused in the restored library.'),
      field('Archive file', file),
      field('New library directory', destination),
      result,
      actionBar(start)
    );
    container.append(restore, el('h3', '', 'Backup and restore history'), this.activity);
    this.renderStatus();
    this.poll();
    const recovered = await preferences.restore();
    if (recovered) {
      enabled.checked = recovered.enabled;
      directory.value = recovered.directory;
      interval.value = String(recovered.interval_minutes);
    }
    for (const control of fields) control.disabled = false;
    const saver = autosave(fields, () => preferences.save(), {
      valid,
      invalid: 'backups need a directory and an interval from 15 to 10,080 minutes.',
      within: container,
      edited: preferences.keep
    });
    if (recovered) saver.changed(true);
  }
  private async refresh() {
    this.data = await api<Status>('/backups');
    this.renderStatus();
  }
  private poll() {
    window.setTimeout(() => {
      if (this.container.isConnected && !this.container.closest('[hidden]'))
        void this.refresh()
          .catch(report)
          .finally(() => this.poll());
    }, 2000);
  }
  private renderStatus() {
    const success = this.data.last_success;
    if (success)
      this.status.replaceChildren(
        'Last successful backup: ',
        timestamp(success.updated_at),
        ` · ${(success.archive_bytes / 1024 ** 2).toFixed(1)} MiB${success.incremental ? ' added' : ''}`
      );
    else this.status.textContent = 'No successful backup yet.';
    const git = this.data.git_backup;
    if (git)
      this.status.append(
        el(
          'span',
          'muted',
          git.state === 'completed'
            ? ` · Private Git backup · ${exactly(git.completed_at! * 1000)}`
            : git.state === 'failed'
              ? ' · Private Git backup failed. Automatic retry pending.'
              : ' · Private Git backup pending'
        )
      );
    if (this.data.worker_error) this.status.textContent += ` ${this.data.worker_error}`;
    this.activity.replaceChildren();
    for (const task of this.data.tasks) {
      const card = el('article', 'backup-task');
      card.dataset.task = task.task_id;
      card.append(
        el(
          'strong',
          '',
          `${task.action === 'restore' ? 'Restore' : task.automatic ? 'Automatic backup' : 'Manual backup'} · ${task.state}`
        ),
        stamped(el('p', 'muted'), task.created_at)
      );
      if (task.state === 'running' || task.state === 'queued')
        card.append(el('p', 'muted', task.stage.replaceAll('_', ' ')));
      if (task.error) card.append(el('p', 'error', task.error.message));
      if (task.state === 'failed')
        card.append(
          button(
            'Retry',
            async () => {
              await api(`/backups/${task.task_id}/retry`, 'POST');
              await this.refresh();
            },
            'quiet'
          )
        );
      if (task.state === 'completed' && task.action === 'create') {
        if (task.available === false) {
          card.append(el('p', 'muted', 'Backup file no longer available.'));
          this.activity.append(card);
          continue;
        }
        card.append(el('p', 'backup-path', task.archive_path ?? task.directory));
        const link = el('a', 'backup-download', 'Download portable archive');
        link.href = `/api/backups/${task.task_id}/download`;
        link.download = '';
        card.append(link);
      }
      if (task.state === 'completed' && task.action === 'restore') {
        if (hostedAccount && task.destination)
          card.append(
            button(
              'Open restored library',
              async () => {
                await this.flush();
                await api('/account/library', 'PUT', {name: task.destination!.split('/').at(-1)});
                location.reload();
              },
              'primary'
            )
          );
        card.append(
          el('p', 'backup-path', task.destination ?? ''),
          el('p', 'muted', 'Restore verified. Start Kanava with this folder as its library to open it.')
        );
      }
      this.activity.append(card);
    }
  }
}
