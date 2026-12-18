import io
import json
from typing import Optional
import pandas as pd
import streamlit as st
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from pypdf import PdfReader

from fraud_checks import (
    apply_batch_flags,
    cross_check_batch,
    evaluate_paystub,
    summarize_batch_risk,
)

st.set_page_config(page_title="Pay Stub Parser", layout="wide")
st.title("Pay Stub Parser — Batch & Editable Extraction")
st.caption(
    "Upload one or more PDF pay stubs to extract gross pay, net pay, taxes, deductions, "
    "and YTD totals—review fraud flags, edit values, then export CSV or JSON."
)


class PayStubExtraction(BaseModel):
    employer_name: Optional[str] = Field(default=None, description="Employer or company name on the pay stub")
    employee_name: Optional[str] = Field(default=None, description="Employee name if shown")
    pay_period: Optional[str] = Field(default=None, description="Pay period dates or pay date")
    gross_pay: Optional[float] = Field(default=None, description="Current period gross pay amount as a number")
    net_pay: Optional[float] = Field(default=None, description="Current period net pay / take-home pay as a number")
    taxes: Optional[float] = Field(default=None, description="Total current period taxes withheld as a number")
    deductions: Optional[float] = Field(default=None, description="Total current period non-tax deductions as a number")
    ytd_gross: Optional[float] = Field(default=None, description="Year-to-date (YTD) gross pay total as a number")
    ytd_net: Optional[float] = Field(default=None, description="Year-to-date (YTD) net pay total if listed, else null")
    ytd_taxes: Optional[float] = Field(default=None, description="Year-to-date (YTD) total taxes if listed, else null")
    ytd_deductions: Optional[float] = Field(default=None, description="Year-to-date (YTD) total deductions if listed, else null")
    confidence_notes: Optional[str] = Field(default=None, description="Notes on any ambiguous or missing figures")


def format_flag_group(title: str, flags: list[dict], empty_label: str) -> list[str]:
    lines = [f"**{title}**"]
    if not flags:
        lines.append(empty_label)
        return lines

    for flag in flags:
        code = flag.get("code") or "UNKNOWN_FLAG"
        severity = str(flag.get("severity") or "info").upper()
        raw_points = flag.get("points")
        points = 0 if raw_points is None else raw_points
        message = flag.get("message") or "No details provided."
        lines.append(f"- `{code}` · **{severity}** (`+{points}` pts) — {message}")
    return lines

def render_formatted_flag_group(title: str, flags: list[dict], empty_label: str) -> None:
    lines = format_flag_group(title, flags, empty_label)
    if not lines:
        return

    st.markdown(lines[0])
    body_lines = lines[1:]

    if not flags:
        for msg in body_lines:
            st.caption(msg)
        return

    st.markdown("\n".join(body_lines))

def init_session_state() -> None:
    st.session_state.setdefault("records", [])
    st.session_state.setdefault("uploader_key", 0)


def clear_batch_state() -> None:
    st.session_state["records"].clear()
    st.session_state["uploader_key"] += 1


def remove_record_at(index: int) -> None:
    records = st.session_state.get("records", [])
    if 0 <= index < len(records):
        records.pop(index)
        if records:
            updated_batch_flags = cross_check_batch(records)
            apply_batch_flags(records, updated_batch_flags)
        st.rerun()


def extract_pdf_text(file_bytes: bytes) -> list[dict]:
    """Extract text per page for optional inspection/fallback."""
    reader = PdfReader(io.BytesIO(file_bytes))
    pages = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        pages.append({"page": idx, "char_count": len(text), "text": text})
    return pages


