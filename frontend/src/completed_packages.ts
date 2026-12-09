import {api} from './client';

// Mirrors kanava/completed_packages.py. Package content is validated by the backend.
export interface CompletedInspection {
  valid: boolean;
  pairs: {pair_id: string}[];
  notes: number;
  fine_alignment: string;
  native_state: string;
  jobs_created: number;
}
export interface CompletedReceipt {
  project_id: string;
  edition_id: string;
}
export const inspectCompleted = (packageData: unknown) =>
  api<CompletedInspection>('/completed-packages/inspect', 'POST', packageData);
export const importCompleted = (packageData: unknown, operationId: string) =>
  api<CompletedReceipt>(
    '/completed-packages/import',
    'POST',
    {operation_id: operationId, package: packageData},
    operationId
  );
