#!/usr/bin/env python3
"""External Offline Ed25519 Trust CLI (gate layer / DISPATER).

Provides offline key generation, canonical receipt signing, detached signature verification,
trust-policy validation, and revocation checking built strictly on existing repo contracts:
- `aurex.audit_oss_capabilities.SIGNED_RECEIPT_MANIFEST_SCHEMA`
- `aurex.audit_oss_capabilities.build_canonical_receipt_manifest`
- `aurex.audit_oss_capabilities.verify_signed_receipt_manifest`

NON-DELEGABLE INVARIANTS:
- Ed25519 verification NEVER unlocks MNEMOSYNE Tier-2 memory (`mnemosyne_tier2_unlocked == False`).
- Ed25519 verification NEVER grants financial/compliance authority (`financial_authority == "NONE"`,
  `compliance_authority == "NONE"`, `permitted_effect == "NONE"`).
- `PRODUCTION == "HOLD"` and `INDEPENDENT_ACCEPTANCE == "HOLD"` always remain locked.
- Fails closed with structured `CRYPTOGRAPHY_UNAVAILABLE` (exit code 2) if `cryptography`
  is not installed; never fabricates signatures or downgrades to unkeyed SHA-256.
- Refuses symlinks and refuses writing private keys inside `aurex/` or `vendor/`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_oss_capabilities import (  # noqa: E402
    build_canonical_receipt_manifest,
    verify_signed_receipt_manifest,
)
from aurex.intake_reconstruction import sha256_bytes  # noqa: E402

TRUST_POLICY_SCHEMA = "valexii.gate.trust_policy.v1"
REVOCATION_LIST_SCHEMA = "valexii.gate.revocation_list.v1"

EXIT_OK = 0
EXIT_DISPUTED = 1
EXIT_CRYPTO_UNAVAILABLE = 2
EXIT_AUTHENTICITY_HOLD = 3

_FORBIDDEN_KEY_PARENTS = (ROOT / "aurex", ROOT / "vendor")


def _locked_footer() -> dict[str, Any]:
    return {
        "mnemosyne_tier2_unlocked": False,
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "production": "HOLD",
        "independent_acceptance": "HOLD",
    }


def _cryptography_available() -> bool:
    return importlib.util.find_spec("cryptography") is not None


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_utc(raw: str, label: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"INVALID_TIMESTAMP: {label} must be non-empty ISO-8601 string")
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)


def _check_not_symlink(path: Path, label: str) -> Path:
    if path.is_symlink():
        raise ValueError(f"UNSAFE_SYMLINK_REJECTED: {label} must not be a symlink: {path}")
    return path


def _check_private_key_target_safe(path: Path) -> Path:
    _check_not_symlink(path, "private_key_path")
    resolved = path.resolve()
    for forbidden in _FORBIDDEN_KEY_PARENTS:
        try:
            resolved.relative_to(forbidden.resolve())
        except ValueError:
            continue
        raise ValueError(f"UNSAFE_PRIVATE_KEY_LOCATION: refusing to write private key inside {forbidden.name}/")
    return path


def _write_private_bytes(path: Path, data: bytes, *, force: bool) -> None:
    _check_private_key_target_safe(path)
    if path.exists() and not force:
        raise ValueError(f"REFUSING_OVERWRITE: {path} already exists (pass --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL)
    fd = os.open(str(path), flags, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


def _write_public_bytes(path: Path, data: bytes, *, force: bool) -> None:
    _check_not_symlink(path, str(path))
    if path.exists() and not force:
        raise ValueError(f"REFUSING_OVERWRITE: {path} already exists (pass --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _read_regular_file(path: Path, label: str) -> bytes:
    _check_not_symlink(path, label)
    if not path.is_file():
        raise ValueError(f"MISSING_FILE: {label} not found: {path}")
    return path.read_bytes()


def _load_json_file(path: Path, label: str) -> dict[str, Any]:
    raw = _read_regular_file(path, label)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"MALFORMED_JSON: {label} must be a JSON object")
    return data


def load_and_validate_trust_policy(
    policy: Mapping[str, Any],
    *,
    now_utc: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate `valexii.gate.trust_policy.v1` and return normalized identities for verification."""
    if not isinstance(policy, Mapping) or policy.get("schema") != TRUST_POLICY_SCHEMA:
        raise ValueError(f"INVALID_TRUST_POLICY_SCHEMA: expected {TRUST_POLICY_SCHEMA!r}")
    raw_ids = policy.get("trusted_identities")
    if not isinstance(raw_ids, Mapping) or not raw_ids:
        raise ValueError("INVALID_TRUST_POLICY: trusted_identities must be a non-empty object")

    check_now = _parse_iso_utc(now_utc, "now_utc") if now_utc is not None else None
    normalized: dict[str, dict[str, Any]] = {}
    for key_id, entry in raw_ids.items():
        if not isinstance(key_id, str) or not key_id.strip():
            raise ValueError("INVALID_TRUST_POLICY_KEY_ID")
        if not isinstance(entry, Mapping):
            raise ValueError(f"INVALID_TRUST_POLICY_ENTRY: {key_id!r} must be an object")
        pub_pem_raw = entry.get("public_key_pem")
        if not isinstance(pub_pem_raw, str) or "BEGIN PUBLIC KEY" not in pub_pem_raw:
            raise ValueError(f"INVALID_TRUST_POLICY_PEM: {key_id!r} missing PEM public key")
        revoked = entry.get("revoked", False)
        if not isinstance(revoked, bool):
            raise ValueError(f"INVALID_TRUST_POLICY_REVOKED_FLAG: {key_id!r} must be boolean")
        scopes_raw = entry.get("scopes", [])
        if not isinstance(scopes_raw, list) or not all(isinstance(s, str) and s.strip() for s in scopes_raw):
            raise ValueError(f"INVALID_TRUST_POLICY_SCOPES: {key_id!r} must be list of strings")
        not_before = entry.get("not_before_utc")
        expires_at = entry.get("expires_at_utc")
        nb_dt = _parse_iso_utc(not_before, f"{key_id}.not_before_utc") if not_before is not None else None
        ex_dt = _parse_iso_utc(expires_at, f"{key_id}.expires_at_utc") if expires_at is not None else None
        if nb_dt and ex_dt and nb_dt > ex_dt:
            raise ValueError(f"INVALID_TRUST_POLICY_WINDOW: {key_id!r} not_before_utc > expires_at_utc")
        if check_now is not None:
            if nb_dt and check_now < nb_dt:
                raise ValueError(f"DISPUTED_SIGNER_NOT_YET_VALID: key_id {key_id!r}")
            if ex_dt and check_now > ex_dt:
                raise ValueError(f"DISPUTED_SIGNER_EXPIRED: key_id {key_id!r}")

        norm_entry: dict[str, Any] = {
            "public_key_pem": pub_pem_raw.encode("utf-8"),
            "revoked": revoked,
            "scopes": list(scopes_raw),
        }
        if not_before is not None:
            norm_entry["not_before_utc"] = not_before
        if expires_at is not None:
            norm_entry["expires_at_utc"] = expires_at
        normalized[key_id] = norm_entry
    return normalized


