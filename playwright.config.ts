import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir: './tests/browser', fullyParallel: false, workers: 1, timeout: 30000,
  use: {baseURL: 'http://127.0.0.1:8754', viewport: {width: 1500, height: 1000}, trace: 'retain-on-failure'},
  webServer: {command: 'PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/serve_test.py', url: 'http://127.0.0.1:8754/api/health', reuseExistingServer: false, timeout: 20000},
});
