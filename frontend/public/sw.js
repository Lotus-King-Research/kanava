// Kanava's service worker (stage 6) does one thing. When the installed window opens, or reloads, while the local
// server is stopped, it answers with a page that says so and reconnects by itself, instead of the browser's error.
// It caches nothing and answers nothing else, so the interface is always the one the server sends.
const stopped = `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#262421"><title>Kanava</title>
<style>
  html { color-scheme: dark; background: #262421; color: #E0DBD2; font: 15px/1.6 system-ui, sans-serif; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; }
  main { max-width: 28rem; padding: 24px; }
  h1 { margin: 0 0 8px; font: 500 20px/1.3 Lora, Georgia, serif; }
  p { margin: 0 0 12px; color: #aaa59d; }
  code { padding: 2px 6px; border-radius: 4px; background: #2f2d2a; color: #E0DBD2; font: 13px ui-monospace, monospace; }
  button { min-height: 32px; padding: 0 12px; border: 1px solid #45423d; border-radius: 4px; background: #2f2d2a; color: #E0DBD2; font: inherit; cursor: pointer; }
</style>
<main><h1>Kanava is not running</h1>
<p>Start it on this computer, for example with <code>uv run kanava</code> in its folder. This window reconnects by itself.</p>
<button type="button" onclick="location.reload()">Try again</button></main>
<script>setInterval(() => fetch('/api/health', {cache: 'no-store'}).then(response => { if (response.ok) location.reload(); }).catch(() => {}), 2000);</script>`;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(
    fetch(event.request).catch(
      () =>
        new Response(stopped, {
          status: 503,
          headers: {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'}
        })
    )
  );
});
