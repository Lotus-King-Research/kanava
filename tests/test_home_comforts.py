"""Stage 6: the Theme setting, the icon grid's size, and the files that make Kanava an installable window."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.appearance import DEFAULTS, INDEX, validate
from kanava.errors import KanavaError

dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def test_theme_is_an_appearance_setting_and_dark_is_the_default():
    theme = INDEX["theme"]
    assert (
        DEFAULTS["theme"] == "dark"
        and theme.type == "select"
        and theme.options == ["dark", "daylight", "system"]
    )
    # A theme has no bearing on a publication.
    assert "publication" not in theme.scope and "reader" in theme.scope
    assert validate({"theme": "daylight"}) == {"theme": "daylight"}
    with pytest.raises(KanavaError):
        validate({"theme": "light"})


def test_icons_are_shown_at_their_grid_size_by_default():
    assert DEFAULTS["icon-size"] == 20


@pytest.mark.skipif(not (dist / "manifest.webmanifest").is_file(), reason="the interface is not built")
def test_the_installable_window_is_served_beside_the_interface(tmp_path):
    app = create_app(
        tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"]
    )
    with TestClient(app) as client:
        manifest = client.get("/manifest.webmanifest")
        assert manifest.status_code == 200 and manifest.headers["content-type"].startswith(
            "application/manifest+json"
        )
        body = manifest.json()
        assert (body["display"], body["start_url"], body["theme_color"]) == ("standalone", "/", "#262421")
        assert {icon["sizes"] for icon in body["icons"]} >= {"192x192", "512x512"} and any(
            icon["purpose"] == "maskable" for icon in body["icons"]
        )
        for icon in body["icons"]:
            image = client.get(icon["src"])
            assert image.status_code == 200 and image.headers["content-type"] == icon["type"]
        for script in ("/sw.js", "/theme.js"):
            response = client.get(script)
            assert response.status_code == 200 and response.headers["content-type"].startswith(
                "text/javascript"
            )
            assert response.headers["cache-control"] == "no-cache"
        # Every other path still opens the interface, and the interface names its manifest.
        page = client.get("/some/place")
        assert page.headers["content-type"].startswith("text/html") and 'rel="manifest"' in page.text
