from dataclasses import dataclass, asdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import io
from pypdf import PdfReader
from collections import defaultdict

@dataclass
class FraudFlag:
    code: str
    severity: str  # "low" | "medium" | "high"
    points: int
    message: str


def _to_decimal(val) -> Decimal | None:
    if val is None or val == "":
        return None
    if isinstance(val, Decimal):
        return val
    cleaned = str(val).replace("$", "").replace(",", "").strip()
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _to_date(val) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(str(val).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _parse_pdf_date(raw) -> date | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s.startswith("D:"):
        s = s[2:]
    digits = "".join(ch for ch in s[:8] if ch.isdigit())
    if len(digits) == 8:
        try:
            return datetime.strptime(digits, "%Y%m%d").date()
        except ValueError:
            return None
    return None


def inspect_pdf_bytes(file_bytes: bytes) -> dict:
    info = {
        "sha256": hashlib.sha256(file_bytes).hexdigest(),
        "is_pdf": file_bytes.startswith(b"%PDF"),
        "page_count": 0,
        "has_text_layer": False,
        "producer": "",
        "creator": "",
        "mod_date": None,
    }
    if not info["is_pdf"]:
        return info

    reader = PdfReader(io.BytesIO(file_bytes))
    info["page_count"] = len(reader.pages)
    extracted_chars = 0
    for page in reader.pages:
        extracted_chars += len((page.extract_text() or "").strip())
    info["has_text_layer"] = extracted_chars >= 25

    meta = reader.metadata or {}
    info["producer"] = str(meta.get("/Producer") or "")
    info["creator"] = str(meta.get("/Creator") or "")
    info["mod_date"] = _parse_pdf_date(meta.get("/ModDate"))
    return info


def evaluate_paystub(parsed: dict, file_bytes: bytes | None = None) -> dict:
    flags: list[FraudFlag] = []
    meta_info = inspect_pdf_bytes(file_bytes) if file_bytes else {}

    gross = _to_decimal(parsed.get("gross_pay"))
    net = _to_decimal(parsed.get("net_pay"))
    taxes = _to_decimal(parsed.get("total_taxes"))
    deductions = _to_decimal(parsed.get("total_deductions"))
    ytd_gross = _to_decimal(parsed.get("ytd_gross"))
    ytd_net = _to_decimal(parsed.get("ytd_net"))

    period_start = _to_date(parsed.get("period_start"))
    period_end = _to_date(parsed.get("period_end"))
    pay_date = _to_date(parsed.get("pay_date"))

    # 1. Gross-to-net reconciliation
    if gross is not None and net is not None:
        tax_amt = taxes or Decimal("0")
        other_ded = deductions or Decimal("0")
        # If total_deductions already includes taxes, avoid double-counting when taxes are separate
        expected_net = gross - (tax_amt + other_ded if taxes is not None and deductions is not None else (taxes or other_ded or Decimal("0")))
        diff = abs(expected_net - net)
        if diff > Decimal("1.00"):
            flags.append(
                FraudFlag(
                    code="GROSS_NET_MISMATCH",
                    severity="high",
                    points=35,
                    message=f"Net pay (${net}) differs from calculated net (${expected_net}) by ${diff}.",
                )
            )

    # 2. YTD floor checks
    if gross is not None and ytd_gross is not None and ytd_gross < gross:
        flags.append(
            FraudFlag(
                code="YTD_GROSS_BELOW_PERIOD",
                severity="high",
                points=30,
                message=f"YTD gross (${ytd_gross}) is lower than current period gross (${gross}).",
            )
        )
    if net is not None and ytd_net is not None and ytd_net < net:
        flags.append(
            FraudFlag(
                code="YTD_NET_BELOW_PERIOD",
                severity="medium",
                points=20,
                message=f"YTD net (${ytd_net}) is lower than current period net (${net}).",
            )
        )

    # 3. Date logic checks
    if period_start and period_end and period_start > period_end:
        flags.append(
            FraudFlag(
                code="INVALID_PAY_PERIOD",
                severity="medium",
                points=20,
                message=f"Pay period start ({period_start}) is after period end ({period_end}).",
            )
        )
    if period_end and pay_date and pay_date < period_end:
        flags.append(
            FraudFlag(
                code="PAY_DATE_BEFORE_PERIOD_END",
                severity="medium",
                points=20,
                message=f"Pay date ({pay_date}) is earlier than pay period end ({period_end}).",
            )
        )

    # 4. PDF & metadata signals
    if meta_info.get("is_pdf") and not meta_info.get("has_text_layer"):
        flags.append(
            FraudFlag(
                code="SCANNED_OR_IMAGE_PDF",
                severity="low",
                points=15,
                message="PDF has little or no selectable text; verify manually if scanned or screenshotted.",
            )
        )

    producer_lower = f"{meta_info.get('producer', '')} {meta_info.get('creator', '')}".lower()
    if any(tool in producer_lower for tool in ("canva", "photoshop", "illustrator", "gimp", "inkscape")):
        flags.append(
            FraudFlag(
                code="DESIGN_TOOL_METADATA",
                severity="medium",
                points=25,
                message=f"PDF metadata references a graphic/design tool ({meta_info.get('producer') or meta_info.get('creator')}).",
            )
        )

    mod_date = meta_info.get("mod_date")
    if mod_date and pay_date and (mod_date - pay_date).days > 14:
        flags.append(
            FraudFlag(
                code="LATE_PDF_MODIFICATION",
                severity="low",
                points=10,
                message=f"PDF modification date ({mod_date}) is more than 14 days after pay date ({pay_date}).",
            )
        )

    score = min(100, sum(f.points for f in flags))
    risk_level = "High" if score >= 50 else ("Medium" if score >= 20 else "Low")

    return {
        "risk_score": score,
        "risk_level": risk_level,
        "flags": [asdict(f) for f in flags],
        "file_info": {
            **meta_info,
            "mod_date": mod_date.isoformat() if mod_date else None,
        },
    }



def _normalize_label(val) -> str:
    if not val:
        return ""
    return " ".join(str(val).lower().split())


def cross_check_batch(records: list[dict]) -> list[list[dict]]:
    """
    `records` is a list of dicts containing `parsed` and `evaluation` (output of evaluate_paystub).
    Returns a per-record list of batch-level flag dicts.
    """
    extra_flags: list[list[dict]] = [[] for _ in records]
    seen_hashes: dict[str, int] = {}

    # Group record indices by normalized (employee_name, employer_name)
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)

    for idx, rec in enumerate(records):
        parsed = rec.get("parsed") or {}
        h = (rec.get("evaluation") or {}).get("file_info", {}).get("sha256")
        if h:
            if h in seen_hashes:
                prev_idx = seen_hashes[h]
                extra_flags[idx].append({
                    "code": "DUPLICATE_FILE",
                    "severity": "medium",
                    "points": 20,
                    "message": f"Duplicate file hash matches upload #{prev_idx + 1}.",
                })
                extra_flags[prev_idx].append({
                    "code": "DUPLICATE_FILE",
                    "severity": "medium",
                    "points": 20,
                    "message": f"Duplicate file hash matches upload #{idx + 1}.",
                })
            else:
                seen_hashes[h] = idx

        emp = _normalize_label(parsed.get("employee_name"))
        emplr = _normalize_label(parsed.get("employer_name"))
        if emp and emplr:
            groups[(emp, emplr)].append(idx)

    for (_, _), indices in groups.items():
        if len(indices) < 2:
            continue

        # Sort chronologically by pay_date (fallback to period_end, then upload order)
        def _sort_key(i: int):
            p = records[i].get("parsed") or {}
            d = _to_date(p.get("pay_date")) or _to_date(p.get("period_end"))
            return (d is None, d or date.max, i)

        ordered = sorted(indices, key=_sort_key)

        # Track day gaps between consecutive pay dates to spot frequency shifts
        gaps: list[tuple[int, int, int]] = []  # (prev_idx, curr_idx, days_apart)

        for pos in range(1, len(ordered)):
            prev_idx = ordered[pos - 1]
            curr_idx = ordered[pos]

            prev_parsed = records[prev_idx].get("parsed") or {}
            curr_parsed = records[curr_idx].get("parsed") or {}

            prev_date = _to_date(prev_parsed.get("pay_date")) or _to_date(prev_parsed.get("period_end"))
            curr_date = _to_date(curr_parsed.get("pay_date")) or _to_date(curr_parsed.get("period_end"))

            prev_ytd = _to_decimal(prev_parsed.get("ytd_gross"))
            curr_ytd = _to_decimal(curr_parsed.get("ytd_gross"))
            curr_gross = _to_decimal(curr_parsed.get("gross_pay"))

            # 1. YTD continuity check (within the same calendar year)
            same_year = (
                prev_date is not None
                and curr_date is not None
                and prev_date.year == curr_date.year
            )
            if same_year and prev_ytd is not None and curr_ytd is not None:
                if curr_ytd < prev_ytd:
                    extra_flags[curr_idx].append({
                        "code": "YTD_GROSS_REGRESSION",
                        "severity": "high",
                        "points": 35,
                        "message": (
                            f"YTD gross (${curr_ytd}) on {curr_date} is lower than "
                            f"prior stub YTD gross (${prev_ytd}) on {prev_date}."
                        ),
                    })
                elif curr_gross is not None:
                    expected_ytd = prev_ytd + curr_gross
                    delta = abs(curr_ytd - expected_ytd)
                    # Allow up to $5 or 10% of current gross for bonuses/adjustments
                    tolerance = max(Decimal("5.00"), curr_gross * Decimal("0.10"))
                    if delta > tolerance:
                        extra_flags[curr_idx].append({
                            "code": "YTD_DELTA_MISMATCH",
                            "severity": "medium",
                            "points": 20,
                            "message": (
                                f"YTD gross (${curr_ytd}) differs from prior YTD + gross "
                                f"(${expected_ytd}) by ${delta}."
                            ),
                        })

            # 2. Pay-frequency / cadence check
            if prev_date is not None and curr_date is not None:
                days_apart = (curr_date - prev_date).days
                if days_apart <= 0:
                    extra_flags[curr_idx].append({
                        "code": "NON_SEQUENTIAL_PAY_DATE",
                        "severity": "medium",
                        "points": 20,
                        "message": (
                            f"Pay date {curr_date} is not after previous stub pay date {prev_date} "
                            f"({days_apart} days apart)."
                        ),
                    })
                else:
                    gaps.append((prev_idx, curr_idx, days_apart))

        # Flag cadence shifts when we have 2+ intervals for the same employee/employer
        if len(gaps) >= 2:
            for i in range(1, len(gaps)):
                _, curr_idx, curr_gap = gaps[i]
                _, _, prev_gap = gaps[i - 1]
                if abs(curr_gap - prev_gap) > 4:
                    extra_flags[curr_idx].append({
                        "code": "PAY_FREQUENCY_SHIFT",
                        "severity": "low",
                        "points": 15,
                        "message": (
                            f"Pay interval changed from {prev_gap} days to {curr_gap} days "
                            f"between consecutive stubs."
                        ),
                    })

    return extra_flags

