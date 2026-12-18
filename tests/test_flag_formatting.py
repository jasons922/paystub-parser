from app import format_flag_group
from tests.conftest import make_flag


def test_separates_single_and_batch_flags_with_details():
    single = [
        make_flag(
            code="GROSS_NET_MISMATCH",
            severity="high",
            points=35,
            message="Net pay differs from gross minus taxes and deductions.",
        )
    ]
    batch = [
        make_flag(
            code="DUPLICATE_FILE",
            severity="medium",
            points=20,
            message="Identical SHA-256 hash seen in another stub.",
        )
    ]

    single_lines = format_flag_group("Single-Stub Flags", single, "No single flags.")
    batch_lines = format_flag_group("Cross-Batch Flags", batch, "No batch flags.")

    assert single_lines == [
        "**Single-Stub Flags**",
        "- `GROSS_NET_MISMATCH` · **HIGH** (`+35` pts) — Net pay differs from gross minus taxes and deductions.",
    ]
    assert batch_lines == [
        "**Cross-Batch Flags**",
        "- `DUPLICATE_FILE` · **MEDIUM** (`+20` pts) — Identical SHA-256 hash seen in another stub.",
    ]


def test_empty_flags_returns_empty_label():
    assert format_flag_group("Single-Stub Flags", [], "No single-stub flags.") == [
        "**Single-Stub Flags**",
        "No single-stub flags.",
    ]
    assert format_flag_group("Cross-Batch Flags", [], "No cross-batch flags.") == [
        "**Cross-Batch Flags**",
        "No cross-batch flags.",
    ]


def test_missing_or_null_fields_use_safe_defaults():
    flags = [
        make_flag(omit_code=True, omit_severity=True, omit_points=True, omit_message=True),
        make_flag(code=None, severity=None, points=None, message=None),
    ]

    lines = format_flag_group("Flags", flags, "Empty")

    expected_line = "- `UNKNOWN_FLAG` · **INFO** (`+0` pts) — No details provided."
    assert lines == ["**Flags**", expected_line, expected_line]


def test_zero_points_kept_distinct_from_missing_and_none():
    flags = [
        make_flag(code="ZERO_PTS", severity="low", points=0, message="Zero point flag."),
        make_flag(code="OMITTED_PTS", severity="low", omit_points=True, message="Omitted points."),
        make_flag(code="NONE_PTS", severity="low", points=None, message="None points."),
    ]

    lines = format_flag_group("Flags", flags, "Empty")

    assert "`+0` pts" in lines[1]
    assert "`+0` pts" in lines[2]
    assert "`+0` pts" in lines[3]

    # Check the header/badge portion before the message separator (" — "),
    # since the message itself legitimately says "None points."
    badge_part = lines[3].split(" — ", 1)[0]
    assert "None" not in badge_part
