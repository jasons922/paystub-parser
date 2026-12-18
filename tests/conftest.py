import pytest


def make_record(
    filename: str,
    digest: str,
    pay_date: str = "2026-04-15",
    gross_pay: str = "1500.00",
    ytd_gross: str = "6000.00",
) -> dict:
    return {
        "filename": filename,
        "parsed": {
            "employee_name": "Jordan Taylor",
            "employer_name": "Acme Logistics",
            "pay_date": pay_date,
            "gross_pay": gross_pay,
            "ytd_gross": ytd_gross,
        },
        "evaluation": {
            "risk_score": 0,
            "risk_level": "Low",
            "single_flags": [],
            "batch_flags": [],
            "flags": [],
            "file_info": {"sha256": digest},
        },
    }


def make_flag(
    code: str | None = "TEST_FLAG",
    severity: str | None = "medium",
    points: int | None = 20,
    message: str | None = "Sample flag message.",
    *,
    omit_code: bool = False,
    omit_severity: bool = False,
    omit_points: bool = False,
    omit_message: bool = False,
) -> dict:
    flag: dict = {}
    if not omit_code:
        flag["code"] = code
    if not omit_severity:
        flag["severity"] = severity
    if not omit_points:
        flag["points"] = points
    if not omit_message:
        flag["message"] = message
    return flag


@pytest.fixture
def sample_batch_records() -> list[dict]:
    return [
        make_record(
            "stub_1.pdf",
            "dup_hash_123",
            pay_date="2026-04-15",
            gross_pay="1500.00",
            ytd_gross="6000.00",
        ),
        make_record(
            "stub_1_dup.pdf",
            "dup_hash_123",
            pay_date="2026-04-29",
            gross_pay="1500.00",
            ytd_gross="7500.00",
        ),
    ]