def calculate_risk_summary(flags: list[dict]) -> tuple[int, str]:
    score = min(100, sum(int(f.get("points") or 0) for f in flags))
    if score >= 50:
        level = "High"
    elif score >= 20:
        level = "Medium"
    else:
        level = "Low"
    return score, level


def apply_batch_flags(records: list[dict], batch_flags: list[list[dict]]) -> list[dict]:
    """
    Replaces per-record batch flags, rebuilds combined flags from single + batch flags,
    and recalculates risk_score and risk_level in place. Returns `records`.
    """
    for rec, extra_flags in zip(records, batch_flags):
        evaluation = rec.setdefault(
            "evaluation",
            {
                "risk_score": 0,
                "risk_level": "Low",
                "single_flags": [],
                "batch_flags": [],
                "flags": [],
                "file_info": {},
            },
        )

        # Preserve single_flags across recomputations; infer them if only `flags` existed.
        if "single_flags" not in evaluation:
            existing_flags = list(evaluation.get("flags") or [])
            previous_batch = list(evaluation.get("batch_flags") or [])
            if previous_batch and len(existing_flags) >= len(previous_batch):
                single_flags = existing_flags[: len(existing_flags) - len(previous_batch)]
            else:
                single_flags = existing_flags
        else:
            single_flags = list(evaluation.get("single_flags") or [])

        current_batch_flags = [dict(flag) for flag in (extra_flags or [])]

        evaluation["single_flags"] = [dict(flag) for flag in single_flags]
        evaluation["batch_flags"] = current_batch_flags
        evaluation["flags"] = [dict(flag) for flag in single_flags] + [
            dict(flag) for flag in current_batch_flags
        ]

        score, level = calculate_risk_summary(evaluation["flags"])
        evaluation["risk_score"] = score
        evaluation["risk_level"] = level

    return records