def load_revocation_list(revocation_data: Mapping[str, Any]) -> set[str]:
    """Validate `valexii.gate.revocation_list.v1` and return revoked key IDs."""
    if not isinstance(revocation_data, Mapping) or revocation_data.get("schema") != REVOCATION_LIST_SCHEMA:
        raise ValueError(f"INVALID_REVOCATION_LIST_SCHEMA: expected {REVOCATION_LIST_SCHEMA!r}")
    raw_revoked = revocation_data.get("revoked_key_ids")
    if not isinstance(raw_revoked, list) or not all(isinstance(k, str) and k.strip() for k in raw_revoked):
        raise ValueError("INVALID_REVOCATION_LIST: revoked_key_ids must be list of strings")
    return {k.strip() for k in raw_revoked}


def apply_revocation_list(
    trusted_identities: Mapping[str, Mapping[str, Any]],
    revoked_key_ids: set[str],
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for key_id, entry in trusted_identities.items():
        copy = dict(entry)
        if key_id in revoked_key_ids:
            copy["revoked"] = True
        merged[key_id] = copy
    return merged


def _cmd_keygen(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    if not _cryptography_available():
        return EXIT_CRYPTO_UNAVAILABLE, {
            "ok": False,
            "status": "CRYPTOGRAPHY_UNAVAILABLE",
            "reason": "cryptography package is required for Ed25519 key generation",
            **_locked_footer(),
        }
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (
        Encoding,
        NoEncryption,
        PrivateFormat,
        PublicFormat,
    )

    priv_path = _check_private_key_target_safe(args.private_key_out)
    pub_path = _check_not_symlink(args.public_key_out, "public_key_out")
    priv = Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    pub_pem = priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    _write_private_bytes(priv_path, priv_pem, force=args.force)
    _write_public_bytes(pub_path, pub_pem, force=args.force)
    return EXIT_OK, {
        "ok": True,
        "status": "KEYPAIR_GENERATED",
        "algorithm": "Ed25519",
        "key_id": args.key_id,
        "private_key_path": str(priv_path),
        "public_key_path": str(pub_path),
        "public_key_sha256": sha256_bytes(pub_pem),
        **_locked_footer(),
    }


def _cmd_sign(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    if not _cryptography_available():
        return EXIT_CRYPTO_UNAVAILABLE, {
            "ok": False,
            "status": "CRYPTOGRAPHY_UNAVAILABLE",
            "reason": "cryptography package is required for Ed25519 signing",
            **_locked_footer(),
        }
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    priv_pem = _read_regular_file(args.private_key, "private_key")
    priv = load_pem_private_key(priv_pem, password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise ValueError("SIGNING_KEY_NOT_ED25519")

    if args.manifest_in is not None:
        manifest = _load_json_file(args.manifest_in, "manifest_in")
        # If passed a CFO packet source_manifest.json, extract its receipt_manifest.
        if "receipt_manifest" in manifest and isinstance(manifest["receipt_manifest"], dict):
            manifest = manifest["receipt_manifest"]
        manifest_sha = str(manifest.get("manifest_sha256", ""))
        if len(manifest_sha) != 64:
            raise ValueError("INVALID_MANIFEST_SHA256")
    else:
        if args.payload is None or not args.subject_id or not args.scope or not args.expires_at_utc:
            raise ValueError(
                "MISSING_SIGN_ARGS: pass --manifest-in or all of --payload, --subject-id, --scope, --expires-at-utc"
            )
        payload_bytes = _read_regular_file(args.payload, "payload")
        manifest = build_canonical_receipt_manifest(
            subject_id=args.subject_id,
            version=args.version,
            payload_sha256=sha256_bytes(payload_bytes),
            scope=args.scope,
            issued_at_utc=args.issued_at_utc or _utc_now_iso(),
            expires_at_utc=args.expires_at_utc,
            artifacts=[{"path": args.payload.name, "sha256": sha256_bytes(payload_bytes)}],
            metadata={"signer_key_id": args.key_id, "mnemosyne_tier2_unlocked": False},
        )
        manifest_sha = manifest["manifest_sha256"]

    sig_bytes = priv.sign(manifest_sha.encode("ascii"))
    if args.manifest_out is not None:
        _write_public_bytes(
            args.manifest_out,
            (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            force=args.force,
        )
    _write_public_bytes(args.sig_out, sig_bytes, force=args.force)
    return EXIT_OK, {
        "ok": True,
        "status": "SIGNED_DETACHED_ED25519",
        "algorithm": "Ed25519",
        "key_id": args.key_id,
        "manifest_sha256": manifest_sha,
        "signature_path": str(args.sig_out),
        "signature_bytes": len(sig_bytes),
        **_locked_footer(),
    }


def _cmd_verify(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    manifest = _load_json_file(args.manifest, "manifest")
    if "receipt_manifest" in manifest and isinstance(manifest["receipt_manifest"], dict):
        manifest = manifest["receipt_manifest"]
    payload_bytes = _read_regular_file(args.payload, "payload") if args.payload is not None else None
    sig_bytes = _read_regular_file(args.signature, "signature") if args.signature is not None else None

    trusted_identities: dict[str, dict[str, Any]] | None = None
    if args.trust_policy is not None:
        policy_raw = _load_json_file(args.trust_policy, "trust_policy")
        trusted_identities = load_and_validate_trust_policy(policy_raw)
        if args.revocation_list is not None:
            rev_raw = _load_json_file(args.revocation_list, "revocation_list")
            revoked_ids = load_revocation_list(rev_raw)
            trusted_identities = apply_revocation_list(trusted_identities, revoked_ids)

    # Distinguish missing `cryptography` runtime from invalid cryptographic signature,
    # while still enforcing all non-crypto hash/payload/rollback/scope/revocation checks first.
    will_run_crypto = bool(trusted_identities and sig_bytes is not None and args.signer_key_id)
    if will_run_crypto and not _cryptography_available():
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload_bytes,
            signature_bytes=None,
            signer_key_id=None,
            trusted_identities=None,
            required_scope=args.required_scope,
            min_trusted_version=args.min_trusted_version,
            now_utc=args.now_utc,
        )
        ident = trusted_identities.get(args.signer_key_id) if trusted_identities else None
        if ident is None:
            raise ValueError(f"DISPUTED_SIGNER_IDENTITY: untrusted key_id {args.signer_key_id!r}")
        if ident.get("revoked") is True:
            raise ValueError(f"DISPUTED_SIGNER_REVOKED: key_id {args.signer_key_id!r} is revoked")
        allowed_scopes = set(str(s) for s in ident.get("scopes", ()))
        manifest_scope = str(manifest.get("scope", ""))
        if allowed_scopes and manifest_scope not in allowed_scopes:
            raise ValueError(
                f"DISPUTED_SIGNER_SCOPE: key_id {args.signer_key_id!r} not authorized for scope {manifest_scope!r}"
            )
        check_now = _parse_iso_utc(args.now_utc, "now_utc") if args.now_utc is not None else datetime.now(UTC)
        not_after = manifest.get("expires_at_utc")
        if isinstance(not_after, str) and check_now > _parse_iso_utc(not_after, "expires_at_utc"):
            raise ValueError("DISPUTED_RECEIPT_EXPIRED: manifest expired")
        key_expires = ident.get("expires_at_utc")
        if isinstance(key_expires, str) and check_now > _parse_iso_utc(key_expires, "key.expires_at_utc"):
            raise ValueError(f"DISPUTED_SIGNER_EXPIRED: key_id {args.signer_key_id!r} expired")
        key_not_before = ident.get("not_before_utc")
        if isinstance(key_not_before, str) and check_now < _parse_iso_utc(key_not_before, "key.not_before_utc"):
            raise ValueError(f"DISPUTED_SIGNER_NOT_YET_VALID: key_id {args.signer_key_id!r}")
        return EXIT_CRYPTO_UNAVAILABLE, {
            "ok": False,
            "verified": False,
            "status": "CRYPTOGRAPHY_UNAVAILABLE",
            "reason": "cryptography package is required for Ed25519 signature verification",
            **_locked_footer(),
        }

    res = verify_signed_receipt_manifest(
        manifest,
        actual_payload_bytes=payload_bytes,
        signature_bytes=sig_bytes,
        signer_key_id=args.signer_key_id,
        trusted_identities=trusted_identities,
        required_scope=args.required_scope,
        min_trusted_version=args.min_trusted_version,
        now_utc=args.now_utc,
    )
    verified = bool(res.get("verified"))
    exit_code = EXIT_OK if verified else EXIT_AUTHENTICITY_HOLD
    return exit_code, {
        "ok": verified,
        **res,
        "status": res.get("authenticity_status"),
        **_locked_footer(),
    }


def _cmd_check_policy(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    policy_raw = _load_json_file(args.trust_policy, "trust_policy")
    identities = load_and_validate_trust_policy(policy_raw, now_utc=args.now_utc)
    revoked_count = sum(1 for v in identities.values() if v.get("revoked") is True)
    return EXIT_OK, {
        "ok": True,
        "status": "TRUST_POLICY_VALID",
        "key_count": len(identities),
        "revoked_count": revoked_count,
        "active_count": len(identities) - revoked_count,
        **_locked_footer(),
    }


def _cmd_check_revocation(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    policy_raw = _load_json_file(args.trust_policy, "trust_policy")
    identities = load_and_validate_trust_policy(policy_raw)
    revoked_ids: set[str] = set()
    if args.revocation_list is not None:
        rev_raw = _load_json_file(args.revocation_list, "revocation_list")
        revoked_ids = load_revocation_list(rev_raw)
    merged = apply_revocation_list(identities, revoked_ids)
    entry = merged.get(args.key_id)
    if entry is None:
        return EXIT_DISPUTED, {
            "ok": False,
            "status": "DISPUTED_SIGNER_IDENTITY",
            "key_id": args.key_id,
            "revoked": None,
            "reason": f"untrusted key_id {args.key_id!r}",
            **_locked_footer(),
        }
    if entry.get("revoked") is True:
        return EXIT_DISPUTED, {
            "ok": False,
            "status": "DISPUTED_SIGNER_REVOKED",
            "key_id": args.key_id,
            "revoked": True,
            "reason": f"key_id {args.key_id!r} is revoked",
            **_locked_footer(),
        }
    return EXIT_OK, {
        "ok": True,
        "status": "SIGNER_NOT_REVOKED",
        "key_id": args.key_id,
        "revoked": False,
        **_locked_footer(),
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="External offline Ed25519 trust/verification CLI (DISPATER gate layer).")
    sub = p.add_subparsers(dest="command", required=True)

    kg = sub.add_parser("keygen", help="Generate offline Ed25519 PEM keypair (0o600 private key).")
    kg.add_argument("--key-id", required=True)
    kg.add_argument("--private-key-out", type=Path, required=True)
    kg.add_argument("--public-key-out", type=Path, required=True)
    kg.add_argument("--force", action="store_true")

    sg = sub.add_parser("sign", help="Sign a canonical receipt manifest with detached Ed25519 signature.")
    sg.add_argument("--private-key", type=Path, required=True)
    sg.add_argument("--key-id", required=True)
    sg.add_argument("--manifest-in", type=Path, default=None)
    sg.add_argument("--payload", type=Path, default=None)
    sg.add_argument("--subject-id", default=None)
    sg.add_argument("--version", type=int, default=1)
    sg.add_argument("--scope", default=None)
    sg.add_argument("--issued-at-utc", default=None)
    sg.add_argument("--expires-at-utc", default=None)
    sg.add_argument("--manifest-out", type=Path, default=None)
    sg.add_argument("--sig-out", type=Path, required=True)
    sg.add_argument("--force", action="store_true")

    vf = sub.add_parser("verify", help="Verify detached Ed25519 signature against trust policy and revocation list.")
    vf.add_argument("--manifest", type=Path, required=True)
    vf.add_argument("--payload", type=Path, default=None)
    vf.add_argument("--signature", type=Path, default=None)
    vf.add_argument("--signer-key-id", default=None)
    vf.add_argument("--trust-policy", type=Path, default=None)
    vf.add_argument("--revocation-list", type=Path, default=None)
    vf.add_argument("--required-scope", default=None)
    vf.add_argument("--min-trusted-version", type=int, default=None)
    vf.add_argument("--now-utc", default=None)

    cp = sub.add_parser("check-policy", help="Validate trust policy JSON.")
    cp.add_argument("--trust-policy", type=Path, required=True)
    cp.add_argument("--now-utc", default=None)

    cr = sub.add_parser("check-revocation", help="Check whether a key_id is revoked in policy or revocation list.")
    cr.add_argument("--trust-policy", type=Path, required=True)
    cr.add_argument("--revocation-list", type=Path, default=None)
    cr.add_argument("--key-id", required=True)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "keygen":
            code, out = _cmd_keygen(args)
        elif args.command == "sign":
            code, out = _cmd_sign(args)
        elif args.command == "verify":
            code, out = _cmd_verify(args)
        elif args.command == "check-policy":
            code, out = _cmd_check_policy(args)
        elif args.command == "check-revocation":
            code, out = _cmd_check_revocation(args)
        else:
            raise ValueError(f"UNKNOWN_COMMAND: {args.command}")
    except Exception as exc:
        msg = str(exc)
        status = msg.split(":", 1)[0].strip() if ":" in msg else type(exc).__name__
        code = EXIT_DISPUTED
        out = {
            "ok": False,
            "verified": False,
            "status": status,
            "reason": msg,
            **_locked_footer(),
        }
    print(json.dumps(out, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