def compute_math_warnings(row: dict, tolerance: float = 0.05) -> list[str]:
    """Return human-readable math/consistency warnings for a pay stub row."""
    warnings = []

    gross = row.get("gross_pay")
    net = row.get("net_pay")
    taxes = row.get("taxes")
    deductions = row.get("deductions")
    ytd_gross = row.get("ytd_gross")
    ytd_net = row.get("ytd_net")

    # 1. Current period reconciliation: Gross - Taxes - Deductions vs. Net
    if pd.notna(gross) and pd.notna(net):
        t_val = float(taxes) if pd.notna(taxes) else 0.0
        d_val = float(deductions) if pd.notna(deductions) else 0.0
        expected_net = round(float(gross) - t_val - d_val, 2)
        actual_net = round(float(net), 2)
        diff = round(actual_net - expected_net, 2)

        if abs(diff) > tolerance:
            direction = "higher" if diff > 0 else "lower"
            warnings.append(
                f"Net pay mismatch: expected ~${expected_net:,.2f} "
                f"(Gross ${float(gross):,.2f} - Taxes ${t_val:,.2f} - Deductions ${d_val:,.2f}), "
                f"but got ${actual_net:,.2f} (${abs(diff):,.2f} {direction}—check for reimbursements, "
                f"pre-tax items, or uncategorized lines)."
            )

    # 2. Sanity check for zero/negative gross or negative net
    if pd.notna(gross) and float(gross) <= 0:
        warnings.append("Gross pay is zero or negative—verify if this is a voided/adjustment stub.")
    if pd.notna(net) and float(net) < 0:
        warnings.append("Net pay is negative—verify deductions/garnishments against gross pay.")

    # 3. YTD vs. current period sanity checks
    if pd.notna(gross) and pd.notna(ytd_gross) and float(ytd_gross) + tolerance < float(gross):
        warnings.append(
            f"YTD Gross (${float(ytd_gross):,.2f}) is lower than current Gross Pay (${float(gross):,.2f})."
        )
    if pd.notna(net) and pd.notna(ytd_net) and float(ytd_net) + tolerance < float(net):
        warnings.append(
            f"YTD Net (${float(ytd_net):,.2f}) is lower than current Net Pay (${float(net):,.2f})."
        )

    return warnings


