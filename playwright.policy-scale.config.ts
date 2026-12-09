import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir: './tests/scale',
  testMatch: 'policy-scale.spec.ts',
  workers: 1,
  fullyParallel: false,
  // The scenario reloads and saves the 100,001-entry fixture several times.
  timeout: 300000,
  use: {baseURL: 'http://127.0.0.1:8755', viewport: {width: 1500, height: 1000}, trace: 'retain-on-failure'},
  outputDir: 'test-results/policy-scale',
  webServer: {
    command: 'PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/serve_policy_scale.py',
    url: 'http://127.0.0.1:8755/api/health',
    reuseExistingServer: false,
    timeout: 120000
  }
});
