import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir: './tests/browser',
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  // Wide enough for the passage inspector to sit beside the text; passage-inspector.spec.ts covers narrower windows.
  // The service worker only answers a stopped server; tests that need it allow it (home-comforts.spec.ts).
  use: {
    baseURL: 'http://127.0.0.1:8754',
    viewport: {width: 1920, height: 1000},
    trace: 'retain-on-failure',
    serviceWorkers: 'block'
  },
  webServer: {
    command: 'PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/serve_test.py',
    url: 'http://127.0.0.1:8754/api/health',
    reuseExistingServer: false,
    timeout: 20000
  }
});
