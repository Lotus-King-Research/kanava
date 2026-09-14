import { defineConfig } from 'vite';
export default defineConfig({
  root: 'frontend',
  server: { port: 4173, strictPort: true, proxy: { '/api': 'http://127.0.0.1:8743' } },
  build: { outDir: 'dist', emptyOutDir: true },
});
