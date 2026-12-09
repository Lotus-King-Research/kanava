"""Native frontend files and retained library fonts."""

from __future__ import annotations

from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from ..errors import fail

DIST = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'


class RestoredFonts(StaticFiles):
    """Use a bundled webfont only when it represents the library's exact retained face."""

    def __init__(self, directory, bundled):
        super().__init__(directory=directory)
        self.bundled = StaticFiles(directory=bundled, check_dir=False)

    def lookup_path(self, path):
        found = super().lookup_path(path)
        if found[1] is not None or path != "NotoSerifTibetan.woff2":
            return found
        retained, retained_stat = super().lookup_path("NotoSerifTibetan.ttf")
        original, original_stat = self.bundled.lookup_path("NotoSerifTibetan.ttf")
        if retained_stat and original_stat and retained_stat.st_size == original_stat.st_size:
            try:
                if Path(retained).read_bytes() == Path(original).read_bytes():
                    return self.bundled.lookup_path(path)
            except OSError:
                pass  # The browser can still try the library's TrueType route.
        return found


def compressed_static(directory, *, bundled_fonts=None):
    files = RestoredFonts(directory, bundled_fonts) if bundled_fonts else StaticFiles(directory=directory)
    return GZipMiddleware(files, compresslevel=4, exclude_content_types=("font/woff2",))


def register_frontend_routes(app, directory):
    dist = DIST
    if (dist / "assets").is_dir():
        app.mount("/assets", compressed_static(dist / "assets"), name="assets")
    bundled_fonts = dist / "fonts"
    fonts = directory / "fonts" if (directory / "fonts" / "manifest.json").is_file() else bundled_fonts
    if fonts.is_dir():
        app.mount(
            "/fonts",
            compressed_static(fonts, bundled_fonts=bundled_fonts if fonts != bundled_fonts else None),
            name="fonts",
        )
    # The installable window (stage 6): its icons, its manifest, the service worker that explains a stopped
    # server, and the script that opens the page in its last theme. They live beside index.html.
    if (dist / "icons").is_dir():
        app.mount("/icons", StaticFiles(directory=dist / "icons"), name="icons")
    beside = {
        "manifest.webmanifest": "application/manifest+json",
        "sw.js": "text/javascript",
        "theme.js": "text/javascript",
    }

    @app.get("/{path:path}")
    def frontend(path: str):
        if path.startswith("api/"):
            fail("NOT_FOUND", "Unknown local endpoint.", 404)
        if path in beside and (dist / path).is_file():
            return FileResponse(dist / path, media_type=beside[path], headers={"Cache-Control": "no-cache"})
        if not (dist / "index.html").is_file():
            return JSONResponse(
                {"message": "Build the interface with npm run build, or run npm run dev on port 4173."},
                status_code=503,
            )
        return FileResponse(dist / "index.html")
