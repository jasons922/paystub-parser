from fraud_checks import apply_batch_flags, cross_check_batch, summarize_batch_risk
from tests.conftest import make_record


def remove_record_from_state(records: list[dict], index: int) -> list[dict]:
    if 0 <= index < len(records):
        records.pop(index)
        if records:
            updated_flags = cross_check_batch(records)
            apply_batch_flags(records, updated_flags)
    return records


def test_resetting_session_state_clears_records_and_summary_metrics(sample_batch_records):
    session_state: dict[str, list[dict]] = {"records": sample_batch_records}

    batch_flags = cross_check_batch(session_state["records"])
    apply_batch_flags(session_state["records"], batch_flags)
    initial_summary = summarize_batch_risk(session_state["records"])

    assert initial_summary["total_stubs"] == 2
    assert initial_summary["flagged_stubs"] == 2
    assert initial_summary["counts"]["Medium"] == 2
    assert initial_summary["average_risk_score"] == 20.0

    session_state["records"].clear()

    cleared_flags = cross_check_batch(session_state["records"])
    cleared_summary = summarize_batch_risk(session_state["records"])

    assert session_state["records"] == []
    assert cleared_flags == []
    assert cleared_summary == {
        "total_stubs": 0,
        "counts": {"Low": 0, "Medium": 0, "High": 0},
        "average_risk_score": 0.0,
        "flagged_stubs": 0,
    }



def test_removing_duplicate_stub_recomputes_remaining_batch_flags():
    records = [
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
        make_record(
            "stub_2.pdf",
            "unique_hash_456",
            pay_date="2026-05-13",
            gross_pay="1500.00",
            ytd_gross="9000.00",
        ),
    ]

    initial_flags = cross_check_batch(records)
    apply_batch_flags(records, initial_flags)
    assert records[0]["evaluation"]["risk_score"] == 20
    assert records[1]["evaluation"]["risk_score"] == 20

    remove_record_from_state(records, 1)

    assert len(records) == 2
    assert [r["filename"] for r in records] == ["stub_1.pdf", "stub_2.pdf"]
    assert records[0]["evaluation"]["batch_flags"] == []
    assert records[0]["evaluation"]["flags"] == []
    assert records[0]["evaluation"]["risk_score"] == 0
    assert records[0]["evaluation"]["risk_level"] == "Low"
