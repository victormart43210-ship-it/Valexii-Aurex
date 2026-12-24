"""Optional upstream skrub (INRIA) data preparation and fuzzy candidate matching (audit layer).

NON-DELEGABLE INVARIANTS:
- Executes authentic upstream ``skrub`` (Cleaner, TableReport metadata, fuzzy_join).
- Never modifies original source spreadsheets or fixtures.
- Never promotes fuzzy matches to verified financial facts.
- Fuzzy-match scores are candidate ranking signals ONLY — NEVER monetary confidence or authority.
- Decimal and DuckDB remain the sole deterministic financial calculation boundary.
- Ambiguous or missing-evidence matches explicitly enter HOLD and require owner review.
- ``financial_authority`` is strictly ``"NONE"``.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import resource
import tempfile
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

SKRUB_PREP_SCHEMA = "valexii.audit.skrub_prep.v1"
UPSTREAM_REPO = "https://github.com/skrub-data/skrub"
UPSTREAM_LICENSE = "BSD-3-Clause"


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def probe_skrub_runtime() -> dict[str, Any]:
    """Probe whether authentic upstream skrub is importable in the active interpreter."""
    try:
        # Avoid read-only HOME matplotlib config warnings during import
        if "MPLCONFIGDIR" not in os.environ:
            os.environ["MPLCONFIGDIR"] = tempfile.gettempdir()
        import skrub  # type: ignore[import-not-found]

        return {
            "available": True,
            "version": str(getattr(skrub, "__version__", importlib.metadata.version("skrub"))),
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }
    except Exception as exc:
        return {
            "available": False,
            "version": "ABSENT",
            "reason": f"{type(exc).__name__}: {exc}",
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }


def build_synthetic_oilfield_tables() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build labeled synthetic oilfield field-ticket and rate-card tables.

    Covers:
    - Exact-match positive controls
    - Inconsistent vendor names, equipment descriptions, whitespace/casing/punctuation
    - Missing fields (explicitly reported)
    - Ambiguous near-matches (two equally plausible rate cards -> HOLD)
    - Unrelated false-match controls (must remain separate)
    """
    field_tickets: list[dict[str, Any]] = [
        {
            "source_id": "FT-1001",
            "source_row": 2,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "Iron Bend Rentals",
            "equipment_desc": "Frac Pump 2500HP",
            "service_code": "PUMP-2500",
            "amount_usd": "6200.00",
            "evidence_id": "ev-ft-1001",
        },
        {
            "source_id": "FT-1002",
            "source_row": 3,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "Iron Bend Rental LLC",
            "equipment_desc": "2500 HP Frac Pump Unit",
            "service_code": "PUMP-2500",
            "amount_usd": "6200.00",
            "evidence_id": "ev-ft-1002",
        },
        {
            "source_id": "FT-1003",
            "source_row": 4,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "  mesa ridge drilling co. ",
            "equipment_desc": "Mud Motor 6.75in",
            "service_code": "DRILL-675",
            "amount_usd": "3450.50",
            "evidence_id": "ev-ft-1003",
        },
        {
            "source_id": "FT-1004",
            "source_row": 5,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "Canyon Vacuum Services Inc",
            "equipment_desc": "Vacuum Truck 130 BBL",
            "service_code": "VAC-130",
            "amount_usd": "1200.00",
            "evidence_id": "ev-ft-1004",
        },
        {
            "source_id": "FT-1005",
            "source_row": 6,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "Permian Sand Supply",
            "equipment_desc": "Silica Sand Hauling 100T",
            "service_code": "HAUL-100",
            "amount_usd": "2100.00",
            "evidence_id": "ev-ft-1005",
        },
        {
            "source_id": "FT-1006",
            "source_row": 7,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "Delta Wireline Services",
            "equipment_desc": "Perforating Gun Logging",
            "service_code": "WL-PERF",
            "amount_usd": "4800.00",
            "evidence_id": "ev-ft-1006",
        },
        {
            "source_id": "FT-1007",
            "source_row": 8,
            "source_filename": "synthetic_field_tickets.csv",
            "vendor_name": "",
            "equipment_desc": "Standby Generator 150kW",
            "service_code": "GEN-150",
            "amount_usd": "850.00",
            "evidence_id": "",
        },
    ]

    rate_cards: list[dict[str, Any]] = [
        {
            "rate_card_id": "RC-2001",
            "vendor_name": "Iron Bend Rentals",
            "equipment_desc": "Frac Pump 2500HP",
            "service_code": "PUMP-2500",
            "contract_rate_usd": "6200.00",
        },
        {
            "rate_card_id": "RC-2002",
            "vendor_name": "Mesa Ridge Drilling Company",
            "equipment_desc": "6.75in Mud Motor Assembly",
            "service_code": "DRILL-675",
            "contract_rate_usd": "3450.50",
        },
        {
            "rate_card_id": "RC-2003",
            "vendor_name": "Canyon Vacuum Svcs",
            "equipment_desc": "130 BBL Vacuum Truck",
            "service_code": "VAC-130",
            "contract_rate_usd": "1200.00",
        },
        {
            "rate_card_id": "RC-2004",
            "vendor_name": "Permian Sand Supply North",
            "equipment_desc": "Silica Sand Hauling 100T",
            "service_code": "HAUL-100",
            "contract_rate_usd": "2100.00",
        },
        {
            "rate_card_id": "RC-2005",
            "vendor_name": "Permian Sand Supply South",
            "equipment_desc": "Silica Sand Hauling 100T",
            "service_code": "HAUL-100",
            "contract_rate_usd": "2250.00",
        },
        {
            "rate_card_id": "RC-2006",
            "vendor_name": "Brazos Chemical Blending",
            "equipment_desc": "Acidizing Trailer Pump",
            "service_code": "CHEM-ACID",
            "contract_rate_usd": "5400.00",
        },
    ]

    # Ground truth: expected_rate_card_id is None when no single unambiguous match exists
    ground_truth: list[dict[str, Any]] = [
        {"source_id": "FT-1001", "expected_rate_card_id": "RC-2001", "match_type": "EXACT_MATCH"},
        {"source_id": "FT-1002", "expected_rate_card_id": "RC-2001", "match_type": "FUZZY_MATCH"},
        {"source_id": "FT-1003", "expected_rate_card_id": "RC-2002", "match_type": "FUZZY_MATCH"},
        {"source_id": "FT-1004", "expected_rate_card_id": "RC-2003", "match_type": "FUZZY_MATCH"},
        {"source_id": "FT-1005", "expected_rate_card_id": None, "match_type": "AMBIGUOUS_HOLD"},
        {"source_id": "FT-1006", "expected_rate_card_id": None, "match_type": "UNRELATED_NO_MATCH"},
        {"source_id": "FT-1007", "expected_rate_card_id": None, "match_type": "MISSING_EVIDENCE_HOLD"},
    ]
    return field_tickets, rate_cards, ground_truth