def parse_paystub_with_gemini(
    client: genai.Client,
    model_name: str,
    file_bytes: bytes,
    filename: str,
) -> PayStubExtraction:
    """Send PDF bytes to Gemini and return a validated PayStubExtraction object."""
    prompt = (
        f"You are a precise payroll document parser. Analyze the attached pay stub PDF ({filename}) "
        "and extract structured payroll figures.\n"
        "Rules:\n"
        "1. Multi-stub PDFs: If multiple pay stubs or pay periods appear in the document, select ONLY the "
        "most recent pay stub based on the latest pay date or pay period end date. Do not average, sum, or "
        "pick an earlier stub for current-period fields, and note any earlier stubs in confidence_notes.\n"
        "2. Current vs. YTD: Populate gross_pay, net_pay, taxes, and deductions using ONLY the selected "
        "pay period's amounts. Populate ytd_gross, ytd_net, ytd_taxes, and ytd_deductions using cumulative "
        "year-to-date figures for that same stub when shown.\n"
        "3. Taxes vs. Deductions: Include tax withholdings (e.g., federal, state, local, Social Security/OASDI, "
        "Medicare) in taxes, and non-tax withholdings/deductions (e.g., health/dental/vision, 401(k)/retirement, "
        "garnishments) in deductions. If reimbursements or non-cash items affect the math or look ambiguous, "
        "explain in confidence_notes.\n"
        "4. Formatting: Return numeric fields as plain numbers without '$' or ',' (e.g., 2450.00). "
        "If a value is missing or unclear, return null rather than guessing."
    )

    response = client.models.generate_content(
        model=model_name,
        contents=[
            types.Part.from_bytes(data=file_bytes, mime_type="application/pdf"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=PayStubExtraction,
        ),
    )

    return PayStubExtraction.model_validate_json(response.text)


def build_table_rows(records: list[dict]) -> list[dict]:
    """Flatten record parsed fields + risk metadata for table display and export."""
    rows = []
    for rec in records:
        parsed = rec.get("parsed", {})
        ev = rec.get("evaluation", {})
        flag_codes = [f.get("code", "") for f in ev.get("flags", []) if f.get("code")]
        row = {
            "file_name": rec.get("filename") or rec.get("file_name") or "",
            "risk_level": ev.get("risk_level", "Low"),
            "risk_score": ev.get("risk_score", 0),
            "fraud_flags": ", ".join(flag_codes),
            **parsed,
        }
        row["math_warnings"] = " | ".join(compute_math_warnings(row)) or "OK"
        rows.append(row)
    return rows


init_session_state()

# Sidebar configuration (keeps API key out of code)
with st.sidebar:
    st.header("Gemini Settings")
    api_key = st.text_input(
        "Gemini API Key",
        type="password",
        help="Paste your key from Google AI Studio for this session.",
    )
    model_name = st.selectbox(
        "Model",
        options=["gemini-2.5-flash", "gemini-2.5-pro"],
        index=0,
    )
    st.divider()
    if st.button("Clear Batch / Reset", use_container_width=True, key="sidebar_clear_batch"):
        clear_batch_state()
        st.rerun()
    st.caption("Keys entered here stay in your active session and are not hardcoded in `app.py`.")


st.subheader("1. Upload & Run Batch Extraction")
uploaded_files = st.file_uploader(
    "Upload PDF pay stub(s)",
    type=["pdf"],
    accept_multiple_files=True,
    key=f"paystub_uploader_{st.session_state['uploader_key']}",
)

if uploaded_files:
    st.write(f"**{len(uploaded_files)}** PDF file(s) selected: `{', '.join(f.name for f in uploaded_files)}`")

    col_extract, col_clear_top = st.columns([2, 1])
    with col_extract:
        extract_btn = st.button("Extract All Selected PDFs", type="primary")
    with col_clear_top:
        if st.session_state["records"] and st.button("Clear Batch / Reset", key="top_clear_batch"):
            clear_batch_state()
            st.rerun()

    if extract_btn:
        if not api_key:
            st.error("Please enter your Gemini API key in the sidebar first.")
        else:
            client = genai.Client(api_key=api_key)
            newly_extracted: list[dict] = []
            errors: list[str] = []
            progress = st.progress(0, text="Starting extraction...")

            for i, f in enumerate(uploaded_files, start=1):
                progress.progress(i / len(uploaded_files), text=f"Processing {f.name} ({i}/{len(uploaded_files)})...")
                try:
                    raw_bytes = f.getvalue()
                    parsed = parse_paystub_with_gemini(
                        client=client,
                        model_name=model_name,
                        file_bytes=raw_bytes,
                        filename=f.name,
                    )
                    parsed_dict = parsed.model_dump()
                    evaluation = evaluate_paystub(parsed_dict, file_bytes=raw_bytes)
                    newly_extracted.append(
                        {
                            "filename": f.name,
                            "parsed": parsed_dict,
                            "evaluation": evaluation,
                        }
                    )
                except Exception as exc:
                    errors.append(f"{f.name}: {exc}")

            progress.empty()

            if newly_extracted:
                st.session_state["records"].extend(newly_extracted)
                batch_flags = cross_check_batch(st.session_state["records"])
                apply_batch_flags(st.session_state["records"], batch_flags)
                st.success(f"Extracted {len(newly_extracted)} of {len(uploaded_files)} pay stub(s).")

            for err in errors:
                st.error(f"Failed on {err}")

    with st.expander("Raw PDF Text Preview (pypdf)", expanded=False):
        for f in uploaded_files:
            st.markdown(f"### {f.name}")
            pages = extract_pdf_text(f.getvalue())
            for p in pages:
                st.markdown(f"**Page {p['page']}** ({p['char_count']} chars)")
                st.text_area(
                    label=f"{f.name} — Page {p['page']} text",
                    value=p["text"],
                    height=140,
                    key=f"raw_{st.session_state['uploader_key']}_{f.name}_{p['page']}",
                )


records = st.session_state.get("records", [])
if records:
    st.divider()
    st.subheader("2. Batch Risk Overview")
    summary = summarize_batch_risk(records)
    counts = summary.get("counts", {})

    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Total Stubs", summary.get("total_stubs", len(records)))
    r2.metric("Flagged Stubs", summary.get("flagged_stubs", 0))
    r3.metric("Avg Risk Score", f"{summary.get('average_risk_score', 0.0):.1f}")
    r4.metric(
        "Risk Split (L / M / H)",
        f"{counts.get('Low', 0)} / {counts.get('Medium', 0)} / {counts.get('High', 0)}",
    )

    st.markdown("#### Batch Stubs & Individual Removal")

    def render_formatted_flag_group(title: str, flags: list[dict], empty_label: str) -> None:
        st.markdown(f"**{title}**")
        if not flags:
            st.caption(empty_label)
            return

        for flag in flags:
            code = flag.get("code") or "UNKNOWN_FLAG"
            severity = str(flag.get("severity") or "info").upper()
            points = flag.get("points", 0)
            message = flag.get("message") or "No details provided."
            st.markdown(f"- `{code}` · **{severity}** (`+{points}` pts) — {message}")

    for idx, rec in enumerate(records):
        ev = rec.get("evaluation", {})
        fname = rec.get("filename") or f"Stub #{idx + 1}"
        period = rec.get("parsed", {}).get("pay_period") or "No period"
        level = ev.get("risk_level", "Low")
        score = ev.get("risk_score", 0)
        flags = ev.get("flags", [])
        single_flags = ev.get("single_flags", [])
        batch_flags = ev.get("batch_flags", [])

        col_stub, col_flags, col_remove = st.columns([4, 4, 1])
        with col_stub:
            st.markdown(f"**{fname}** (`{period}`) — **{level}** ({score}/100)")
        with col_flags:
            if flags:
                st.caption(", ".join(f"`{f.get('code')}`" for f in flags if f.get("code")))
            else:
                st.caption("No flags")
        with col_remove:
            if st.button("Remove", key=f"remove_stub_{idx}", type="secondary", use_container_width=True):
                remove_record_at(idx)

        with st.expander(
            f"Flag Details — {fname} ({len(single_flags)} single, {len(batch_flags)} batch)",
            expanded=False,
        ):
            left_col, right_col = st.columns(2)
            with left_col:
                render_formatted_flag_group(
                    "Single-Stub Flags",
                    single_flags,
                    "No single-stub document or math flags.",
                )
            with right_col:
                render_formatted_flag_group(
                    "Cross-Batch Flags",
                    batch_flags,
                    "No cross-batch or duplicate flags.",
                )

    st.subheader("3. Selected Stub Metrics")
    table_rows = build_table_rows(records)
    base_df = pd.DataFrame(table_rows)

    selected_idx = 0
    if len(base_df) > 1:
        selected_idx = st.selectbox(
            "Preview metrics for file:",
            options=range(len(base_df)),
            format_func=lambda idx: f"{base_df.loc[idx, 'file_name']} — {base_df.loc[idx, 'pay_period'] or 'No period'}",
            key="selected_stub_preview",
        )

    row = base_df.loc[selected_idx]
    m1, m2, m3 = st.columns(3)
    m1.metric("Gross Pay", f"${row['gross_pay']:,.2f}" if pd.notna(row.get("gross_pay")) else "—")
    m2.metric("Net Pay", f"${row['net_pay']:,.2f}" if pd.notna(row.get("net_pay")) else "—")
    m3.metric("YTD Gross", f"${row['ytd_gross']:,.2f}" if pd.notna(row.get("ytd_gross")) else "—")

    m4, m5, m6 = st.columns(3)
    m4.metric("Taxes", f"${row['taxes']:,.2f}" if pd.notna(row.get("taxes")) else "—")
    m5.metric("Deductions", f"${row['deductions']:,.2f}" if pd.notna(row.get("deductions")) else "—")
    m6.metric("YTD Net", f"${row['ytd_net']:,.2f}" if pd.notna(row.get("ytd_net")) else "—")

    selected_warnings = compute_math_warnings(row.to_dict())
    if selected_warnings:
        for w in selected_warnings:
            st.warning(w)
    else:
        st.success("Math check passed: current-period figures reconcile within $0.05.")

    st.subheader("4. Review & Edit Extracted Fields")
    st.caption("Click any cell to correct a value or add notes before exporting.")
    edited_df = st.data_editor(
        base_df,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        key=f"editable_paystubs_df_{st.session_state['uploader_key']}",
    )

    st.subheader("5. Export")
    export_records = edited_df.to_dict(orient="records")
    col_csv, col_json = st.columns(2)
    with col_csv:
        st.download_button(
            label="Download Combined CSV",
            data=edited_df.to_csv(index=False),
            file_name="paystubs_extracted.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with col_json:
        st.download_button(
            label="Download Combined JSON",
            data=json.dumps(export_records, indent=2, default=str),
            file_name="paystubs_extracted.json",
            mime="application/json",
            use_container_width=True,
        )
