"""
build_web.py — THE PACKAGER.

Turns the source template web/app.html into two shippable files:

  web/index.html       identical to app.html; expects the web/data/ folder beside
                       it. This is what gets deployed to GitHub Pages.

  web/standalone.html  the data files are embedded inside the HTML (as
                       window.__DATA__) and Leaflet's CSS + JS are inlined, so the
                       single file opens by double-click with no local server.
                       (Base-map tiles still need an internet connection.)

Run after build.py.  python3 build_web.py
"""

from __future__ import annotations
import json
import os
import re
import ssl
import urllib.request

import config as C

APP = os.path.join(C.WEB_DIR, "app.html")
_CA = "/root/.ccr/ca-bundle.crt"
_SSL = ssl.create_default_context(cafile=_CA) if os.path.exists(_CA) else ssl.create_default_context()

LEAFLET_CSS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
LEAFLET_JS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"


def _download(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": C.USER_AGENT})
        with urllib.request.urlopen(req, timeout=60, context=_SSL) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"  ! could not download {url}: {e}")
        return None


def main():
    with open(APP, "r", encoding="utf-8") as f:
        html = f.read()

    # ---- index.html : straight copy (reads data/ folder) -----------------
    with open(os.path.join(C.WEB_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    print("  wrote web/index.html")

    # ---- standalone.html : embed data + inline Leaflet -------------------
    with open(os.path.join(C.DATA_DIR, "institutions.json"), encoding="utf-8") as f:
        institutions = f.read()
    with open(os.path.join(C.DATA_DIR, "summary.json"), encoding="utf-8") as f:
        summary = f.read()

    embed = ("<script>window.__DATA__={institutions:" + institutions +
             ",summary:" + summary + "};</script>\n")

    standalone = html

    # inline Leaflet CSS. NOTE: pass a REPLACEMENT FUNCTION, not a string —
    # the downloaded CSS/JS contains backslash sequences (e.g. "\s") that re.sub
    # would otherwise try to interpret as template escapes and crash on.
    css = _download(LEAFLET_CSS)
    if css:
        standalone = re.sub(r'<link rel="stylesheet" href="https://unpkg.com/leaflet[^>]*>',
                            lambda _m: f"<style>{css}</style>", standalone)
    # inline Leaflet JS
    js = _download(LEAFLET_JS)
    if js:
        standalone = re.sub(r'<script src="https://unpkg.com/leaflet[^<]*</script>',
                            lambda _m: f"<script>{js}</script>", standalone)

    # inject embedded data just before the main application <script>
    marker = '<script>\n"use strict";'
    standalone = standalone.replace(marker, embed + marker, 1)

    with open(os.path.join(C.WEB_DIR, "standalone.html"), "w", encoding="utf-8") as f:
        f.write(standalone)
    size_mb = os.path.getsize(os.path.join(C.WEB_DIR, "standalone.html")) / 1e6
    print(f"  wrote web/standalone.html ({size_mb:.2f} MB, double-clickable)")


if __name__ == "__main__":
    main()
