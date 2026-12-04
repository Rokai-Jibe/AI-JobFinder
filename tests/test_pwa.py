"""Installation comme application (Safari « Ajouter au Dock », Chrome « Installer ») : manifeste, icônes, pages."""
import json
import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from .test_isolation import alice, legacy_app  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
MANIFEST = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))


def png_size(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_manifest_makes_a_standalone_app():
    m = MANIFEST
    assert m["display"] == "standalone" and m["start_url"] == "/" and m["scope"] == "/" and m["id"] == "/"
    assert m["name"] == "JobFinder" and m["short_name"] == "JobFinder"
    assert re.fullmatch(r"#[0-9a-f]{6}", m["theme_color"]) and re.fullmatch(r"#[0-9a-f]{6}", m["background_color"])


def test_manifest_icons_exist_with_the_declared_sizes_and_include_192_and_512():
    sizes = set()
    for icon in MANIFEST["icons"]:
        assert icon["src"].startswith("/static/") and icon["type"] == "image/png"
        w, h = png_size(ROOT / icon["src"].lstrip("/"))
        assert f"{w}x{h}" == icon["sizes"], icon
        sizes.add(icon["sizes"])
    assert {"192x192", "512x512"} <= sizes                                   # exigés par Chrome pour proposer l'installation


@pytest.mark.parametrize("page", ["index.html", "static/login.html", "static/register.html", "static/account.html", "static/admin.html"])
def test_every_page_links_the_manifest_and_the_app_metadata(page):
    html = (ROOT / page).read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/static/manifest.webmanifest">' in html
    assert 'name="apple-mobile-web-app-title" content="JobFinder"' in html and 'name="theme-color"' in html
    assert 'rel="apple-touch-icon"' in html and not re.search(r"\son[a-z]+\s*=", html, re.I)


def test_manifest_is_served_without_login_and_with_the_right_type(legacy_app, alice):
    with TestClient(legacy_app, base_url="https://testserver") as anon:           # le navigateur le télécharge sans cookie
        r = anon.get("/static/manifest.webmanifest")
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
        assert r.json()["name"] == "JobFinder"
        for icon in MANIFEST["icons"]:
            assert anon.get(icon["src"]).status_code == 200
        assert "script-src 'self';" in anon.get("/login").headers["content-security-policy"]       # la CSP ne bloque pas le manifeste (manifest-src = default-src 'self')
    assert 'rel="manifest"' in alice.get("/").text


def test_external_links_stay_safe_in_an_app_window():
    """Les offres s'ouvrent dans un nouvel onglet/fenêtre sans lien avec l'application (noopener)."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'target="_blank" rel="noopener"' in js
    assert 'target="_blank"' not in js.replace('target="_blank" rel="noopener"', "")
