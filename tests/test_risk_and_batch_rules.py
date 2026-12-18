import pytest

from tests.conftest import make_record

# Replace `your_module` with the module(s) exporting these functions.
from fraud_checks import (
    apply_batch_flags,
    calculate_risk_summary,
    cross_check_batch,
    remove_record_from_state,
)



@pytest.mark.parametrize(
    ("points_list", "expected_score", "expected_level"),
    [
        ([], 0, "Low"),
        ([0, None, {}], 0, "Low"),
        ([19], 19, "Low"),
        ([20], 20, "Medium"),
        ([35, 14], 49, "Medium"),
        ([35, 15], 50, "High"),
        ([60, 60], 100, "High"),
    ],
)
def test_calculate_risk_summary_boundaries(points_list, expected_score, expected_level):
    flags = [
        {} if isinstance(item, dict) else {"points": item}
        for item in points_list
    ]
    score, level = calculate_risk_summary(flags)
    assert score == expected_score
    assert level == expected_level


def test_isolated_ytd_gross_regression_flag():
    records = [
        make_record("s1.pdf", "h1", pay_date="2026-01-15", gross_pay="1500.00", ytd_gross="6000.00"),
        make_record("s2.pdf", "h2", pay_date="2026-01-29", gross_pay="1500.00", ytd_gross="5000.00"),
    ]

    batch_flags = cross_check_batch(records)
    codes = [f["code"] for f in batch_flags[1]]
    assert "YTD_GROSS_REGRESSION" in codes
    assert "YTD_DELTA_MISMATCH" not in codes

    apply_batch_flags(records, batch_flags)
    assert records[1]["evaluation"]["risk_score"] == 35
    assert records[1]["evaluation"]["risk_level"] == "Medium"


def test_isolated_ytd_delta_mismatch_flag():
    records = [
        make_record("s1.pdf", "h1", pay_date="2026-02-01", gross_pay="1500.00", ytd_gross="3000.00"),
        make_record("s2.pdf", "h2", pay_date="2026-02-15", gross_pay="1500.00", ytd_gross="6000.00"),
    ]

    batch_flags = cross_check_batch(records)
    codes = [f["code"] for f in batch_flags[1]]
    assert codes == ["YTD_DELTA_MISMATCH"]

    apply_batch_flags(records, batch_flags)
    assert records[1]["evaluation"]["risk_score"] == 20
    assert records[1]["evaluation"]["risk_level"] == "Medium"


def test_isolated_non_sequential_pay_date_flag():
    records = [
        make_record("s1.pdf", "h1", pay_date="2026-03-15", gross_pay="1500.00", ytd_gross="4500.00"),
        make_record("s2.pdf", "h2", pay_date="2026-03-15", gross_pay="1500.00", ytd_gross="6000.00"),
    ]

    batch_flags = cross_check_batch(records)
    codes = [f["code"] for f in batch_flags[1]]
    assert codes == ["NON_SEQUENTIAL_PAY_DATE"]

    apply_batch_flags(records, batch_flags)
    assert records[1]["evaluation"]["risk_score"] == 20


def test_isolated_pay_frequency_shift_flag():
    records = [
        make_record("s1.pdf", "h1", pay_date="2026-01-01", gross_pay="1500.00", ytd_gross="1500.00"),
        make_record("s2.pdf", "h2", pay_date="2026-01-15", gross_pay="1500.00", ytd_gross="3000.00"),
        make_record("s3.pdf", "h3", pay_date="2026-02-15", gross_pay="1500.00", ytd_gross="4500.00"),
    ]

    batch_flags = cross_check_batch(records)
    codes = [f["code"] for f in batch_flags[2]]
    assert "PAY_FREQUENCY_SHIFT" in codes


def test_duplicate_removal_clears_symmetric_flags_and_preserves_single_flags():
    single_flag = {"code": "MANUAL_CHECK", "severity": "low", "points": 10, "message": "Check."}
    records = [
        make_record("s1.pdf", "dup", pay_date="2026-04-01", gross_pay="1500.00", ytd_gross="1500.00"),
        make_record("s2.pdf", "dup", pay_date="2026-04-15", gross_pay="1500.00", ytd_gross="3000.00"),
    ]
    records[0]["evaluation"]["single_flags"] = [dict(single_flag)]
    records[0]["evaluation"]["flags"] = [dict(single_flag)]

    initial = cross_check_batch(records)
    apply_batch_flags(records, initial)
    assert records[0]["evaluation"]["risk_score"] == 30  # 10 single + 20 duplicate

    remove_record_from_state(records, 1)

    assert len(records) == 1
    assert records[0]["evaluation"]["batch_flags"] == []
    assert records[0]["evaluation"]["single_flags"] == [single_flag]
    assert records[0]["evaluation"]["flags"] == [single_flag]
    assert records[0]["evaluation"]["risk_score"] == 10
    assert records[0]["evaluation"]["risk_level"] == "Low"