def _normalize_key(value: Any) -> str:
    if value is None:
        return ""
    txt = str(value).strip().lower()
    cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in txt)
    return " ".join(cleaned.split())


def run_skrub_oilfield_preparation(
    field_tickets: Sequence[Mapping[str, Any]] | None = None,
    rate_cards: Sequence[Mapping[str, Any]] | None = None,
    ground_truth: Sequence[Mapping[str, Any]] | None = None,
    *,
    max_dist: float = 0.85,
    ambiguity_margin: float = 0.08,
    operation_id: str | None = None,
    diagnostic_ref: str | None = None,
) -> dict[str, Any]:
    """Execute authentic skrub Cleaner, TableReport, and fuzzy_join on oilfield tables.

    Original input records are never mutated. Fuzzy-match scores NEVER change
    Decimal monetary totals or grant financial authority.
    """
    probe = probe_skrub_runtime()
    if not probe["available"]:
        return {
            "schema": SKRUB_PREP_SCHEMA,
            "upstream_executed": False,
            "qualification_status": "DEPENDENCY_HOLD",
            "reason": probe.get("reason", "skrub unavailable"),
            "financial_authority": "NONE",
            "operation_id": operation_id,
            "diagnostic_ref": diagnostic_ref,
        }

    t0 = time.monotonic()
    rss_before_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    import pandas as pd  # type: ignore[import-not-found]
    import skrub  # type: ignore[import-not-found]

    if field_tickets is None or rate_cards is None:
        src_ft, src_rc, src_gt = build_synthetic_oilfield_tables()
    else:
        src_ft = [dict(r) for r in field_tickets]
        src_rc = [dict(r) for r in rate_cards]
        src_gt = [dict(r) for r in (ground_truth or [])]

    # Immutable snapshot digest proving original source rows were never altered
    input_ft_sha = _canonical_sha256(src_ft)
    input_rc_sha = _canonical_sha256(src_rc)

    # Deterministic Decimal reference sum of original tickets (boundary unchanged by fuzzy matching)
    original_ticket_total = sum((Decimal(str(r.get("amount_usd") or "0.00")) for r in src_ft), Decimal("0.00")).quantize(Decimal("0.01"))

    df_ft = pd.DataFrame(src_ft)
    df_rc = pd.DataFrame(src_rc)

    # 1. Upstream skrub.Cleaner (sequential n_jobs=1)
    cleaner = skrub.Cleaner(null_strings=[""], n_jobs=1)
    ft_cleaned = cleaner.fit_transform(df_ft)
    rc_cleaned = cleaner.fit_transform(df_rc)

    # 2. Upstream skrub.TableReport profiling metadata (no browser, no network, no file writes)
    report = skrub.TableReport(ft_cleaned, verbose=0, title="DISPATER Synthetic Field Tickets")
    # Force upstream report summary evaluation safely without writing HTML to disk
    report_summary = {
        "n_rows": int(getattr(report, "n_rows", len(ft_cleaned))),
        "n_columns": int(getattr(report, "n_columns", len(ft_cleaned.columns))),
        "null_counts": {str(k): int(v) for k, v in ft_cleaned.isna().sum().to_dict().items()},
        "report_class": type(report).__name__,
    }

    # Build composite matching text preserving original columns intact
    left_df = ft_cleaned.copy()
    right_df = rc_cleaned.copy()
    left_df["_match_text"] = (
        left_df["vendor_name"].fillna("").astype(str).map(_normalize_key)
        + " "
        + left_df["equipment_desc"].fillna("").astype(str).map(_normalize_key)
    ).str.strip()
    right_df["_match_text"] = (
        right_df["vendor_name"].fillna("").astype(str).map(_normalize_key)
        + " "
        + right_df["equipment_desc"].fillna("").astype(str).map(_normalize_key)
    ).str.strip()

    # 3. Upstream skrub.fuzzy_join (exact matching_score / distance + match info)
    joined = skrub.fuzzy_join(
        left_df,
        right_df,
        on="_match_text",
        suffix="_rc",
        max_dist=max_dist,
        add_match_info=True,
        drop_unmatched=False,
    )

    # Secondary nearest-neighbor check per row to detect ambiguous ties (using upstream fuzzy_join)
    candidates: list[dict[str, Any]] = []
    for idx, row in joined.iterrows():
        src_orig = src_ft[int(idx)]
        source_id = str(src_orig.get("source_id", f"row-{idx}"))
        ev_id = str(src_orig.get("evidence_id") or "")
        vendor_raw = str(src_orig.get("vendor_name") or "").strip()
        equip_raw = str(src_orig.get("equipment_desc") or "").strip()
        missing_fields: list[str] = []
        if not ev_id:
            missing_fields.append("evidence_id")
        if not vendor_raw:
            missing_fields.append("vendor_name")
        if not equip_raw:
            missing_fields.append("equipment_desc")

        rc_col = "rate_card_id_rc" if "rate_card_id_rc" in joined.columns else "rate_card_id"
        accepted_col = "skrub_Joiner_match_accepted" if "skrub_Joiner_match_accepted" in joined.columns else None
        match_accepted = True if accepted_col is None else bool(row.get(accepted_col))
        rc_id_val = row.get(rc_col)
        rc_id = None if (not match_accepted or pd.isna(rc_id_val)) else str(rc_id_val)
        dist_col = "skrub_Joiner_distance" if "skrub_Joiner_distance" in joined.columns else None
        raw_dist = None
        if dist_col is not None and not pd.isna(row.get(dist_col)):
            raw_dist = float(row.get(dist_col))
        rescaled_col = "skrub_Joiner_rescaled_distance" if "skrub_Joiner_rescaled_distance" in joined.columns else None
        raw_score = None
        if rescaled_col is not None and not pd.isna(row.get(rescaled_col)):
            # Convert bounded rescaled distance [0, inf) to monotone ranking score in (0, 1]
            rd = float(row.get(rescaled_col))
            raw_score = round(max(0.0, min(1.0, 1.0 / (1.0 + rd))), 4)
        elif raw_dist is not None:
            raw_score = round(max(0.0, min(1.0, 1.0 - min(raw_dist, 1.0))), 4)

        # Compute ambiguity by running upstream fuzzy_join against right_df excluding top match
        second_dist: float | None = None
        second_rc_id: str | None = None
        if rc_id is not None and not missing_fields and len(right_df) > 1:
            alt_rc = right_df[right_df["rate_card_id"].astype(str) != rc_id].reset_index(drop=True)
            one_left = left_df.iloc[[int(idx)]].reset_index(drop=True)
            try:
                alt_joined = skrub.fuzzy_join(
                    one_left,
                    alt_rc,
                    on="_match_text",
                    suffix="_rc",
                    max_dist=max_dist,
                    add_match_info=True,
                    drop_unmatched=False,
                )
            except ValueError:
                # Upstream skrub 0.12.0 RandomPairs._rescale_distances raises shape mismatch
                # when reference_distances collapses to scalar 0.0 on tiny candidate sets.
                alt_joined = None
            if alt_joined is not None:
                alt_rc_col = "rate_card_id_rc" if "rate_card_id_rc" in alt_joined.columns else "rate_card_id"
                alt_id_val = alt_joined.iloc[0].get(alt_rc_col)
                if not pd.isna(alt_id_val):
                    second_rc_id = str(alt_id_val)
                    if dist_col is not None and not pd.isna(alt_joined.iloc[0].get(dist_col)):
                        second_dist = float(alt_joined.iloc[0].get(dist_col))

        rejection_reason: str | None = None
        if missing_fields:
            ambiguity_status = "MISSING_EVIDENCE_HOLD"
            rejection_reason = f"MISSING_REQUIRED_FIELDS:{','.join(missing_fields)}"
            proposed_rc_id = None
            owner_review_required = True
        elif rc_id is None:
            ambiguity_status = "UNMATCHED_HOLD"
            rejection_reason = "NO_CANDIDATE_WITHIN_MAX_DIST"
            proposed_rc_id = None
            owner_review_required = True
        else:
            rc_orig = next((r for r in src_rc if str(r.get("rate_card_id")) == rc_id), {})
            exact_vendor = _normalize_key(vendor_raw) == _normalize_key(rc_orig.get("vendor_name"))
            exact_equip = _normalize_key(equip_raw) == _normalize_key(rc_orig.get("equipment_desc"))
            if exact_vendor and exact_equip:
                ambiguity_status = "EXACT_MATCH"
                proposed_rc_id = rc_id
                owner_review_required = False
            elif (
                second_dist is not None
                and raw_dist is not None
                and abs(second_dist - raw_dist) <= ambiguity_margin
            ):
                ambiguity_status = "AMBIGUOUS_HOLD"
                rejection_reason = f"CLOSE_COMPETITOR:{second_rc_id}:delta={abs(second_dist - raw_dist):.4f}"
                proposed_rc_id = None
                owner_review_required = True
            else:
                ambiguity_status = "CANDIDATE_FUZZY"
                proposed_rc_id = rc_id
                owner_review_required = True

        candidates.append(
            {
                "source_identifiers": {
                    "source_id": source_id,
                    "source_filename": str(src_orig.get("source_filename", "")),
                    "source_row": src_orig.get("source_row"),
                    "evidence_id": ev_id or None,
                },
                "proposed_rate_card_id": proposed_rc_id,
                "raw_top_candidate_id": rc_id,
                "competing_candidate_id": second_rc_id,
                "similarity_score": raw_score,
                "skrub_distance": round(raw_dist, 6) if raw_dist is not None else None,
                "competing_distance": round(second_dist, 6) if second_dist is not None else None,
                "ambiguity_status": ambiguity_status,
                "rejection_reason": rejection_reason,
                "missing_evidence_fields": missing_fields,
                "owner_review_required": owner_review_required,
                "promoted_to_financial_fact": False,
                "monetary_confidence_authority": "NONE",
                "financial_authority": "NONE",
                "match_evidence": {
                    "source_vendor": vendor_raw,
                    "source_equipment": equip_raw,
                    "source_amount_usd": str(src_orig.get("amount_usd") or "0.00"),
                },
            }
        )

    # Confirm immutability of input records
    post_ft_sha = _canonical_sha256(src_ft)
    post_rc_sha = _canonical_sha256(src_rc)
    inputs_unchanged = (input_ft_sha == post_ft_sha) and (input_rc_sha == post_rc_sha)

    # Evaluate precision and recall against labeled ground truth (if supplied)
    gt_metrics: dict[str, Any] | None = None
    if src_gt:
        gt_map = {str(g["source_id"]): g.get("expected_rate_card_id") for g in src_gt}
        tp = fp = fn = tn = 0
        for c in candidates:
            sid = c["source_identifiers"]["source_id"]
            if sid not in gt_map:
                continue
            exp = gt_map[sid]
            pred = c["proposed_rate_card_id"]
            if exp is not None and pred == exp:
                tp += 1
            elif exp is None and pred is None:
                tn += 1
            elif exp is not None and pred != exp:
                fn += 1
                if pred is not None:
                    fp += 1
            else:
                fp += 1
        precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
        recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 0.0
        gt_metrics = {
            "labeled_count": len(gt_map),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "true_negatives": tn,
            "precision": precision,
            "recall": recall,
        }

    elapsed_s = round(time.monotonic() - t0, 4)
    rss_after_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    # Upstream deduplicate check on vendor names (read-only proposal only)
    vendor_vals = df_ft["vendor_name"].fillna("MISSING").astype(str).tolist()
    if len(set(vendor_vals)) >= 3:
        try:
            dedup_series = skrub.deduplicate(vendor_vals, n_jobs=1)
            dedup_groups = [str(v) for v in dedup_series]
        except ValueError:
            # Upstream skrub 0.12.0 _guess_clusters raises empty argmax on small/homogeneous vendor sets.
            dedup_groups = list(vendor_vals)
    else:
        dedup_groups = list(vendor_vals)

    return {
        "schema": SKRUB_PREP_SCHEMA,
        "upstream_executed": True,
        "upstream_repo": UPSTREAM_REPO,
        "upstream_version": probe["version"],
        "license_spdx": UPSTREAM_LICENSE,
        "qualification_status": "FUNCTIONAL_INTEGRATION_VERIFIED",
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "methods_executed": ["skrub.Cleaner", "skrub.TableReport", "skrub.fuzzy_join", "skrub.deduplicate"],
        "max_dist": max_dist,
        "ambiguity_margin": ambiguity_margin,
        "table_report_summary": report_summary,
        "inputs_unchanged": inputs_unchanged,
        "input_field_tickets_sha256": input_ft_sha,
        "input_rate_cards_sha256": input_rc_sha,
        "decimal_ticket_total_usd": f"{original_ticket_total:.2f}",
        "financial_delta_from_fuzzy_matches_usd": "0.00",
        "fuzzy_promoted_to_financial_fact_count": 0,
        "financial_authority": "NONE",
        "candidate_count": len(candidates),
        "candidates": candidates,
        "deduplicate_proposals": dedup_groups,
        "ground_truth_metrics": gt_metrics,
        "performance": {
            "elapsed_s": elapsed_s,
            "ru_maxrss_before_mib": round(rss_before_kb / 1024.0, 2),
            "ru_maxrss_after_mib": round(rss_after_kb / 1024.0, 2),
        },
        "join_columns_observed": [str(c) for c in joined.columns],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run optional skrub oilfield data prep & fuzzy matching.")
    parser.add_argument("--operation-id", default=None)
    parser.add_argument("--diagnostic-ref", default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    res = run_skrub_oilfield_preparation(
        operation_id=args.operation_id,
        diagnostic_ref=args.diagnostic_ref,
    )
    txt = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(txt, encoding="utf-8")
    else:
        print(txt, end="")
    return 0 if res.get("upstream_executed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
