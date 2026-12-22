"""DISPATER Industrial Revenue Intelligence & Audit Reconciliation Engine.

Implements deterministic, decimal-safe operational revenue reconciliation,
equipment ticket matching, approved rate schedule verification, SHA-256 evidence
digest generation, CSV formula-injection defenses, and canonical 5-step XAELI findings
(NOW -> CHANGED -> NEXT -> WHY -> PROOF).

NON-DELEGABLE CONSTRAINTS:
- No automatic billing, payment execution, invoice modification, or customer account changes.
- All detected discrepancies are candidates for human review (HUMAN_REVIEW_REQUIRED).
- Potential exposure is NOT confirmed recovery or realized savings.
- The system may never be its own sole witness.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

SCHEMA = "dispater.synthetic.revenue_intelligence.v1"
MAX_FIELD_LEN = 256
SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
# Exposure classes: potential_* and unverified are candidates only; none is recovered revenue.
UNDERBILLING = "POTENTIAL_UNDERBILLING"
OVERBILLING = "POTENTIAL_OVERBILLING"
DUPLICATE_EXPENSE = "POTENTIAL_DUPLICATE_EXPENSE"
VENDOR_FIELDS = ("entry_id", "vendor_id", "invoice_number", "date", "purchase_order", "amount", "kind")
ADJUSTMENT_FIELDS = ("adjustment_id", "invoice_id", "kind", "amount", "reason")
UNVERIFIED = "UNVERIFIED_EXPOSURE"
QUALIFICATION = {
    "DUPLICATE_VENDOR_INVOICE": "SUSPECTED_DISCREPANCY",
    "VENDOR_INVOICE_UNRESOLVED": "INSUFFICIENT_EVIDENCE",
    "UNBILLED_JOB": "SUSPECTED_DISCREPANCY",
    "RATE_MISMATCH": "SUSPECTED_DISCREPANCY",
    "RATE_UNVERIFIED": "INSUFFICIENT_EVIDENCE",
    "AMBIGUOUS_RATE": "INSUFFICIENT_EVIDENCE",
    "DUPLICATE_INVOICE_UNRESOLVED": "INSUFFICIENT_EVIDENCE",
    "ORPHAN_INVOICE": "INSUFFICIENT_EVIDENCE",
    "ORPHAN_PAYMENT": "INSUFFICIENT_EVIDENCE",
    "PAID_STATUS_UNRECONCILED": "STATUS_INCONSISTENCY",
    "STATUS_UNRECONCILED": "STATUS_INCONSISTENCY",
    "OVERPAYMENT": "STATUS_INCONSISTENCY",
    "PARTIAL_PAYMENT": "STATUS_INCONSISTENCY",
    "OVERDUE_BALANCE": "INSUFFICIENT_EVIDENCE",
    "PAYMENT_MISMATCH": "INSUFFICIENT_EVIDENCE",
    "SPLIT_OR_DUPLICATE_PAYMENT_UNRESOLVED": "INSUFFICIENT_EVIDENCE",
    "EQUIPMENT_HOURS_MISMATCH": "SUSPECTED_DISCREPANCY",
    "LABOR_HOURS_MISMATCH": "SUSPECTED_DISCREPANCY",
    "EQUIPMENT_HOURS_UNPRICED": "INSUFFICIENT_EVIDENCE",
    "HOURS_EVIDENCE_MISSING": "INSUFFICIENT_EVIDENCE",
    "HOURS_SOURCE_CONFLICT": "INSUFFICIENT_EVIDENCE",
    "UNBILLED_EQUIPMENT": "SUSPECTED_DISCREPANCY",
    "UNBILLED_LABOR": "SUSPECTED_DISCREPANCY",
    "MISAPPLIED_PAYMENT": "INSUFFICIENT_EVIDENCE",
    "DUPLICATE_FIELD_TICKET": "INSUFFICIENT_EVIDENCE",
    "DUPLICATE_LABOR_RECORD": "INSUFFICIENT_EVIDENCE",
    "OVERTIME_UNPRICED": "INSUFFICIENT_EVIDENCE",
    "UNBILLED_STORAGE_DAYS": "SUSPECTED_DISCREPANCY",
    "STORAGE_OVERBILLED": "SUSPECTED_DISCREPANCY",
    "INCORRECT_AFTER_HOURS_SURCHARGE": "SUSPECTED_DISCREPANCY",
    "ADDON_UNVERIFIED": "INSUFFICIENT_EVIDENCE",
    "DISPUTED_CHARGE": "INSUFFICIENT_EVIDENCE",
    "DEPOSIT_RECONCILIATION_GAP": "INSUFFICIENT_EVIDENCE",
}
# When receivables are separated from discrepancies, open partially paid or overdue
# balances are tracked in outstanding_receivables_usd rather than status inconsistencies.
RECEIVABLE_SEPARATED_QUALIFICATION = {
    "PARTIAL_PAYMENT": "INSUFFICIENT_EVIDENCE",
    "OVERDUE_BALANCE": "INSUFFICIENT_EVIDENCE",
}
MAX_STORAGE_DAYS = 3650
_UNBILLED_CODES = frozenset({"UNBILLED_JOB", "UNBILLED_EQUIPMENT", "UNBILLED_LABOR"})
# Lowercase lookalikes only. This does not merge records. It only refuses to
# treat a confusable id as proof that two events are different customers.
_LOOKALIKE = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "у": "y",
        "х": "x",
        "і": "i",
        "ј": "j",
        "ѕ": "s",
        "һ": "h",
        "α": "a",
        "ε": "e",
        "ι": "i",
        "ο": "o",
    }
)


class InvalidSnapshot(ValueError):
    """Reject a malformed, invalid, or non-synthetic audit payload."""


def digest(value: object) -> str:
    """Compute deterministic SHA-256 hash of a JSON-serializable object."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def sanitize_formula_field(val: str) -> str:
    """Neutralize spreadsheet formula injection characters (=, +, -, @, tab, CR)."""
    if not val:
        return val
    if val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def parse_money(value: str) -> Decimal:
    """Parse nonnegative 2-decimal USD currency amount securely."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", value):
        raise InvalidSnapshot(f"invalid nonnegative USD amount: {value!r}")
    try:
        amt = Decimal(value)
        return amt.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError) as exc:
        raise InvalidSnapshot(f"invalid decimal amount: {value!r}") from exc


def _exact_cents(amount: Decimal) -> int:
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise InvalidSnapshot("amount must be exact Decimal cents")
    return int(cents)


def reconcile_cents(expected_cents: int, received_cents: int) -> dict[str, Any]:
    """Recovered exact-cent sale reconciliation. Historical semantics, rewritten.

    Recovery file ``01_reconciliation.py`` required exact ``int`` cents (``bool``
    and ``float`` rejected by the ``type(...) is int`` test) and rejected
    negatives. The same guard is kept, with ``Decimal`` amounts converted to
    exact cents by :func:`reconcile_money` before this primitive is called.
    ``status`` is ``matched`` when the difference is zero, ``short`` when less
    was received than expected, and ``over`` when more was received.
    """
    if type(expected_cents) is not int or type(received_cents) is not int:
        raise TypeError("exact integer cents required")
    if expected_cents < 0 or received_cents < 0:
        raise ValueError("negative cents are not an amount")
    difference = received_cents - expected_cents
    return {
        "expected_cents": expected_cents,
        "received_cents": received_cents,
        "difference_cents": difference,
        "status": "matched" if difference == 0 else "short" if difference < 0 else "over",
    }


def reconcile_money(expected_usd: str, received_usd: str) -> dict[str, Any]:
    """Decimal-money form of :func:`reconcile_cents`.

    Both sides must satisfy :func:`parse_money` (nonnegative, at most two
    decimal places, no exponent, no sign). Floats, bools, and fractional cents
    are rejected, never rounded into existence.
    """
    expected = parse_money(expected_usd)
    received = parse_money(received_usd)
    result = reconcile_cents(_exact_cents(expected), _exact_cents(received))
    return {
        **result,
        "expected_usd": f"{expected:.2f}",
        "received_usd": f"{received:.2f}",
        "difference_usd": f"{received - expected:.2f}",
    }


def parse_date(value: str) -> date:
    """Parse ISO YYYY-MM-DD date."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise InvalidSnapshot(f"date must be ISO YYYY-MM-DD: {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidSnapshot(f"invalid date value: {value!r}") from exc


def _validate_rows(
    payload: dict[str, Any], key: str, required_fields: set[str], max_rows: int = 2000
) -> list[dict[str, Any]]:
    rows = payload.get(key)
    if not isinstance(rows, list):
        raise InvalidSnapshot(f"'{key}' must be a list of records")
    if len(rows) > max_rows:
        raise InvalidSnapshot(f"'{key}' exceeds record limit of {max_rows}")
    cleaned_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise InvalidSnapshot(f"'{key}[{idx}]' must be an object")
        missing = required_fields - set(row.keys())
        if missing:
            raise InvalidSnapshot(f"'{key}[{idx}]' missing required fields: {sorted(missing)}")
        cleaned: dict[str, Any] = {}
        for k, v in row.items():
            if not isinstance(v, str):
                raise InvalidSnapshot(f"'{key}[{idx}].{k}' must be a string")
            if len(v) > MAX_FIELD_LEN:
                raise InvalidSnapshot(f"'{key}[{idx}].{k}' exceeds {MAX_FIELD_LEN} characters")
            cleaned[k] = sanitize_formula_field(v.strip())
        cleaned_rows.append(cleaned)
    return cleaned_rows


def _optional_rows(payload: dict[str, Any], key: str, required_fields: set[str]) -> list[dict[str, Any]]:
    if key not in payload or payload[key] is None:
        return []
    return _validate_rows(payload, key, required_fields)


def _signed_payment(payment: dict[str, Any]) -> Decimal:
    kind = payment.get("kind", "PAYMENT")
    if kind not in ("PAYMENT", "REVERSAL"):
        raise InvalidSnapshot("payment kind must be PAYMENT or REVERSAL")
    amount = parse_money(payment["amount"])
    return -amount if kind == "REVERSAL" else amount


def _hours_amount(hours: Decimal, rate: Decimal) -> Decimal:
    return (hours * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def invoice_balances(
    invoices: list[dict[str, Any]], adjustments: list[dict[str, Any]]
) -> dict[str, Decimal]:
    """Apply documented post-billing credits/debits to receivables, never to cash or gross rates."""
    balances = {row["invoice_id"]: parse_money(row["amount"]) for row in invoices}
    _ensure_unique_ids(adjustments, "adjustment_id", "adjustments")
    for row in adjustments:
        key = row["invoice_id"]
        if key not in balances or row["kind"] not in ("CREDIT", "DEBIT") or not row["reason"]:
            raise InvalidSnapshot("adjustment needs a known invoice, CREDIT or DEBIT and a reason")
        amount = parse_money(row["amount"])
        balances[key] += -amount if row["kind"] == "CREDIT" else amount
    if any(value < 0 or value >= 1_000_000_000 for value in balances.values()):
        raise InvalidSnapshot("adjusted receivable is outside the supported amount range")
    return balances


def payment_classification(invoice: dict[str, Any], billed: Decimal, received: Decimal) -> str:
    """Age only from dated evidence. Never use today's date to replay an old ledger."""
    due = parse_date(invoice["due_date"]) if "due_date" in invoice else None
    as_of = parse_date(invoice["as_of"]) if "as_of" in invoice else None
    if received < 0 or received > billed:
        return "PAYMENT_MISMATCH"
    if invoice["status"] == "paid":
        return "SETTLED" if received == billed else "PAID_SHORTFALL"
    if received == billed:
        return "PAYMENT_MISMATCH" if billed else "SETTLED"
    if invoice["status"] == "disputed":
        return "HOLD"
    return "OVERDUE" if due and as_of and due < as_of else "OUTSTANDING"


def _covering_rates(
    rates: list[dict[str, Any]], customer: str, service: str, job_date: date
) -> list[dict[str, Any]]:
    """Rates in force on the job date. A successor with ``supersedes`` retires only that prior rate."""
    covering = [
        rate
        for rate in rates
        if rate["customer_id"] == customer
        and rate["service_code"] == service
        and parse_date(rate["start"]) <= job_date <= parse_date(rate["end"])
    ]
    inactive: set[str] = set()
    for successor in covering:
        previous = successor.get("supersedes", "")
        if previous and parse_date(successor["start"]) <= job_date:
            inactive.add(str(previous))
    return [rate for rate in covering if rate["rate_id"] not in inactive]


def _duplicate_identity(rows: list[dict[str, Any]], id_field: str, date_field: str) -> bool:
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row[id_field], row[date_field])
        if key in seen:
            return True
        seen.add(key)
    return False


def dependent_finding_ids(report: dict[str, Any], superseded_record: dict[str, Any]) -> list[str]:
    """Findings whose evidence digest is exactly the superseded record. Unrelated findings stay."""
    target = digest(superseded_record)
    return [
        str(finding["finding_id"])
        for finding in report.get("findings", [])
        if any(item.get("record_sha256") == target for item in finding.get("evidence", []))
    ]


def _ensure_unique_ids(rows: list[dict[str, Any]], id_key: str, context: str) -> None:
    seen: set[str] = set()
    for row in rows:
        val = row.get(id_key, "")
        if not val:
            raise InvalidSnapshot(f"{context}: '{id_key}' must not be empty")
        if val in seen:
            raise InvalidSnapshot(f"{context}: duplicate identifier '{val}' detected")
        seen.add(val)


class RevenueLeakageEngine:
    """Deterministic Revenue Leakage and Billing Exception Audit Engine."""

    def __init__(
        self, tenant_id: str = "default", *,
        separate_receivables: bool = False,
    ) -> None:
        self.tenant_id = tenant_id
        self.separate_receivables = separate_receivables

    def reconcile_records(self, dataset: dict[str, Any]) -> dict[str, Any]:
        """Reconcile jobs, invoices, approved rates, and payments deterministically."""
        if not isinstance(dataset, dict):
            raise InvalidSnapshot("Dataset must be a JSON object")

        if dataset.get("dataset_type") != "SYNTHETIC_ONLY":
            raise InvalidSnapshot("Only explicitly labeled SYNTHETIC_ONLY datasets are admitted")

        dataset_tenant = dataset.get("tenant_id", "default")
        if dataset_tenant != self.tenant_id:
            raise InvalidSnapshot(
                f"Tenant isolation mismatch: dataset tenant '{dataset_tenant}' != engine tenant '{self.tenant_id}'"
            )

        jobs = _validate_rows(
            dataset,
            "jobs",
            {"job_id", "customer_id", "service_code", "date"},
        )
        invoices = _validate_rows(
            dataset,
            "invoices",
            {"invoice_id", "job_id", "amount", "status"},
        )
        rates = _validate_rows(
            dataset,
            "rates",
            {"rate_id", "customer_id", "service_code", "start", "end", "amount"},
        )
        payments = _validate_rows(
            dataset,
            "payments",
            {"payment_id", "invoice_id", "amount"},
        )
        equipment = _optional_rows(
            dataset,
            "equipment",
            {"ticket_id", "job_id", "equipment_id", "service_date", "billable_hours", "standby_hours", "invoiced_hours"},
        )
        labor = _optional_rows(
            dataset,
            "labor",
            {"record_id", "job_id", "role", "service_date", "approved_hours", "billed_hours"},
        )

        deposits = _optional_rows(dataset, "deposits", {"deposit_id", "amount", "date", "reference"})
        disputes = _optional_rows(dataset, "disputes", {"dispute_id", "invoice_id", "disputed_amount", "reason"})

        _ensure_unique_ids(jobs, "job_id", "jobs")
        _ensure_unique_ids(deposits, "deposit_id", "deposits")
        _ensure_unique_ids(disputes, "dispute_id", "disputes")
        _ensure_unique_ids(invoices, "invoice_id", "invoices")
        _ensure_unique_ids(rates, "rate_id", "rates")
        _ensure_unique_ids(payments, "payment_id", "payments")
        _ensure_unique_ids(equipment, "ticket_id", "equipment")
        _ensure_unique_ids(labor, "record_id", "labor")

        adjustments = _optional_rows(dataset, "adjustments", set(ADJUSTMENT_FIELDS))
        balances = invoice_balances(invoices, adjustments)
        by_invoice_adjustments: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in adjustments:
            by_invoice_adjustments[item["invoice_id"]].append(item)

        for inv in invoices:
            if inv["status"] not in ("open", "paid", "disputed"):
                raise InvalidSnapshot(f"Invalid invoice status: {inv['status']!r}")
            parse_money(inv["amount"])

        for j in jobs:
            parse_date(j["date"])

        for r in rates:
            s_date = parse_date(r["start"])
            e_date = parse_date(r["end"])
            if e_date < s_date:
                raise InvalidSnapshot(f"Rate end date precedes start date in rate {r['rate_id']}")
            parse_money(r["amount"])
            for field in ("standby_rate", "overtime_rate"):
                if field in r:
                    if r.get("unit") != "HOUR":
                        raise InvalidSnapshot(f"{field} requires an hourly rate")
                    parse_money(r[field])

        for ticket in equipment:
            parse_date(ticket["service_date"])
            for field in ("billable_hours", "standby_hours", "invoiced_hours"):
                parse_money(ticket[field])
        for record in labor:
            parse_date(record["service_date"])
            for field in ("approved_hours", "billed_hours", "overtime_hours"):
                parse_money(record.get(field, "0.00"))

        for p in payments:
            parse_money(p["amount"])

        for d in deposits:
            parse_money(d["amount"])
            parse_date(d["date"])

        for disp in disputes:
            parse_money(disp["disputed_amount"])

        by_job_invoices: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for inv in invoices:
            by_job_invoices[inv["job_id"]].append(inv)

        invoices_by_id = {inv["invoice_id"]: inv for inv in invoices}
        by_invoice_disputes: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for disp in disputes:
            if disp["invoice_id"] not in invoices_by_id:
                raise InvalidSnapshot(f"Dispute {disp['dispute_id']} references unknown invoice {disp['invoice_id']!r}")
            by_invoice_disputes[disp["invoice_id"]].append(disp)
        misapplied: list[dict[str, Any]] = []
        applicable_payments: list[dict[str, Any]] = []
        for payment in payments:
            declared_job = payment.get("job_id", "")
            invoice = invoices_by_id.get(payment["invoice_id"])
            if declared_job and invoice is not None and invoice["job_id"] != declared_job:
                misapplied.append(payment)
            else:
                applicable_payments.append(payment)
        by_invoice_payments: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for payment in applicable_payments:
            by_invoice_payments[payment["invoice_id"]].append(payment)
        equipment_by_job: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ticket in equipment:
            equipment_by_job[ticket["job_id"]].append(ticket)
        labor_by_job: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in labor:
            labor_by_job[record["job_id"]].append(record)

        findings: list[dict[str, Any]] = []
        totals = {UNDERBILLING: Decimal("0.00"), OVERBILLING: Decimal("0.00"), UNVERIFIED: Decimal("0.00")}
        withheld = Decimal("0.00")
        outstanding_receivables = Decimal("0.00")
        rate_mismatch_ids: set[str] = set()
        if "vendor_invoices" in dataset:
            postings = _validate_rows(dataset, "vendor_invoices", set(VENDOR_FIELDS))
            totals[DUPLICATE_EXPENSE] = self._check_vendor_invoices(postings, findings)

        job_ids = {j["job_id"] for j in jobs}
        invoice_ids = {inv["invoice_id"] for inv in invoices}
        orphan_ids = {inv["invoice_id"] for inv in invoices if inv["job_id"] not in job_ids}
        duplicate_ids = {
            inv["invoice_id"]
            for job_id, grouped in by_job_invoices.items()
            if job_id in job_ids and len(grouped) > 1
            for inv in grouped
        }

        # 1. Job-level evaluation
        for job in jobs:
            j_id = job["job_id"]
            cust_id = job["customer_id"]
            svc = job["service_code"]
            j_date = parse_date(job["date"])
            # Sorted so the withheld narrative does not depend on input row order.
            relevant_invoices = sorted(by_job_invoices[j_id], key=lambda i: str(i["invoice_id"]))

            active_rates = _covering_rates(rates, cust_id, svc, j_date)
            # An absent or ambiguous price is handled by the evidence findings below.
            if not relevant_invoices:
                if len(active_rates) == 1 and active_rates[0].get("unit") == "HOUR":
                    self._append_unbilled_hours(
                        findings, totals, job, active_rates[0], equipment_by_job[j_id], labor_by_job[j_id]
                    )
                elif len(active_rates) == 1:
                    potential_val = parse_money(active_rates[0]["amount"])
                    totals[UNDERBILLING] += potential_val
                    findings.append(
                        self._create_finding(
                            exposure_class=UNDERBILLING,
                            code="UNBILLED_JOB",
                            subject=j_id,
                            severity="HIGH",
                            records=[("job", job), ("rate", active_rates[0])],
                            exposure=potential_val,
                            now=f"Completed job {j_id} ({svc}) has no invoice record in the snapshot.",
                            changed=f"Job marked executed on {job['date']} without a generated billing reference.",
                            next_action="Review field completion log and draft invoice according to agreed schedule.",
                            why="Uninvoiced field work is a candidate underbilling, not confirmed leakage or recovered revenue.",
                            proof=f"Job payload digest: {digest(job)}",
                        )
                    )

            # Duplicate invoices. No field in this snapshot says which document supersedes another,
            # so the engine does not pick the lowest id or book the extras as overbilling.
            if len(relevant_invoices) > 1:
                conflict_total = sum((parse_money(inv["amount"]) for inv in relevant_invoices), Decimal("0.00"))
                withheld += conflict_total
                evidence_records = [("job", job)] + [("invoice", inv) for inv in relevant_invoices]
                amounts = ", ".join(f"{inv['invoice_id']}={inv['amount']}" for inv in relevant_invoices)
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="DUPLICATE_INVOICE_UNRESOLVED",
                        subject=j_id,
                        severity="CRITICAL",
                        records=evidence_records,
                        exposure=Decimal("0.00"),
                        now=(
                            f"Job {j_id} is referenced by {len(relevant_invoices)} invoices ({amounts}) "
                            f"totaling ${conflict_total}. Precedence is not established."
                        ),
                        changed="Conflicting bills were withheld from identified exposure instead of selecting a winner.",
                        next_action="Produce the authoritative invoice, correction, or void. Do not collect a guessed duplicate.",
                        why="Choosing the lowest invoice id would invent a legitimate bill and can inflate recoverable amounts.",
                        proof=f"Referenced invoice digests: {', '.join(digest(inv)[:16] for inv in relevant_invoices)}",
                    )
                )

            # Rate matching & reconciliation
            if len(active_rates) == 0:
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="RATE_UNVERIFIED",
                        subject=j_id,
                        severity="MEDIUM",
                        records=[("job", job)],
                        exposure=Decimal("0.00"),
                        now=f"No approved rate schedule found for job {j_id} ({cust_id}/{svc}).",
                        changed="No contract amount was assigned to this work.",
                        next_action="Obtain counter-signed rate schedule or master services agreement amendment.",
                        why="Unapproved rates cannot be defended in contract verification or tax review.",
                        proof=f"Job record digest: {digest(job)}",
                    )
                )
            elif len(active_rates) > 1:
                evidence_records = [("job", job)] + [("rate", r) for r in active_rates]
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="AMBIGUOUS_RATE",
                        subject=j_id,
                        severity="MEDIUM",
                        records=evidence_records,
                        exposure=Decimal("0.00"),
                        now=f"Multiple conflicting rate schedules active for job {j_id} on {job['date']}.",
                        changed=f"{len(active_rates)} overlapping rate definitions found for customer {cust_id}.",
                        next_action="Determine binding rate schedule precedence with account representative.",
                        why="Ambiguous pricing creates billing unpredictability and contract breach risk.",
                        proof=f"Overlapping rate digests: {', '.join(digest(r)[:16] for r in active_rates)}",
                    )
                )
            elif len(relevant_invoices) == 1 and active_rates[0].get("unit") == "HOUR":
                self._append_priced_hours(
                    findings,
                    totals,
                    job,
                    active_rates[0],
                    relevant_invoices[0],
                    equipment_by_job[j_id],
                    labor_by_job[j_id],
                    rate_mismatch_ids,
                )
            elif len(relevant_invoices) == 1:
                # Exactly 1 active flat rate and 1 invoice: test for rate discrepancy
                target_rate = active_rates[0]
                target_inv = relevant_invoices[0]
                if equipment_by_job[j_id] or labor_by_job[j_id]:
                    findings.append(
                        self._create_finding(
                            exposure_class=UNVERIFIED,
                            code="EQUIPMENT_HOURS_UNPRICED",
                            subject=j_id,
                            severity="MEDIUM",
                            records=[("job", job), ("invoice", target_inv)],
                            exposure=Decimal("0.00"),
                            now=f"Job {j_id} has hour records but the governing rate is not an hourly rate.",
                            changed="Hour tickets were not converted into a second dollar total.",
                            next_action="Attach an hourly rate or remove the hour tickets from this flat-rate job.",
                            why="Pricing the same job twice, once flat and once by the hour, inflates exposure.",
                            proof=f"Rate digest: {digest(target_rate)}",
                        )
                    )
                self._append_addon_charges(findings, totals, job, target_inv, rates, cust_id, j_date)
                billed_amt = parse_money(target_inv["amount"])
                expected_amt = parse_money(target_rate["amount"])
                diff = billed_amt - expected_amt
                if diff != Decimal("0.00"):
                    abs_diff = abs(diff)
                    exposure_class = UNDERBILLING if diff < 0 else OVERBILLING
                    totals[exposure_class] += abs_diff
                    rate_mismatch_ids.add(target_inv["invoice_id"])
                    findings.append(
                        self._create_finding(
                            exposure_class=exposure_class,
                            code="RATE_MISMATCH",
                            subject=target_inv["invoice_id"],
                            severity="HIGH" if abs_diff > Decimal("100.00") else "MEDIUM",
                            records=[("job", job), ("invoice", target_inv), ("rate", target_rate)],
                            exposure=abs_diff,
                            now=f"Invoice {target_inv['invoice_id']} billed ${billed_amt} vs approved rate of ${expected_amt} (delta ${diff:+}).",
                            changed=f"Discrepancy of ${abs_diff} detected between field rate schedule and billing line.",
                            next_action="Issue corrected invoice or credit memo reflecting approved master rate schedule.",
                            why="A rate difference is a candidate discrepancy, not confirmed leakage or a penalty.",
                            proof=f"Job SHA:{digest(job)[:12]}, Inv SHA:{digest(target_inv)[:12]}, Rate SHA:{digest(target_rate)[:12]}",
                        )
                    )

        # 2. Invoice-level evaluation (orphans & unreconciled payments)
        for inv in invoices:
            inv_id = inv["invoice_id"]
            if inv["job_id"] not in job_ids:
                totals[UNVERIFIED] += parse_money(inv["amount"])
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="ORPHAN_INVOICE",
                        subject=inv_id,
                        severity="HIGH",
                        records=[("invoice", inv)],
                        exposure=parse_money(inv["amount"]),
                        now=f"Invoice {inv_id} references non-existent job ID '{inv['job_id']}'.",
                        changed="Invoice billed without field operational equipment ticket backing.",
                        next_action="Locate valid job ticket or void orphan billing entry.",
                        why="Unbacked invoices fail external financial audits and revenue recognition standards.",
                        proof=f"Invoice payload digest: {digest(inv)}",
                    )
                )

            remaining_disputable = (
                Decimal("0.00")
                if inv_id in orphan_ids or inv_id in duplicate_ids or inv_id in rate_mismatch_ids
                else parse_money(inv["amount"])
            )
            for disp in by_invoice_disputes[inv_id]:
                # A dispute is a claim, not proof. Dollars already held by another finding on this
                # invoice are not counted again, and disputes never exceed the invoice amount.
                counted_dispute = min(parse_money(disp["disputed_amount"]), remaining_disputable)
                remaining_disputable -= counted_dispute
                totals[UNVERIFIED] += counted_dispute
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="DISPUTED_CHARGE",
                        subject=disp["dispute_id"],
                        severity="HIGH",
                        records=[("invoice", inv), ("dispute", disp)],
                        exposure=counted_dispute,
                        now=f"Dispute {disp['dispute_id']} on invoice {inv_id} claims ${disp['disputed_amount']}.",
                        changed="The disputed amount is held as unverified and is not treated as owed or as recovered.",
                        next_action="Assemble proof of service for human adjudication before any collection action.",
                        why="An unresolved dispute can neither be collected nor written off from this snapshot.",
                        proof=f"Dispute SHA:{digest(disp)[:12]}, Inv SHA:{digest(inv)[:12]}",
                    )
                )

            payments_for_inv = by_invoice_payments[inv_id]
            has_misapplied = any(item["invoice_id"] == inv_id for item in misapplied)
            if not payments_for_inv and has_misapplied:
                continue
            positive_misapplied = sum(
                (
                    amount
                    for amount in (
                        _signed_payment(item) for item in misapplied if item["invoice_id"] == inv_id
                    )
                    if amount > 0
                ),
                Decimal("0.00"),
            )
            total_paid = sum((_signed_payment(p) for p in payments_for_inv), Decimal("0.00"))
            billed = balances[inv_id]
            delta = total_paid - billed
            classification = payment_classification(inv, billed, total_paid)
            if (
                self.separate_receivables
                and classification in ("OUTSTANDING", "OVERDUE")
                and not has_misapplied
                and inv_id not in orphan_ids
                and inv_id not in duplicate_ids
                and not by_invoice_disputes[inv_id]
            ):
                outstanding_receivables += billed - total_paid
            code = None
            if inv["status"] == "paid" and delta != 0:
                code = "PAID_STATUS_UNRECONCILED"
            elif inv["status"] != "paid" and delta == 0 and total_paid > 0:
                # Cash already matches the bill. Leaving the invoice open or disputed hides that.
                code = "STATUS_UNRECONCILED"
            elif inv["status"] != "paid" and delta > 0:
                code = "OVERPAYMENT"
            elif classification == "OVERDUE":
                code = "OVERDUE_BALANCE"
            elif classification == "OUTSTANDING" and total_paid > 0:
                code = "PARTIAL_PAYMENT"
            elif total_paid < 0:
                code = "PAYMENT_MISMATCH"
            payment_kinds = {p.get("kind", "PAYMENT") for p in payments_for_inv}
            if len(payments_for_inv) > 1 and payment_kinds == {"PAYMENT"}:
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="SPLIT_OR_DUPLICATE_PAYMENT_UNRESOLVED",
                        subject=inv_id,
                        severity="MEDIUM",
                        records=[("invoice", inv)] + [("payment", p) for p in payments_for_inv],
                        exposure=Decimal("0.00"),
                        now=(
                            f"Invoice {inv_id} has {len(payments_for_inv)} payments. "
                            "The snapshot cannot prove a split from a duplicate, so no extra cash is booked."
                        ),
                        changed="Net cash is applied once. Individual payments are not added again.",
                        next_action="Match each payment to remittance advice before treating any as a duplicate.",
                        why="Counting every payment as a separate recovery inflates exposure.",
                        proof=f"Payment ids: {', '.join(p['payment_id'] for p in payments_for_inv)}",
                    )
                )
            if code:
                abs_delta = abs(delta)
                # One dollar assignment per invoice. Orphan, unresolved duplicate, and rate-mismatch
                # findings already hold that invoice's economic event.
                overlaps = inv_id in orphan_ids or inv_id in duplicate_ids or inv_id in rate_mismatch_ids
                receivable = code in ("PARTIAL_PAYMENT", "OVERDUE_BALANCE")
                excluded_receivable = (
                    receivable and self.separate_receivables
                )
                counted = (
                    Decimal("0.00")
                    if overlaps or excluded_receivable
                    or code == "STATUS_UNRECONCILED"
                    else abs_delta
                )
                # Misapplied cash was left out of total_paid, so the same dollars sit inside this gap.
                if counted > 0 and positive_misapplied > 0:
                    counted = max(Decimal("0.00"), counted - positive_misapplied)
                negative_net_withheld = Decimal("0.00")
                if counted > 0 and total_paid < 0:
                    capped = min(counted, billed)
                    negative_net_withheld = counted - capped
                    counted = capped
                    withheld += negative_net_withheld
                totals[UNVERIFIED] += counted
                evidence_records = (
                    [("invoice", inv)] + [("adjustment", a) for a in by_invoice_adjustments[inv_id]]
                    + [("payment", p) for p in payments_for_inv]
                )
                if receivable:
                    now = f"Open invoice {inv_id} has ${total_paid} received and ${abs_delta} outstanding."
                    if code == "OVERDUE_BALANCE":
                        changed = f"Due {inv['due_date']}, overdue as of {inv['as_of']}."
                    elif "due_date" in inv and "as_of" in inv:
                        changed = f"The balance is not overdue as of {inv['as_of']}."
                    else:
                        changed = "Aging on HOLD until both the due date and assessment date are evidenced."
                    next_action = "Check the payment terms and remittance history with the receivables team."
                    why = "An outstanding balance alone does not establish a financial discrepancy."
                elif code == "STATUS_UNRECONCILED":
                    now = f"Invoice {inv_id} is {inv['status']} but payments equal the billed ${billed}."
                    changed = "Cash application is complete while the invoice status still shows it is not paid."
                    next_action = (
                        "Confirm the remittance and correct the invoice status, "
                        "or reverse the cash posting if it was applied in error."
                    )
                    why = "A settled invoice left unpaid misstates accounts receivable."
                else:
                    now = (
                        f"Invoice {inv_id} ({inv['status']}) payments total ${total_paid} "
                        f"vs billed ${billed} (delta ${delta:+})."
                    )
                    changed = "General ledger status out of balance with cash application records."
                    next_action = (
                        "Review remittance advice and post missing payment, refund, or short-pay adjustment."
                    )
                    why = "Unreconciled payment status misstates accounts receivable and cash flow."
                if overlaps and not receivable and counted == 0 and abs_delta != 0:
                    changed += " Dollar exposure for this invoice is already recorded on its primary finding."
                if positive_misapplied > 0 and counted < abs_delta:
                    changed += " Misapplied cash was not added again on top of this gap."
                if negative_net_withheld > 0:
                    changed += " A negative net is not proof of a second collection beyond the invoice."
                if by_invoice_adjustments[inv_id]:
                    changed += f" Gross invoice ${inv['amount']} was adjusted to ${billed} due."
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code=code,
                        subject=inv_id,
                        severity="LOW" if receivable else "HIGH" if code == "PAID_STATUS_UNRECONCILED" else "MEDIUM",
                        records=evidence_records,
                        exposure=counted,
                        now=now,
                        changed=changed,
                        next_action=next_action,
                        why=why,
                        proof=f"Invoice SHA:{digest(inv)[:12]}, Payments: {len(payments_for_inv)} records",
                    )
                )

        misapplied_counts: dict[str, int] = defaultdict(int)
        for payment in misapplied:
            misapplied_counts[str(payment["invoice_id"])] += 1
        for payment in misapplied:
            invoice = invoices_by_id.get(payment["invoice_id"])
            invoice_id = invoice["invoice_id"] if invoice is not None else ""
            already_assigned = invoice_id in orphan_ids or invoice_id in duplicate_ids or invoice_id in rate_mismatch_ids
            signed = _signed_payment(payment)
            repeated = misapplied_counts[str(payment["invoice_id"])] > 1
            amount = Decimal("0.00") if already_assigned or signed < 0 or repeated else signed
            if repeated and signed > 0 and not already_assigned:
                withheld += signed
            totals[UNVERIFIED] += amount
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="MISAPPLIED_PAYMENT",
                    subject=payment["payment_id"],
                    severity="HIGH",
                    records=[("payment", payment), ("invoice", invoices_by_id[invoice_id])],
                    exposure=amount,
                    now=(
                        f"Payment {payment['payment_id']} names job {payment.get('job_id')} "
                        f"but invoice {payment['invoice_id']} belongs to a different job."
                    ),
                    changed=(
                        "The snapshot cannot prove these wrong-job payments are separate events."
                        if repeated
                        else "The cash was not applied to the invoice and was not counted again as an orphan."
                    ),
                    next_action="Reallocate the payment to the invoice's job or correct the payment record.",
                    why="Applying the same cash to the invoice balance and to a wrong-job bucket would double-count it.",
                    proof=f"Payment digest: {digest(payment)}",
                )
            )

        if deposits:
            net_payments = sum((_signed_payment(p) for p in payments), Decimal("0.00"))
            deposit_total = sum((parse_money(d["amount"]) for d in deposits), Decimal("0.00"))
            if net_payments != deposit_total:
                # The same dollars already appear in invoice and payment findings, so the gap is
                # disclosed with zero exposure instead of being added to the identified total.
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="DEPOSIT_RECONCILIATION_GAP",
                        subject="BANK_DEPOSIT_BATCH",
                        severity="HIGH",
                        records=[
                            (
                                "deposit_summary",
                                {"payments_total": str(net_payments), "deposits_total": str(deposit_total)},
                            )
                        ],
                        exposure=Decimal("0.00"),
                        now=(
                            f"Deposits total ${deposit_total} vs net payments ${net_payments} "
                            f"(variance ${abs(net_payments - deposit_total)})."
                        ),
                        changed="The variance is disclosed but not added to identified exposure.",
                        next_action="Match each deposit reference to remittance records and the bank statement.",
                        why="A payment ledger that disagrees with deposits cannot be its own witness.",
                        proof=f"Deposit ids: {', '.join(sorted(d['deposit_id'] for d in deposits))}",
                    )
                )

        # 3. Payment-level evaluation (orphan payments)
        for payment in payments:
            p_id = payment["payment_id"]
            if payment["invoice_id"] not in invoice_ids:
                signed = _signed_payment(payment)
                # A reversal without an invoice is not incoming cash.
                p_amt = Decimal("0.00") if signed < 0 else signed
                totals[UNVERIFIED] += p_amt
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="ORPHAN_PAYMENT",
                        subject=p_id,
                        severity="MEDIUM",
                        records=[("payment", payment)],
                        exposure=p_amt,
                        now=f"Payment {p_id} references non-existent invoice ID '{payment['invoice_id']}'.",
                        changed="Cash receipt deposited without matched invoice account.",
                        next_action="Research customer remittance to match unapplied cash to open invoice.",
                        why="Unapplied cash creates suspense balances and obscures collection performance.",
                        proof=f"Payment payload digest: {digest(payment)}",
                    )
                )

        unbilled_jobs = [job for job in jobs if not by_job_invoices[job["job_id"]]]
        orphan_invoices = [inv for inv in invoices if inv["job_id"] not in job_ids]
        event_separation, withhold_keys, disclose_keys = _event_separation(
            unbilled_jobs, orphan_invoices, findings
        )
        for finding in findings:
            key = (finding["code"], finding["subject"])
            if key in withhold_keys:
                amount = parse_money(finding["exposure_usd"])
                if amount == 0:
                    continue
                finding.pop("finding_sha256", None)
                totals[finding["exposure_class"]] -= amount
                withheld += amount
                finding["exposure_usd"] = "0.00"
                finding["event_relation"] = "WITHHELD_AMBIGUOUS"
                finding["xaeli_explanation"]["changed"] += (
                    " Dollar exposure is withheld from the identified total because this"
                    " snapshot cannot prove these records are independent events."
                )
                finding["finding_sha256"] = digest(finding)
            elif key in disclose_keys:
                finding.pop("finding_sha256", None)
                finding["event_relation"] = "NO_RELATIONSHIP_EVIDENCE"
                finding["xaeli_explanation"]["changed"] += (
                    " No shared reference links this record to the other open item,"
                    " so the dollars stay separate and are not treated as one event."
                )
                finding["finding_sha256"] = digest(finding)
        payment_keys = _orphan_payment_withhold(findings, payments, unbilled_jobs)
        if payment_keys:
            event_separation = "WITHHELD_AMBIGUOUS"
            for finding in findings:
                key = (finding["code"], finding["subject"])
                if key not in payment_keys:
                    continue
                amount = parse_money(finding["exposure_usd"])
                if amount == 0:
                    continue
                finding.pop("finding_sha256", None)
                totals[finding["exposure_class"]] -= amount
                withheld += amount
                finding["exposure_usd"] = "0.00"
                finding["event_relation"] = "WITHHELD_AMBIGUOUS"
                finding["xaeli_explanation"]["changed"] += (
                    " Dollar exposure is withheld from the identified total because this"
                    " snapshot cannot prove the unbilled job and the orphan payment are different events."
                )
                finding["finding_sha256"] = digest(finding)
        findings.sort(key=lambda x: (SEVERITY_RANK[x["severity"]], x["code"], x["subject"]))
        identified_exposure = sum(totals.values(), Decimal("0.00"))

        audit_summary: dict[str, Any] = {
            "schema": SCHEMA,
            "tenant_id": self.tenant_id,
            "dataset_sha256": digest(dataset),
            "status": "AUDIT_COMPLETE",
            "authority_state": "HOLD",
            "human_review_required": True,
            "counts": {
                "jobs": len(jobs),
                "invoices": len(invoices),
                "rates": len(rates),
                "payments": len(payments),
                "findings": len(findings),
            },
            "financial_summary": {
                "identified_exposure_usd": str(identified_exposure),
                "potential_underbilling_usd": str(totals[UNDERBILLING]),
                "potential_overbilling_usd": str(totals[OVERBILLING]),
                "unverified_exposure_usd": str(totals[UNVERIFIED]),
                "withheld_unresolved_usd": str(withheld),
                "human_confirmed_discrepancy_usd": "0.00",
                "confirmed_recovery_usd": "0.00",
                "recovery_rate_disclaimer": "Identified exposure is a candidate for human review, not confirmed recovery.",
                "event_separation": event_separation,
            },
            "findings": findings,
            "limits": (
                "Deterministic synthetic revenue reconciliation only. Not tax, accounting, or legal advice. "
                "No autonomous changes to ERP/billing software authorized. Human audit signature required."
            ),
            "receipt_class": "UNSEALED",
        }
        if self.separate_receivables:
            audit_summary["financial_summary"]["outstanding_receivables_usd"] = str(
                outstanding_receivables
            )
            audit_summary["financial_summary"]["receivable_separation"] = "SEPARATED"
        if DUPLICATE_EXPENSE in totals:
            audit_summary["financial_summary"]["potential_duplicate_expense_usd"] = str(
                totals[DUPLICATE_EXPENSE]
            )
            audit_summary["counts"]["vendor_invoices"] = len(postings)
        if adjustments:
            audit_summary["counts"]["adjustments"] = len(adjustments)
        audit_summary["receipt_sha256"] = digest(audit_summary)
        return audit_summary

    def _check_vendor_invoices(
        self, postings: list[dict[str, Any]], findings: list[dict[str, Any]]
    ) -> Decimal:
        """Count only excess identical bill postings within a supplier's invoice number."""
        _ensure_unique_ids(postings, "entry_id", "vendor_invoices")
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in postings:
            if not all(row[key] for key in VENDOR_FIELDS) or row["kind"] not in ("INVOICE", "CREDIT"):
                raise InvalidSnapshot("Invalid vendor invoice identity or posting kind")
            parse_date(row["date"])
            parse_money(row["amount"])
            groups[row["vendor_id"], row["invoice_number"]].append(row)
        total = Decimal("0.00")
        for (vendor, number), rows in groups.items():
            bills = sum(row["kind"] == "INVOICE" for row in rows)
            if bills < 2:
                continue
            rows.sort(key=lambda row: row["entry_id"])
            terms = {(r["date"], r["purchase_order"], parse_money(r["amount"])) for r in rows}
            matched = len(terms) == 1 and bills == len(rows)
            amount = parse_money(rows[0]["amount"]) * (bills - 1) if matched else Decimal("0.00")
            total += amount
            findings.append(self._create_finding(
                exposure_class=DUPLICATE_EXPENSE if matched else UNVERIFIED,
                code="DUPLICATE_VENDOR_INVOICE" if matched else "VENDOR_INVOICE_UNRESOLVED",
                subject=rows[0]["entry_id"],
                severity="HIGH",
                records=[("vendor_invoice", row) for row in rows],
                exposure=amount,
                now=f"{vendor} invoice {number} appears in {bills} bill postings.",
                changed=(
                    f"The date, purchase order and amount match. Excess postings total ${amount:,.2f}."
                    if matched else "A credit or conflicting invoice details prevent a reliable estimate."
                ),
                next_action="Compare the original vendor bill, credits and remittance records.",
                why="Repeated ledger entries alone cannot establish that cash was paid twice.",
                proof="Posting IDs " + ", ".join(row["entry_id"] for row in rows),
            ))
        return total

    def _append_addon_charges(
        self,
        findings: list[dict[str, Any]],
        totals: dict[str, Decimal],
        job: dict[str, Any],
        invoice: dict[str, Any],
        rates: list[dict[str, Any]],
        customer: str,
        job_date: date,
    ) -> None:
        """Storage-day and after-hours add-ons. The invoice must state each add-on amount explicitly."""
        j_id = job["job_id"]
        checks: list[tuple[str, str, str, Decimal]] = []
        raw_days = job.get("storage_days")
        if raw_days is not None:
            if not re.fullmatch(r"[0-9]{1,4}", raw_days) or int(raw_days) > MAX_STORAGE_DAYS:
                raise InvalidSnapshot(f"jobs[{j_id}].storage_days must be a whole number of days")
            if int(raw_days) > 0:
                checks.append(("STORAGE_DAILY", "storage_amount", "storage", Decimal(int(raw_days))))
        flag = job.get("after_hours")
        if flag is not None:
            if flag not in ("true", "false"):
                raise InvalidSnapshot(f"jobs[{j_id}].after_hours must be 'true' or 'false'")
            if flag == "true":
                checks.append(("AFTER_HOURS_SURCHARGE", "after_hours_amount", "after-hours", Decimal(1)))
        for service, field, label, quantity in checks:
            covering = _covering_rates(rates, customer, service, job_date)
            if len(covering) != 1 or field not in invoice:
                reason = "no single governing rate" if len(covering) != 1 else f"invoice does not state {field}"
                findings.append(
                    self._create_finding(
                        exposure_class=UNVERIFIED,
                        code="ADDON_UNVERIFIED",
                        subject=f"{j_id}:{service}",
                        severity="MEDIUM",
                        records=[("job", job), ("invoice", invoice)],
                        exposure=Decimal("0.00"),
                        now=f"Job {j_id} declares {label} charges but the add-on cannot be priced: {reason}.",
                        changed="No dollar exposure was assigned to the add-on.",
                        next_action="Supply a single approved add-on rate and the invoiced add-on amount.",
                        why="Assuming a missing amount is zero would invent underbilling.",
                        proof=f"Job digest: {digest(job)}",
                    )
                )
                continue
            rate = covering[0]
            expected = (parse_money(rate["amount"]) * quantity).quantize(Decimal("0.01"))
            billed = parse_money(invoice[field])
            diff = billed - expected
            if diff == 0:
                continue
            exposure_class = UNDERBILLING if diff < 0 else OVERBILLING
            if service == "STORAGE_DAILY":
                code = "UNBILLED_STORAGE_DAYS" if diff < 0 else "STORAGE_OVERBILLED"
            else:
                code = "INCORRECT_AFTER_HOURS_SURCHARGE"
            amount = abs(diff)
            totals[exposure_class] += amount
            findings.append(
                self._create_finding(
                    exposure_class=exposure_class,
                    code=code,
                    subject=invoice["invoice_id"],
                    severity="HIGH" if code == "UNBILLED_STORAGE_DAYS" else "MEDIUM",
                    records=[("job", job), ("invoice", invoice), ("rate", rate)],
                    exposure=amount,
                    now=f"Invoice {invoice['invoice_id']} bills {label} ${billed} vs approved ${expected}.",
                    changed=f"A {label} difference of ${amount} is a candidate discrepancy, not confirmed leakage.",
                    next_action="Review the add-on against the approved rate and issue a human-approved correction.",
                    why="Add-on charges are priced from the approved rate schedule, never from the invoice itself.",
                    proof=f"Job SHA:{digest(job)[:12]}, Rate SHA:{digest(rate)[:12]}",
                )
            )

    def _price_hours(
        self,
        findings: list[dict[str, Any]],
        job: dict[str, Any],
        rate: dict[str, Any],
        equipment: list[dict[str, Any]],
        labor: list[dict[str, Any]],
        invoice: dict[str, Any] | None = None,
    ) -> tuple[Decimal, Decimal, str] | None:
        """Base hours exclude separate standby and overtime quantities."""
        rows = equipment or labor
        base = "billable_hours" if equipment else "approved_hours"
        additional = "standby" if equipment else "overtime"
        hours = sum((parse_money(row[base]) for row in rows), Decimal("0.00"))
        extra = sum(
            (parse_money(row.get(additional + "_hours", "0")) for row in rows), Decimal("0.00")
        )
        amount = _hours_amount(hours, parse_money(rate["amount"]))
        price = rate.get(additional + "_rate")
        if extra and price is not None:
            premium = _hours_amount(extra, parse_money(price))
            return hours, amount + premium, f"Includes {extra} {additional} hours at ${price} (${premium})."
        if extra and labor:
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="OVERTIME_UNPRICED",
                    subject=job["job_id"],
                    severity="MEDIUM",
                    records=[("job", job), ("rate", rate)]
                    + ([("invoice", invoice)] if invoice else [])
                    + [("labor", row) for row in labor],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has {extra} overtime hours without an overtime rate.",
                    changed="Pricing is withheld because the full expected charge is unknown.",
                    next_action="Obtain the overtime schedule and approved time sheets.",
                    why="Billing overtime at an assumed price could misstate the discrepancy.",
                    proof=f"Rate digest: {digest(rate)}",
                )
            )
            return None
        return hours, amount, f"Excluded {extra} standby hours." if extra else "Base hours only."

    def _append_unbilled_hours(
        self,
        findings: list[dict[str, Any]],
        totals: dict[str, Decimal],
        job: dict[str, Any],
        rate: dict[str, Any],
        equipment: list[dict[str, Any]],
        labor: list[dict[str, Any]],
    ) -> None:
        """An hourly rate is not a flat job price. Missing hour evidence books nothing."""
        if equipment and labor:
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="HOURS_SOURCE_CONFLICT",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("rate", rate)]
                    + [("equipment", row) for row in equipment] + [("labor", row) for row in labor],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has both equipment and labor records and no invoice.",
                    changed="Neither set of hours was priced.",
                    next_action="Choose the governing hour source before calculating an unbilled amount.",
                    why="Adding both sources would bill the same job twice.",
                    proof=f"Rate digest: {digest(rate)}",
                )
            )
            return
        rows = equipment or labor
        if not rows:
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="HOURS_EVIDENCE_MISSING",
                    subject=job["job_id"],
                    severity="MEDIUM",
                    records=[("job", job), ("rate", rate)],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has an hourly rate and no invoice or hour record.",
                    changed="The hourly rate was not used as a flat job price.",
                    next_action="Supply the equipment ticket or labor record before estimating unbilled revenue.",
                    why="A missing ticket is not proof of a billable quantity.",
                    proof=f"Rate digest: {digest(rate)}",
                )
            )
            return
        if equipment and _duplicate_identity(equipment, "equipment_id", "service_date"):
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="DUPLICATE_FIELD_TICKET",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("rate", rate)] + [("equipment", row) for row in equipment],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has multiple tickets for the same equipment and service date.",
                    changed="The unbilled estimate is withheld until the hours can be distinguished.",
                    next_action="Check the original tickets for separate shifts or duplicate entries.",
                    why="The submitted records could describe the same work more than once.",
                    proof="See the job, rate and equipment ticket digests in this finding.",
                )
            )
            return
        if labor and _duplicate_identity(labor, "role", "service_date"):
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="DUPLICATE_LABOR_RECORD",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("rate", rate)] + [("labor", row) for row in labor],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has multiple labor records for the same role and service date.",
                    changed="The unbilled estimate is withheld until the people and shifts can be distinguished.",
                    next_action="Check the original records for separate workers or a duplicate entry.",
                    why="A repeated role and date is not proof of two independent shifts.",
                    proof="See the job, rate and labor record digests in this finding.",
                )
            )
            return
        priced = self._price_hours(findings, job, rate, equipment, labor)
        if priced is None:
            return
        hours, exposure, detail = priced
        code = "UNBILLED_EQUIPMENT" if equipment else "UNBILLED_LABOR"
        totals[UNDERBILLING] += exposure
        findings.append(
            self._create_finding(
                exposure_class=UNDERBILLING,
                code=code,
                subject=job["job_id"],
                severity="HIGH",
                records=[("job", job), ("rate", rate)] + [("equipment" if equipment else "labor", row) for row in rows],
                exposure=exposure,
                now=f"Job {job['job_id']} has {hours} billable hours and no invoice.",
                changed=detail,
                next_action="Invoice the hours or record why the work was not billable.",
                why="Completed hours without an invoice are unbilled revenue, not confirmed recovery.",
                proof=f"Hourly rate digest: {digest(rate)}",
            )
        )

    def _append_priced_hours(
        self,
        findings: list[dict[str, Any]],
        totals: dict[str, Decimal],
        job: dict[str, Any],
        rate: dict[str, Any],
        invoice: dict[str, Any],
        equipment: list[dict[str, Any]],
        labor: list[dict[str, Any]],
        rate_mismatch_ids: set[str],
    ) -> None:
        """One dollar event for an hourly job. Standby is not automatically billed."""
        if equipment and _duplicate_identity(equipment, "equipment_id", "service_date"):
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="DUPLICATE_FIELD_TICKET",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("invoice", invoice)] + [("equipment", row) for row in equipment],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has two tickets for the same equipment and service date.",
                    changed="Those hours were not added together.",
                    next_action="Keep one ticket. Do not price both.",
                    why="Duplicate tickets for the same machine and day are not two shifts.",
                    proof=f"Invoice digest: {digest(invoice)}",
                )
            )
            return
        if labor and _duplicate_identity(labor, "role", "service_date"):
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="DUPLICATE_LABOR_RECORD",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("invoice", invoice)] + [("labor", row) for row in labor],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has two labor records for the same role and service date.",
                    changed="Those hours were not added together.",
                    next_action="Keep one record for that role and day, or show that the workers are different.",
                    why="A repeated role and date is not proof of two independent shifts.",
                    proof=f"Invoice digest: {digest(invoice)}",
                )
            )
            return
        if equipment and labor:
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="HOURS_SOURCE_CONFLICT",
                    subject=job["job_id"],
                    severity="HIGH",
                    records=[("job", job), ("invoice", invoice), ("rate", rate)]
                    + [("equipment", row) for row in equipment] + [("labor", row) for row in labor],
                    exposure=Decimal("0.00"),
                    now=f"Job {job['job_id']} has equipment and labor records against one hourly rate.",
                    changed="No hour total was added to identified exposure.",
                    next_action="Separate the governing source before treating either total as the bill.",
                    why="Two hour sources for one job can double-count the same work.",
                    proof=f"Invoice digest: {digest(invoice)}",
                )
            )
            return
        if not equipment and not labor:
            findings.append(
                self._create_finding(
                    exposure_class=UNVERIFIED,
                    code="HOURS_EVIDENCE_MISSING",
                    subject=invoice["invoice_id"],
                    severity="MEDIUM",
                    records=[("job", job), ("invoice", invoice), ("rate", rate)],
                    exposure=Decimal("0.00"),
                    now=f"Invoice {invoice['invoice_id']} is governed by an hourly rate but has no hour record.",
                    changed="The invoice amount was not compared with the hourly rate as if the rate were a flat price.",
                    next_action="Attach the equipment ticket or labor record.",
                    why="Without hours, the billed amount cannot be proven wrong.",
                    proof=f"Rate digest: {digest(rate)}",
                )
            )
            return
        rate_amount = parse_money(rate["amount"])
        billed = parse_money(invoice["amount"])
        priced = self._price_hours(findings, job, rate, equipment, labor, invoice)
        if priced is None:
            return
        hours, expected, detail = priced
        code = "EQUIPMENT_HOURS_MISMATCH" if equipment else "LABOR_HOURS_MISMATCH"
        rows = [("equipment" if equipment else "labor", row) for row in equipment or labor]
        delta = billed - expected
        if delta == 0:
            return
        if equipment:
            invoiced_hours = sum((parse_money(row["invoiced_hours"]) for row in equipment), Decimal("0.00"))
        else:
            invoiced_hours = sum((parse_money(row["billed_hours"]) for row in labor), Decimal("0.00"))
        exposure_class = UNDERBILLING if delta < 0 else OVERBILLING
        exposure = abs(delta)
        totals[exposure_class] += exposure
        rate_mismatch_ids.add(invoice["invoice_id"])
        findings.append(
            self._create_finding(
                exposure_class=exposure_class,
                code=code,
                subject=invoice["invoice_id"],
                severity="HIGH" if exposure > Decimal("100.00") else "MEDIUM",
                records=[("job", job), ("invoice", invoice), ("rate", rate)] + rows,
                exposure=exposure,
                now=(
                    f"Invoice {invoice['invoice_id']} billed ${billed} against {hours} hours "
                    f"at ${rate_amount} base rate. Expected total ${expected}. Ticket shows {invoiced_hours} billed hours."
                ),
                changed=detail + " The invoice dollars were recorded once.",
                next_action="Correct the invoice or the hour ticket. Do not add a second finding for the same hours.",
                why="Hour and invoice disagreements are one economic event, not two recoveries.",
                proof=f"Rate digest: {digest(rate)}; invoice digest: {digest(invoice)}",
            )
        )

    def _create_finding(
        self,
        exposure_class: str,
        code: str,
        subject: str,
        severity: str,
        records: list[tuple[str, dict[str, Any]]],
        exposure: Decimal,
        now: str,
        changed: str,
        next_action: str,
        why: str,
        proof: str,
    ) -> dict[str, Any]:
        evidence = [{"kind": kind, "record_sha256": digest(rec)} for kind, rec in records]
        finding_body = {
            "finding_id": f"FND-{code}-{subject}",
            "code": code,
            "subject": subject,
            "severity": severity,
            "exposure_usd": str(exposure),
            "exposure_class": exposure_class,
            "exposure_event_id": f"{code}:{subject}",
            "qualification": (
                RECEIVABLE_SEPARATED_QUALIFICATION[code]
                if self.separate_receivables
                and code in RECEIVABLE_SEPARATED_QUALIFICATION
                else QUALIFICATION[code]
            ),
            "evidence": evidence,
            "authority": "HUMAN_REVIEW_REQUIRED",
            "xaeli_explanation": {
                "now": now,
                "changed": changed,
                "next": next_action,
                "why": why,
                "proof": proof,
            },
        }
        finding_body["finding_sha256"] = digest(finding_body)
        return finding_body


