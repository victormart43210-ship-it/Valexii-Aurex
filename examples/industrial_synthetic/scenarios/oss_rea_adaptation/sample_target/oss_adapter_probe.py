"""Synthetic static OSS adaptation probe module (read-only AST target)."""

from __future__ import annotations

import hashlib
import json

ADAPTATION_CONTRACT = "HOLD_LICENSE_REVIEW"


def canonical_probe_digest(payload: dict[str, str]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
