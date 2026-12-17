# Automated PDF Pay Stub Parser (Beta)

[![Streamlit App](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://paystub-parser.streamlit.app/)

A lightweight Streamlit web app that extracts key structured fields from PDF pay stubs into an editable table and downloadable CSV/JSON—built to eliminate manual data entry for accountants, bookkeepers, and mortgage brokers.

## Features
- **Structured Field Extraction:** Pulls `gross_pay`, `net_pay`, `taxes`, `deductions`, `ytd_gross`, `ytd_net`, and `pay_period` using Gemini (`google-genai`) and Pydantic schemas.
- **Multi-Stub PDF Support:** Automatically detects multi-stub PDFs and extracts the latest pay period.
- **Batch Processing & In-Browser Editing:** Upload multiple PDFs at once, review summary metrics, and edit any extracted value directly in the browser before exporting.
- **Automated Math-Check Warnings:** Flags mismatches between gross pay, taxes, deductions, and net pay (within a $0.05 tolerance), plus zero/negative pay and YTD sanity checks.
- **One-Click Export:** Download combined results as CSV or JSON.

## Privacy & Data Handling
- **Session-Based API Keys:** Users enter their own Gemini API key in the sidebar for the active browser session—no keys are hardcoded or stored in the repository.
- **Stateless Processing:** Uploaded PDFs are processed in memory and are not saved to disk.
- **Beta Testing Notice:** Please use **anonymized, redacted, or sample PDFs** during beta testing. Do not upload real, unredacted pay stubs containing SSNs or sensitive personal information.

## How to Use (Hosted App)
1. Open the app URL in your browser.
2. Paste your Gemini API key into the sidebar.
3. Upload one or more anonymized/sample PDF pay stubs.
4. Click **Extract All Selected PDFs**.
5. Review the extracted metrics and any math-check warnings, edit cells in the table if needed, and export to CSV or JSON.

## Run Locally
If you prefer to run the parser on your own machine:

```bash
git https://github.com/jasons922/paystub-parser.git
cd paystub-parser
pip install -r requirements.txt
streamlit run app.py
