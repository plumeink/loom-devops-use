"""Assemble the self-contained console served through the site's single GET route."""

from base64 import b64encode
from pathlib import Path
import json

from manager.catalog import SERVICES


ROOT = Path(__file__).resolve().parent


def _insert(template, marker, value):
    if template.count(marker) != 1:
        raise ValueError(f"Expected a single {marker} in the console template")
    return template.replace(marker, value)


def render() -> str:
    def read(name):
        return (ROOT / name).read_text(encoding="utf-8")

    font = b64encode((ROOT / "fonts/inter.woff2").read_bytes()).decode("ascii")
    css = _insert(read("theme.css"), "INTER_LATIN_BASE64", font)
    # Keep the copyright and OFL in every standalone copy of the page.
    css = "/*! Inter Latin\n" + read("fonts/inter-OFL.txt") + "\n*/\n" + css
    html = _insert(read("index.html"), "<!-- symbols.svg -->", read("symbols.svg"))
    html = _insert(html, "/* theme.css */", css)
    catalog = json.dumps(SERVICES, ensure_ascii=False).replace("<", "\\u003c")
    html = _insert(html, "/* service catalog */", catalog)
    return _insert(html, "/* app.js */", read("app.js"))
