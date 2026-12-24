#!/usr/bin/env python3
"""Composable Unix CLI for VALEXII / DISPATER Operation Enterprise Shield (V35).

Modes:
  self-rea       -> Verify aurex/ 172/172 manifest, 3-key allowlist, and vendor SHA-256
  monday-packet  -> Generate Monday-Morning 10-Minute Action Sheet (JSON or offline .typ)
  rbac-check     -> Evaluate local Casbin PERM-model RBAC matrix for a role
  backup-verify  -> Verify Restic-style encrypted backup/restore manifest
  update-verify  -> Verify TUF-style signed update chain & rollback protection
  all            -> Run all Enterprise Shield checks

POSIX Exit Codes:
  0 = CLEAN
  2 = HOLD_OR_ACTION_REQUIRED
  1 = ERROR

Stdout carries clean structured JSON, Typst (.typ), or summary text ONLY;
diagnostics go to stderr.
PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE |
LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | STATUS=ADVISORY_ONLY | RECOVERY=$0.00.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_assurance_registry import (
    compute_tuf_role_signature_sha256,
    verify_restic_backup_manifest,
    verify_tuf_update_metadata,
)
from aurex.audit_business_reconstruction import (
    IRON_LEDGER_ALLOWED_DATASETS,
    build_monday_morning_action_packet,
)
from aurex.gate_operation_contract import (
    LOCAL_RBAC_ROLES,
    build_local_rbac_matrix,
)
from aurex.intake_archive_corpus import (
    build_intake_shield_adapter_hooks,
)
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_HOLD_OR_ACTION_REQUIRED = 2


def _eprint(msg: str) -> None:
    print(f"dispater-enterprise: {msg}", file=sys.stderr)


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _run_self_rea_check(root: Path) -> dict[str, Any]:
    manifest_path = root / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
    approved: set[str] = set()
    if manifest_path.is_file():
        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        approved = set(mdata.get("approved_modules") or [])
    actual = {
        p.relative_to(root).as_posix()
        for p in (root / "aurex").rglob("*.py")
        if "__pycache__" not in p.parts
    }
    vendor_manifest_path = root / "vendor" / "VERIFIED_VENDOR_MANIFEST.json"
    vendor_ok = 0
    vendor_bad: list[str] = []
    if vendor_manifest_path.is_file():
        vdata = json.loads(vendor_manifest_path.read_text(encoding="utf-8"))
        for entry in vdata.get("entries") or []:
            fn = str(entry.get("filename") or "")
            expected = str(entry.get("sha256") or "").lower()
            vp = root / "vendor" / fn
            if not vp.is_file():
                vendor_bad.append(f"MISSING:{fn}")
                continue
            got = hashlib.sha256(vp.read_bytes()).hexdigest()
            if got != expected:
                vendor_bad.append(f"SHA_MISMATCH:{fn}")
            else:
                vendor_ok += 1
    else:
        vendor_bad.append("MISSING_VENDOR_MANIFEST")

    manifest_match = approved == actual and len(approved) == 172
    allowlist_ok = len(_DISPATER_WEB_ALLOWLIST) == 3
    vendor_clean = len(vendor_bad) == 0 and vendor_ok > 0
    clean = manifest_match and allowlist_ok and vendor_clean
    return {
        "schema": "valexii.cli.self_rea_check.v1",
        "approved_module_count": len(approved),
        "actual_module_count": len(actual),
        "missing_modules": sorted(approved - actual),
        "extra_modules": sorted(actual - approved),
        "manifest_match": manifest_match,
        "dispater_web_allowlist_count": len(_DISPATER_WEB_ALLOWLIST),
        "dispater_web_allowlist_keys": sorted(_DISPATER_WEB_ALLOWLIST),
        "vendor_verified_count": vendor_ok,
        "vendor_errors": vendor_bad,
        "status": "CLEAN" if clean else "DRIFT_HOLD",
    }


def _default_backup_check(dataset: str, as_of_date: str) -> dict[str, Any]:
    snap_sha = hashlib.sha256(f"snapshot:{dataset}:{as_of_date}".encode("utf-8")).hexdigest()
    return verify_restic_backup_manifest(
        {
            "repository_id": "optiplex-local-vault-synth",
            "snapshot_sha256": snap_sha,
            "encrypted": True,
            "restore_drill_status": "UNVERIFIED",
            "restore_drill_timestamp": "",
        },
        as_of_timestamp=f"{as_of_date}T12:00:00Z",
    )


def _default_update_check(as_of_date: str) -> dict[str, Any]:
    key_id = "local-synthetic-key-v1"
    exp_ts = "2027-01-15T12:00:00Z"
    root_p = {"root_id": "valexii-local-root", "version": 2}
    root_s = _canonical_sha256(root_p)
    tgt_p = {"root_version": 2, "artifacts": ["dispater-v35"]}
    tgt_s = _canonical_sha256(tgt_p)
    snap_p = {"targets_version": 2, "targets_sha256": tgt_s}
    snap_s = _canonical_sha256(snap_p)
    ts_p = {"snapshot_version": 2, "snapshot_sha256": snap_s}
    ts_s = _canonical_sha256(ts_p)
    return verify_tuf_update_metadata(
        {
            "root": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": root_p, "payload_sha256": root_s, "signature_sha256": compute_tuf_role_signature_sha256(key_id, root_s)},
            "targets": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": tgt_p, "payload_sha256": tgt_s, "signature_sha256": compute_tuf_role_signature_sha256(key_id, tgt_s)},
            "snapshot": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": snap_p, "payload_sha256": snap_s, "signature_sha256": compute_tuf_role_signature_sha256(key_id, snap_s)},
            "timestamp": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": ts_p, "payload_sha256": ts_s, "signature_sha256": compute_tuf_role_signature_sha256(key_id, ts_s)},
        },
        current_version=1,
        as_of_timestamp=f"{as_of_date}T12:00:00Z",
    )


def _emit_summary(result: dict[str, Any], mode: str) -> None:
    print(
        f"DISPATER Enterprise Shield V35 (dataset={result['dataset']} · role={result['role']} · mode={mode})"
    )
    if "self_rea" in result:
        sr = result["self_rea"]
        print(
            f"[SELF-REA] status={sr['status']} | aurex={sr['actual_module_count']}/{sr['approved_module_count']} | "
            f"allowlist={sr['dispater_web_allowlist_count']} | vendor_ok={sr['vendor_verified_count']} | vendor_err={len(sr['vendor_errors'])}"
        )
    if "monday_packet" in result:
        mp = result["monday_packet"]
        ow = mp["owner_summary"]
        bm = mp["checklists"]["billing_manager"]
        sf = mp["checklists"]["safety_dot_director"]
        print(
            f"[MONDAY] status={ow['status']} | exposure=${ow['total_candidate_exposure_usd']} | "
            f"recovery=${ow['confirmed_recovery_usd']} | blocking_holds={ow['blocking_hold_count']} | "
            f"billing_items={bm['item_count']} | dot_safety_items={sf['open_item_count']}"
        )
    if "rbac" in result:
        rb = result["rbac"]
        print(
            f"[RBAC] role={rb['role']} | allow={rb['allow_count']} | deny={rb['deny_count']} | "
            f"default={rb['default_effect']} | deny_override={rb['deny_override']}"
        )
    if "backup_verification" in result:
        bv = result["backup_verification"]
        print(
            f"[BACKUP] status={bv['status']} | encrypted={bv['encrypted']} | drill={bv['restore_drill_status']} | "
            f"reasons={','.join(bv['reasons']) or 'NONE'}"
        )
    if "update_verification" in result:
        uv = result["update_verification"]
        print(
            f"[UPDATE] status={uv['status']} | verified={uv['verified']} | reasons={','.join(uv['reasons']) or 'NONE'}"
        )
    locks = result["governance_locks"]
    print(f"SHA-256: {result['report_sha256']}")
    print(
        f"Locks: PRODUCTION={locks['PRODUCTION']} | FINANCIAL_AUTHORITY={locks['FINANCIAL_AUTHORITY']} | "
        f"COMPLIANCE_AUTHORITY={locks['COMPLIANCE_AUTHORITY']} | LIVE_INFERENCE={locks['LIVE_INFERENCE']} | "
        f"MNEMOSYNE_TIER2={locks['MNEMOSYNE_TIER2']} | STATUS={locks['STATUS']} | "
        f"RECOVERY=${locks['CONFIRMED_RECOVERY_USD']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dispater_enterprise_unix.py",
        description="Composable Unix CLI for Operation Enterprise Shield (V35).",
    )
    parser.add_argument(
        "--mode",
        choices=("self-rea", "monday-packet", "rbac-check", "backup-verify", "update-verify", "all"),
        default="all",
        help="Execution mode (default: all)",
    )
    parser.add_argument(
        "--dataset",
        default="basin_ridge",
        choices=IRON_LEDGER_ALLOWED_DATASETS,
        help="Dataset name (default: basin_ridge)",
    )
    parser.add_argument(
        "--role",
        default="owner_admin",
        choices=LOCAL_RBAC_ROLES,
        help="Local RBAC role (default: owner_admin)",
    )
    parser.add_argument(
        "--format",
        dest="out_format",
        choices=("json", "typst", "summary"),
        default="json",
        help="Output format (default: json)",
    )
    parser.add_argument(
        "--as-of-date",
        default="2026-10-15",
        help="Explicit ISO date YYYY-MM-DD (default: 2026-10-15)",
    )
    args = parser.parse_args(argv)

    try:
        result: dict[str, Any] = {
            "schema": "valexii.cli.enterprise_shield.v1",
            "mode": args.mode,
            "dataset": args.dataset,
            "role": args.role,
            "as_of_date": args.as_of_date,
            "governance_locks": {
                "PRODUCTION": "HOLD",
                "FINANCIAL_AUTHORITY": "NONE",
                "COMPLIANCE_AUTHORITY": "NONE",
                "LIVE_INFERENCE": "HOLD",
                "MNEMOSYNE_TIER2": "LOCKED",
                "PERMITTED_EFFECT": "NONE",
                "STATUS": "ADVISORY_ONLY",
                "CONFIRMED_RECOVERY_USD": "0.00",
            },
            "intake_adapter_hooks": build_intake_shield_adapter_hooks()["hooks"],
        }
        hold_required = False
        monday_typst: str | None = None

        if args.mode in ("self-rea", "all"):
            sr = _run_self_rea_check(ROOT)
            result["self_rea"] = sr
            if sr["status"] != "CLEAN":
                hold_required = True
        if args.mode in ("monday-packet", "all") or args.out_format == "typst":
            pkt = build_monday_morning_action_packet(dataset=args.dataset, as_of_date=args.as_of_date)
            monday_typst = pkt["typst_document"]
            result["monday_packet"] = pkt
            if pkt["owner_summary"]["action_required"]:
                hold_required = True
        if args.mode in ("rbac-check", "all"):
            rb = build_local_rbac_matrix(args.role)
            result["rbac"] = rb
        if args.mode in ("backup-verify", "all"):
            bv = _default_backup_check(args.dataset, args.as_of_date)
            result["backup_verification"] = bv
            if not bv["verified"]:
                hold_required = True
        if args.mode in ("update-verify", "all"):
            uv = _default_update_check(args.as_of_date)
            result["update_verification"] = uv
            if not uv["verified"]:
                hold_required = True

        result["hold_or_action_required"] = hold_required
        result["report_sha256"] = _canonical_sha256(result)
    except Exception as exc:
        _eprint(f"error: {exc}")
        return EXIT_ERROR

    try:
        if args.out_format == "typst":
            if monday_typst is None:
                raise ValueError("Typst output requires monday-packet data")
            print(monday_typst, end="")
        elif args.out_format == "json":
            print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
        else:
            _emit_summary(result, args.mode)
    except Exception as exc:
        _eprint(f"output error: {exc}")
        return EXIT_ERROR

    _eprint(
        f"ok mode={args.mode} dataset={args.dataset} role={args.role} "
        f"hold_or_action={hold_required} sha256={result['report_sha256'][:12]}"
    )
    return EXIT_HOLD_OR_ACTION_REQUIRED if hold_required else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
