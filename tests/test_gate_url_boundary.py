"""URL-egress & SVG XML namespace boundary verifier and tests (gate layer).

Replaces brittle substring checks (``"http://" not in text``) that forced
split-string workarounds for the W3C SVG XML namespace identifier
``http://www.w3.org/2000/svg``.

An XML namespace identifier is NOT a network request or egress sink.
This guard explicitly allowlists ONLY the exact literal
``http://www.w3.org/2000/svg`` and rejects every other ``http://``, ``https://``,
``ws://``, ``wss://``, protocol-relative external URL, ``data:text/html``, and
split-string evasion such as ``['http', '://www.w3.org/2000/svg']``.
"""

from __future__ import annotations

import re
from pathlib import Path

SVG_XML_NAMESPACE = "http://www.w3.org/2000/svg"
_URL_SCHEME_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://[^\s'\"`<>)]*")
_SPLIT_NS_EVASION_RE = re.compile(r"""['"]https?['"]\s*,\s*['"]://""")
_PROTO_REL_RE = re.compile(r"""(?i)\b(?:src|href|action|poster|data)\s*=\s*['"]//""")
_DATA_HTML_RE = re.compile(r"(?i)data\s*:\s*text/html")

ROOT = Path(__file__).resolve().parents[1]


def find_disallowed_urls(text: str) -> list[str]:
    """Return every disallowed network URL or evasion marker found in ``text``."""
    violations: list[str] = []
    for match in _URL_SCHEME_RE.finditer(text):
        raw = match.group(0)
        if raw == SVG_XML_NAMESPACE:
            continue
        violations.append(raw)
    for match in _SPLIT_NS_EVASION_RE.finditer(text):
        violations.append(f"SPLIT_URL_EVASION:{match.group(0)}")
    for match in _PROTO_REL_RE.finditer(text):
        violations.append(f"PROTOCOL_RELATIVE_ATTR:{match.group(0)}")
    for match in _DATA_HTML_RE.finditer(text):
        violations.append(f"DATA_TEXT_HTML:{match.group(0)}")
    return violations


def assert_no_external_urls(text: str, label: str = "surface") -> None:
    """Assert zero network-capable external URLs while permitting the literal SVG XML namespace."""
    violations = find_disallowed_urls(text)
    assert not violations, f"Disallowed external URL(s) in {label}: {violations}"


def test_svg_namespace_allowed_only_exact_literal() -> None:
    ok_sample = "const SVG_NS = 'http://www.w3.org/2000/svg'; document.createElementNS(SVG_NS, 'svg');"
    assert find_disallowed_urls(ok_sample) == []
    assert_no_external_urls(ok_sample, "ok_sample")

    # Suffix/subdomain spoofing of w3.org must fail
    for bad in (
        "fetch('http://www.w3.org/2000/svg/extra')",
        "const u = 'https://www.w3.org/2000/svg';",
        "fetch('https://evil.example/api')",
        "const ws = new WebSocket('wss://evil.example/ws');",
        "const s = '<img src=\"//evil.example/x.png\">';",
        "const d = 'data:text/html,<script>alert(1)</script>';",
        "const svgNs = ['http', '://www.w3.org/2000/svg'].join('');",
        "const x = 'ftp://evil.example/file';",
    ):
        assert find_disallowed_urls(bad), f"Expected violation for: {bad}"


def test_surface_html_uses_clean_literal_svg_namespace_without_evasion() -> None:
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert_no_external_urls(text, rel)
    main_html = (ROOT / "demo/dispater_surface_visual.html").read_text(encoding="utf-8")
    assert SVG_XML_NAMESPACE in main_html
