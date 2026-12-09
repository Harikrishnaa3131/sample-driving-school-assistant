"""Independent verification test suite for Questions 1 & 2, read-only guardrails, and refusal behavior.

The expected values in these tests are computed using an INDEPENDENT pure-Python `openpyxl`
stream directly from `data/assignment-data.xlsx`, completely separate from the SQLite SQL layer
in `src/analytics.py`.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

import openpyxl
import pytest

from src.analytics import DrivingSchoolAnalytics
from src.assistant import DrivingSchoolAssistant
from src.ingestion import ReadOnlyDataWarehouse

EXCEL_PATH = "data/assignment-data.xlsx"
PDF_PATH = "data/student-handbook.pdf"


def _read_sheet_dicts(wb: openpyxl.Workbook, sheet_name: str) -> list[dict[str, Any]]:
    ws = wb[sheet_name]
    rows_iter = ws.iter_rows(values_only=True)
    headers = [str(h).strip() for h in next(rows_iter)]
    out: list[dict[str, Any]] = []
    for r in rows_iter:
        if all(c is None for c in r):
            continue
        out.append(dict(zip(headers, r)))
    return out


def _ym(val: Any) -> str:
    if isinstance(val, (dt.datetime, dt.date)):
        return val.strftime("%Y-%m")
    if isinstance(val, str) and len(val) >= 7:
        return val[:7]
    return ""


def independent_openpyxl_q1_and_q2() -> tuple[dict[str, float], dict[str, tuple[int, int]]]:
    """Compute Q1 (Oct 2026 branch cash collected) and Q2 (Sep vs Oct 2026 registrations) without SQL."""
    wb = openpyxl.load_workbook(EXCEL_PATH, read_only=True, data_only=True)
    try:
        branches = _read_sheet_dicts(wb, "branches")
        students = _read_sheet_dicts(wb, "students")
        bookings = _read_sheet_dicts(wb, "bookings")
        payments = _read_sheet_dicts(wb, "payments")
    finally:
        wb.close()

    branch_id_to_code = {int(b["branch_id"]): str(b["branch_code"]) for b in branches}
    booking_to_branch = {int(b["booking_id"]): int(b["branch_id"]) for b in bookings}

    rev_by_code: dict[str, float] = defaultdict(float)
    for p in payments:
        if str(p["status"]).strip() == "paid" and _ym(p["paid_date"]) == "2026-10":
            b_id = booking_to_branch[int(p["booking_id"])]
            code = branch_id_to_code[b_id]
            rev_by_code[code] += float(p["amount_aed"])
    expected_q1 = {k: round(v, 2) for k, v in rev_by_code.items()}

    sep_counts: dict[str, int] = defaultdict(int)
    oct_counts: dict[str, int] = defaultdict(int)
    for s in students:
        ym_val = _ym(s["registration_completed_date"])
        code = branch_id_to_code[int(s["branch_id"])]
        if ym_val == "2026-09":
            sep_counts[code] += 1
        elif ym_val == "2026-10":
            oct_counts[code] += 1

    expected_q2 = {code: (sep_counts[code], oct_counts[code]) for code in branch_id_to_code.values()}
    return expected_q1, expected_q2


@pytest.fixture(scope="module")
def analytics() -> DrivingSchoolAnalytics:
    wh = ReadOnlyDataWarehouse(EXCEL_PATH, PDF_PATH)
    return DrivingSchoolAnalytics(wh)


def test_q1_branch_revenue_matches_independent_openpyxl(analytics: DrivingSchoolAnalytics) -> None:
    expected_q1, _ = independent_openpyxl_q1_and_q2()
    res = analytics.q1_branch_revenue_last_month()

    assert res["period"].startswith("October 2026")
    actual_by_branch = {r["branch_code"]: r["gross_collected_aed"] for r in res["rows"]}
    assert actual_by_branch == expected_q1
    assert res["totals"]["gross_collected_aed"] == round(sum(expected_q1.values()), 2)
    assert res["totals"]["gross_collected_aed"] == 105934.41


def test_q2_branch_registrations_matches_independent_openpyxl(analytics: DrivingSchoolAnalytics) -> None:
    _, expected_q2 = independent_openpyxl_q1_and_q2()
    res = analytics.q2_branch_registrations_comparison()

    for row in res["rows"]:
        code = row["branch_code"]
        exp_sep, exp_oct = expected_q2[code]
        assert row["sep_2026_registrations"] == exp_sep
        assert row["oct_2026_registrations"] == exp_oct
        assert row["mom_change"] == exp_oct - exp_sep

    assert res["totals"]["sep_2026_registrations"] == 90
    assert res["totals"]["oct_2026_registrations"] == 93
    assert res["totals"]["mom_change"] == 3


def test_read_only_sql_blocks_mutations() -> None:
    wh = ReadOnlyDataWarehouse(EXCEL_PATH, PDF_PATH)
    for bad_sql in [
        "DELETE FROM bookings",
        "UPDATE payments SET amount_aed = 0",
        "DROP TABLE students",
        "INSERT INTO branches VALUES (99, 'X', 'X', 'X', '2026-01-01')",
        "SELECT * FROM branches; DROP TABLE branches",
    ]:
        with pytest.raises(PermissionError):
            wh.execute_read_only_sql(bad_sql)


def test_assistant_refuses_out_of_scope_questions() -> None:
    assistant = DrivingSchoolAssistant(EXCEL_PATH, PDF_PATH)
    answer, tools = assistant.ask("What is the weather in Dubai tomorrow and our competitor's prices?", force_offline=True)
    assert "cannot answer" in answer.lower()
    assert tools == []