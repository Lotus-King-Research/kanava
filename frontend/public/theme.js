// Kanava opens in the theme it last used, before the stylesheet paints (stage 6). The page applies the
// Theme setting itself once the settings arrive; this only spares a daylight window a dark first frame.
try {
  const setting = localStorage.getItem('kanava-theme'), color = localStorage.getItem('kanava-theme-color');
  if (setting === 'daylight' || setting === 'system' && matchMedia('(prefers-color-scheme: light)').matches) document.documentElement.dataset.theme = 'daylight';
  if (color && /^#[0-9a-f]{6}$/.test(color)) document.querySelector('meta[name=theme-color]')?.setAttribute('content', color);
} catch { /* Without storage the first frame is dark. */ }