def clear_batch_flags(records: list[dict]) -> list[dict]:
    """
    Clears batch_flags on every record, restores `flags` to `single_flags`,
    and recalculates risk_score and risk_level in place. Returns `records`.
    """
    empty_batch = [[] for _ in records]
    return apply_batch_flags(records, empty_batch)


def remove_record_from_state(
    records: list[dict],
    index: int,
    archived_records: list[dict] | None = None,
) -> list[dict]:
    """
    Removes a record by index, strips batch flags from any archived copy,
    and recomputes batch flags on the remaining records (or clears archives if empty).
    """
    if 0 <= index < len(records):
        removed = records.pop(index)
        if archived_records is not None:
            clear_batch_flags([removed])
            archived_records.append(removed)
        if records:
            updated_flags = cross_check_batch(records)
            apply_batch_flags(records, updated_flags)
        elif archived_records is not None:
            clear_batch_flags(archived_records)
            archived_records.clear()
    return records


def summarize_batch_risk(records: list[dict]) -> dict:
    """
    Computes batch-level risk metrics across paystub records:
    - total_stubs
    - counts: {"Low": int, "Medium": int, "High": int}
    - average_risk_score: float (rounded to 1 decimal place)
    - flagged_stubs: int (number of records with at least one flag)
    """
    counts = {"Low": 0, "Medium": 0, "High": 0}
    total_score = 0
    flagged_stubs = 0

    for rec in records:
        ev = rec.get("evaluation") or {}
        level = ev.get("risk_level", "Low")
        if level in counts:
            counts[level] += 1
        else:
            counts["Low"] += 1

        score = int(ev.get("risk_score") or 0)
        total_score += score

        flags = ev.get("flags") or []
        if len(flags) > 0:
            flagged_stubs += 1

    total_stubs = len(records)
    avg_score = round(total_score / total_stubs, 1) if total_stubs > 0 else 0.0

    return {
        "total_stubs": total_stubs,
        "counts": counts,
        "average_risk_score": avg_score,
        "flagged_stubs": flagged_stubs,
    }
