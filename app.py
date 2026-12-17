import io
import json
from typing import Optional
import pandas as pd
import streamlit as st
from google import genai
from google.genai import types
from pypdf import PdfReader
from pydantic import BaseModel, Field

st.set_page_config(page_title="Pay Stub Parser", layout="wide")
st.title("Pay Stub Parser — Batch & Editable Extraction")
st.caption(
    "Upload one or more PDF pay stubs to extract gross pay, net pay, taxes, deductions, "
    "and YTD totals—edit values in the table, then export CSV or JSON."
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
    if st.button("Clear Extracted Results", use_container_width=True):
        st.session_state.pop("batch_records", None)
        st.rerun()
    st.caption("Keys entered here stay in your active session and are not hardcoded in `app.py`.")


uploaded_files = st.file_uploader(
    "Upload PDF pay stub(s)",
    type=["pdf"],
    accept_multiple_files=True,
)

if uploaded_files:
    st.subheader("1. Run Batch Extraction")
    st.write(f"**{len(uploaded_files)}** PDF file(s) selected: `{', '.join(f.name for f in uploaded_files)}`")

    extract_btn = st.button("Extract All Selected PDFs", type="primary")

    if extract_btn:
        if not api_key:
            st.error("Please enter your Gemini API key in the sidebar first.")
        else:
            client = genai.Client(api_key=api_key)
            records = []
            errors = []
            progress = st.progress(0, text="Starting extraction...")

            for i, f in enumerate(uploaded_files, start=1):
                progress.progress(i / len(uploaded_files), text=f"Processing {f.name} ({i}/{len(uploaded_files)})...")
                try:
                    parsed = parse_paystub_with_gemini(
                        client=client,
                        model_name=model_name,
                        file_bytes=f.getvalue(),
                        filename=f.name,
                    )
                    records.append({"file_name": f.name, **parsed.model_dump()})
                except Exception as exc:
                    errors.append(f"{f.name}: {exc}")

            progress.empty()
            if records:
                st.session_state["batch_records"] = records
                st.success(f"Extracted {len(records)} of {len(uploaded_files)} pay stub(s).")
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
                    key=f"raw_{f.name}_{p['page']}",
                )

    batch_records = st.session_state.get("batch_records")
    if batch_records:
        st.subheader("2. Summary Metrics (First / Selected Row)")
        base_df = pd.DataFrame(batch_records)
        base_df["math_warnings"] = [
            " | ".join(compute_math_warnings(rec)) or "OK"
            for rec in base_df.to_dict(orient="records")
        ]

        selected_idx = 0
        if len(base_df) > 1:
            selected_idx = st.selectbox(
                "Preview metrics for file:",
                options=range(len(base_df)),
                format_func=lambda idx: f"{base_df.loc[idx, 'file_name']} — {base_df.loc[idx, 'pay_period'] or 'No period'}",
            )

        row = base_df.loc[selected_idx]
        m1, m2, m3 = st.columns(3)
        m1.metric("Gross Pay", f"${row['gross_pay']:,.2f}" if pd.notna(row["gross_pay"]) else "—")
        m2.metric("Net Pay", f"${row['net_pay']:,.2f}" if pd.notna(row["net_pay"]) else "—")
        m3.metric("YTD Gross", f"${row['ytd_gross']:,.2f}" if pd.notna(row["ytd_gross"]) else "—")

        m4, m5, m6 = st.columns(3)
        m4.metric("Taxes", f"${row['taxes']:,.2f}" if pd.notna(row["taxes"]) else "—")
        m5.metric("Deductions", f"${row['deductions']:,.2f}" if pd.notna(row["deductions"]) else "—")
        m6.metric("YTD Net", f"${row['ytd_net']:,.2f}" if pd.notna(row["ytd_net"]) else "—")

        selected_warnings = compute_math_warnings(row.to_dict())
        if selected_warnings:
            for w in selected_warnings:
                st.warning(w)
        else:
            st.success("Math check passed: current-period figures reconcile within $0.05.")

        st.subheader("3. Review & Edit Extracted Fields")
        st.caption("Click any cell to correct a value or add notes before exporting.")
        edited_df = st.data_editor(
            base_df,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            key="editable_paystubs_df",
        )

        st.subheader("4. Export")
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