def _customer_token(value: object) -> str:
    """Fold case, width, punctuation, and a few lookalikes. This is not a join."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().translate(_LOOKALIKE)
    return "".join(ch for ch in text if ch.isalnum())


def _non_ascii_customer(value: object) -> bool:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return any(ord(ch) > 127 for ch in text)


def _orphan_payment_withhold(
    findings: list[dict[str, Any]],
    payments: list[dict[str, Any]],
    unbilled_jobs: list[dict[str, Any]],
) -> set[tuple[str, str]]:
    """Withhold unbilled jobs and orphan payments that collide, and leave the rest.

    A shared job id, or an amount that matches one or more unbilled jobs, is not
    proof of a single event. Those rows are withheld. A payment whose amount
    matches nothing, and whose job id matches nothing, stays identified. An extra
    one-cent payment therefore cannot put an equal $100 pair back into the total.
    The golden $100 job and $25 payment do not collide, so both remain.
    """
    unbilled = [
        finding
        for finding in findings
        if finding["code"] in _UNBILLED_CODES and parse_money(finding["exposure_usd"]) > 0
    ]
    pay_findings = [
        finding
        for finding in findings
        if finding["code"] == "ORPHAN_PAYMENT" and parse_money(finding["exposure_usd"]) > 0
    ]
    if not unbilled or not pay_findings or not unbilled_jobs:
        return set()
    by_payment = {item["payment_id"]: item for item in payments}
    keys: set[tuple[str, str]] = set()
    claimed: set[str] = set()
    for finding in pay_findings:
        payment = by_payment.get(finding["subject"])
        if payment is None:
            continue
        job_id = str(payment.get("job_id", "")).casefold()
        if not job_id:
            continue
        matched = [item for item in unbilled if str(item["subject"]).casefold() == job_id]
        if len(matched) != 1:
            continue
        keys.add((matched[0]["code"], matched[0]["subject"]))
        keys.add((finding["code"], finding["subject"]))
        claimed.add(matched[0]["subject"])
    remaining = [item for item in unbilled if item["subject"] not in claimed]
    open_payments = [item for item in pay_findings if (item["code"], item["subject"]) not in keys]
    amounts = {parse_money(item["exposure_usd"]) for item in remaining}
    for amount in amounts:
        jobs = [item for item in remaining if parse_money(item["exposure_usd"]) == amount]
        pays = [item for item in open_payments if parse_money(item["exposure_usd"]) == amount]
        # Several jobs at one flat rate are not all the same payment. Withhold
        # only when a single unbilled amount is the match.
        if len(jobs) != 1 or not pays:
            continue
        for item in jobs + pays:
            keys.add((item["code"], item["subject"]))
    return keys


def _event_separation(
    unbilled_jobs: list[dict[str, Any]],
    orphan_invoices: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> tuple[str, set[tuple[str, str]], set[tuple[str, str]]]:
    """Classify unbilled jobs against orphan invoices without inventing a join.

    A different customer id proves an orphan invoice is a distinct event only when
    both ids survive case, width, punctuation, and lookalike folding as different
    tokens, and neither still contains a non-ASCII character. Equal amounts are not
    evidence of the same event. One unresolved pair with different amounts and no
    shared job id stays identified and is labeled ``NO_RELATIONSHIP_EVIDENCE``.
    That includes the golden $100 job and $40 invoice, and a same-customer pair
    whose amounts differ. A larger unresolved set is withheld.
    """
    empty: set[tuple[str, str]] = set()
    if not unbilled_jobs or not orphan_invoices:
        return "NOT_APPLICABLE", empty, empty
    job_tokens = {_customer_token(job.get("customer_id")) for job in unbilled_jobs}
    # A blank, confusable, or still-non-ASCII customer id is not proof of a different customer.
    jobs_missing_customer = "" in job_tokens or any(_non_ascii_customer(job.get("customer_id")) for job in unbilled_jobs)
    unresolved = [
        invoice
        for invoice in orphan_invoices
        if jobs_missing_customer
        or not _customer_token(invoice.get("customer_id"))
        or _non_ascii_customer(invoice.get("customer_id"))
        or _customer_token(invoice.get("customer_id")) in job_tokens
    ]
    if not unresolved:
        return "PROVEN_DISTINCT", empty, empty
    unbilled_keys = {
        (finding["code"], finding["subject"])
        for finding in findings
        if finding["code"] in _UNBILLED_CODES and finding["subject"] in {job["job_id"] for job in unbilled_jobs}
    }
    unresolved_keys = {("ORPHAN_INVOICE", invoice["invoice_id"]) for invoice in unresolved}
    if len(unbilled_jobs) == 1 and len(unresolved) == 1:
        unbilled_amounts = [
            parse_money(finding["exposure_usd"])
            for finding in findings
            if (finding["code"], finding["subject"]) in unbilled_keys
        ]
        orphan_amounts = [
            parse_money(finding["exposure_usd"])
            for finding in findings
            if (finding["code"], finding["subject"]) in unresolved_keys
        ]
        same_amount = (
            len(unbilled_amounts) == 1
            and len(orphan_amounts) == 1
            and unbilled_amounts[0] > 0
            and unbilled_amounts[0] == orphan_amounts[0]
        )
        shared_job = str(unbilled_jobs[0].get("job_id", "")).casefold() == str(unresolved[0].get("job_id", "")).casefold()
        shared_job = shared_job and bool(str(unbilled_jobs[0].get("job_id", "")))
        if same_amount or shared_job:
            return "WITHHELD_AMBIGUOUS", unbilled_keys | unresolved_keys, empty
        return "NO_RELATIONSHIP_EVIDENCE", empty, unbilled_keys | unresolved_keys
    return "WITHHELD_AMBIGUOUS", unbilled_keys | unresolved_keys, empty


def verify_receipt(report: dict[str, Any]) -> bool:
    """True when the unkeyed hash matches. A versioned receipt also needs its HMAC.

    The hash is an integrity check. It is not an authenticity signature. A report that
    carries ``receipt_auth`` or ``receipt_mac`` is accepted only when that MAC verifies.
    """
    body = {k: v for k, v in report.items() if k not in ("receipt_sha256", "receipt_auth", "receipt_mac")}
    try:
        sha_ok = hmac_equal(digest(body), str(report.get("receipt_sha256", "")))
    except (TypeError, ValueError):
        return False
    if not sha_ok:
        return False
    claims_mac = bool(
        report.get("receipt_auth")
        or report.get("receipt_mac")
        or report.get("receipt_binding") == "BOUND_V2"
        or report.get("receipt_class") == "SEALED_V2"
    )
    if claims_mac:
        from aurex.dispater_receipt import verify_mac

        return verify_mac(report)
    return True


def receipt_authenticity(report: dict[str, Any]) -> str:
    """MAC, NONE, or FAIL. A matching unkeyed hash is NONE, not a signature."""
    body = {k: v for k, v in report.items() if k not in ("receipt_sha256", "receipt_auth", "receipt_mac")}
    try:
        sha_ok = hmac_equal(digest(body), str(report.get("receipt_sha256", "")))
    except (TypeError, ValueError):
        return "FAIL"
    if not sha_ok:
        return "FAIL"
    claims = bool(
        report.get("receipt_auth")
        or report.get("receipt_mac")
        or report.get("receipt_binding") == "BOUND_V2"
        or report.get("receipt_class") == "SEALED_V2"
    )
    if not claims:
        return "NONE"
    from aurex.dispater_receipt import verify_mac

    return "MAC" if verify_mac(report) else "FAIL"


def hmac_equal(a: str, b: str) -> bool:
    import hmac

    return hmac.compare_digest(a.encode(), b.encode())


def report_to_csv(report: dict[str, Any]) -> str:
    """Export findings as CSV with formula-injection neutralization on every cell."""
    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["finding_id", "code", "subject", "severity", "exposure_class", "exposure_usd", "authority"])
    for f in report.get("findings", []):
        writer.writerow(
            [
                sanitize_formula_field(str(f.get(k, "")))
                for k in ("finding_id", "code", "subject", "severity", "exposure_class", "exposure_usd", "authority")
            ]
        )
    return buf.getvalue()
