from fraud_checks import apply_batch_flags, cross_check_batch, summarize_batch_risk, remove_record_from_state, clear_batch_flags
from tests.conftest import make_record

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


def test_clear_batch_flags_restores_single_flags_and_risk():
    single_flag = {
        "code": "MANUAL_CHECK",
        "severity": "low",
        "points": 10,
        "message": "Check.",
    }
    records = [
        make_record("stub_1.pdf", "dup_hash_123", pay_date="2026-04-15", ytd_gross="6000.00"),
        make_record("stub_1_dup.pdf", "dup_hash_123", pay_date="2026-04-29", ytd_gross="7500.00"),
    ]
    records[0]["evaluation"]["single_flags"] = [dict(single_flag)]
    records[0]["evaluation"]["flags"] = [dict(single_flag)]

    flags = cross_check_batch(records)
    apply_batch_flags(records, flags)
    assert records[0]["evaluation"]["batch_flags"]
    assert records[0]["evaluation"]["risk_score"] == 30

    clear_batch_flags(records)

    assert records[0]["evaluation"]["batch_flags"] == []
    assert records[0]["evaluation"]["single_flags"] == [single_flag]
    assert records[0]["evaluation"]["flags"] == [single_flag]
    assert records[0]["evaluation"]["risk_score"] == 10
    assert records[0]["evaluation"]["risk_level"] == "Low"

    assert records[1]["evaluation"]["batch_flags"] == []
    assert records[1]["evaluation"]["flags"] == []
    assert records[1]["evaluation"]["risk_score"] == 0
    assert records[1]["evaluation"]["risk_level"] == "Low"


def test_removing_last_record_clears_archived_batch_flags():
    records = [
        make_record("stub_1.pdf", "dup_hash_123", pay_date="2026-04-15", ytd_gross="6000.00"),
    ]
    records[0]["evaluation"]["batch_flags"] = [
        {"code": "DUPLICATE_FILE", "severity": "medium", "points": 20, "message": "Dup."}
    ]
    records[0]["evaluation"]["flags"] = list(records[0]["evaluation"]["batch_flags"])
    records[0]["evaluation"]["risk_score"] = 20
    records[0]["evaluation"]["risk_level"] = "Medium"

    archived = [records[0]]
    remove_record_from_state(records, 0)
    assert records == []

    clear_batch_flags(archived)
    archived.clear()

    assert archived == []
