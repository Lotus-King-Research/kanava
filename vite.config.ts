/// <reference types="vitest/config" />
import {defineConfig} from 'vite';
export default defineConfig({
  root: 'frontend',
  server: {port: 4173, strictPort: true, proxy: {'/api': 'http://127.0.0.1:8743'}},
  build: {outDir: 'dist', emptyOutDir: true},
  // Unit tests, in Node, of the frontend logic that runs without a browser. Like root, dir is relative to
  // the repository root, where the npm scripts run.
  test: {dir: 'tests/unit', environment: 'node'}
});
