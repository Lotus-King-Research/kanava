import {ApiError, button, dialogActions, el, field, input, operation} from './client';
import {importCompleted, inspectCompleted, type CompletedReceipt} from './completed_packages';
import type {LibraryHost} from './library_browser';

/** The completed-work import, inside a dialog the caller owns (New project's Completed work). One file selection owns its
 * inspection, retry identity and receipt. Late replies cannot own a newer selection. */
export function completedImportForm(modal: HTMLDialogElement, root: HTMLElement, host: LibraryHost) {
  const file = input();
  file.type = 'file';
  file.accept = '.json,application/json';
  file.autofocus = true;
  const summary = el('div'),
    status = el('p', 'muted'),
    errors = el('div');
  status.setAttribute('role', 'status');
  errors.setAttribute('role', 'alert');
  let generation = 0,
    busy = false,
    inspected = false,
    packageData: unknown,
    operationId = '',
    receipt: CompletedReceipt | null = null;
  const current = (ticket: number) =>
    ticket === generation && modal.open && modal.isConnected && root.isConnected;
  const sync = () => {
    inspect.disabled = busy || !file.files?.length || !!receipt;
    submit.disabled = busy || !inspected;
    submit.textContent = receipt ? 'Open imported work' : 'Import';
  };
  const explain = (error: unknown) => {
    const message =
      error instanceof ApiError && error.status === 401
        ? 'Sign in on this origin, then retry with the same file.'
        : error instanceof Error
          ? error.message
          : 'The operation did not complete.';
    errors.replaceChildren(el('p', '', message));
    if (error instanceof ApiError && error.diagnostics?.length) {
      const list = el('ul');
      for (const diagnostic of error.diagnostics) {
        const d = diagnostic as {path?: string; code?: string; message?: string};
        list.append(
          el(
            'li',
            '',
            d && typeof d === 'object'
              ? [d.path, d.code, d.message].filter(Boolean).join(' · ') || JSON.stringify(d)
              : String(diagnostic)
          )
        );
      }
      errors.append(list);
    }
  };
  const inspect = button('Inspect file', async () => {
    if (busy || !file.files?.length || receipt) return;
    const ticket = generation,
      chosen = file.files[0];
    busy = true;
    inspected = false;
    summary.replaceChildren();
    errors.replaceChildren();
    status.textContent = 'Inspecting package…';
    sync();
    try {
      const data: unknown = JSON.parse(await chosen.text());
      if (!current(ticket)) return;
      const result = await inspectCompleted(data);
      if (!current(ticket)) return;
      if (!result.valid || !Array.isArray(result.pairs))
        throw new Error('Package inspection did not validate this file.');
      const title = (data as {manifest: {title: string}}).manifest.title;
      summary.replaceChildren(
        el('h3', '', title),
        el('p', '', `${result.pairs.length} pairs · ${result.notes} notes · One English edition`),
        el(
          'p',
          '',
          result.fine_alignment === 'absent'
            ? 'Fine alignment: missing.'
            : `Fine alignment: ${result.fine_alignment}.`
        ),
        el(
          'p',
          '',
          result.native_state === 'unaccepted_draft'
            ? 'Imports as a draft. External reviews are kept as evidence.'
            : `Import state: ${result.native_state}.`
        ),
        el('p', '', 'No translation or review queued.')
      );
      packageData = data;
      inspected = true;
      status.textContent = 'Inspection passed. Choose Import to add this work.';
    } catch (error) {
      if (current(ticket)) {
        status.textContent = 'Inspection failed. Correct the file or retry.';
        explain(error);
      }
    } finally {
      if (current(ticket)) {
        busy = false;
        sync();
      }
    }
  });
  const submit = button(
    'Import',
    async () => {
      if (busy || !inspected) return;
      const ticket = generation;
      busy = true;
      errors.replaceChildren();
      status.textContent = receipt ? 'Opening imported work…' : 'Importing completed work…';
      sync();
      try {
        if (!receipt) {
          const result = await importCompleted(packageData, operationId);
          if (!current(ticket)) return;
          receipt = result;
        }
        // Keep the receipt if opening fails: retry opening the exact project, without another import.
        file.disabled = true;
        await host.open(receipt.project_id, true);
        if (current(ticket)) {
          modal.addEventListener('close', () => host.focusOpened?.(), {once: true});
          modal.close();
        }
      } catch (error) {
        if (current(ticket)) {
          status.textContent = receipt
            ? 'Imported. Retry opening the work.'
            : 'Import unconfirmed. Retry with the same file.';
          explain(error);
        }
      } finally {
        if (current(ticket)) {
          file.disabled = false;
          busy = false;
          sync();
        }
      }
    },
    'primary'
  );
  file.onchange = () => {
    generation++;
    busy = false;
    inspected = false;
    packageData = undefined;
    receipt = null;
    operationId = operation();
    summary.replaceChildren();
    errors.replaceChildren();
    status.textContent = file.files?.length ? 'Choose Inspect file before importing.' : '';
    sync();
  };
  modal.addEventListener('close', () => {
    generation++;
  });
  // One name for the file (cohesion C23): the completed-work file, as New project calls it.
  root.append(
    el('p', 'muted', 'Select a Kanava completed-work file (JSON).'),
    // Like the dialog's other two ways, its actions are in the footer: Inspect file, then Import, last.
    field('Completed-work file', file),
    summary,
    status,
    errors,
    dialogActions(inspect, submit)
  );
  sync();
  return root;
}
