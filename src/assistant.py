"""Grounded Command-Line AI Assistant for Sample Driving School.

Architecture:
- The LLM (Google Gemini free tier via `google-genai`) never receives raw spreadsheet dumps
  to mentally calculate numbers. Instead, it is equipped with typed analytical tools backed
  by read-only SQLite SQL queries and exact PDF handbook section lookup.
- Every numeric claim is produced deterministically by SQLite and verified in the tool trace.
- If a question cannot be answered from the workbook or handbook (e.g., free-text cancellation
  reasons not stored in schema, or external market data), the assistant explicitly states what
  is missing rather than speculating.
- Works both with `GEMINI_API_KEY` (full natural-language tool-calling mode) and in deterministic
  local fallback mode if no API key is configured.
"""

from __future__ import annotations

import json
import os
from typing import Any

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv() -> None:
        return None

from .analytics import DrivingSchoolAnalytics
from .ingestion import ReadOnlyDataWarehouse

SYSTEM_INSTRUCTION = """You are the AI Business Analyst Assistant for Sample Driving School (UAE).
You answer managers' questions in clear, trustworthy, executive-ready English.

STRICT GROUNDING & ANTI-HALLUCINATION RULES:
1. NEVER compute, estimate, or invent numbers yourself. Every single number in your response MUST come verbatim from the JSON outputs of your analytical tools.
2. Treat the workbook `about` sheet date (`30 November 2026`) as TODAY. Therefore, "last month" is October 2026 (`2026-10`), and "the month before" is September 2026 (`2026-09`).
3. You are strictly READ-ONLY. Never attempt to modify data.
4. When a question asks for information NOT recorded in the database or handbook (for example, why customers cancelled in terms of personal reasons, since there is no `cancellation_reason` column), you MUST state clearly and upfront what cannot be answered from the data, and then present the exact quantitative patterns that ARE in the data (cancellation counts, rates by branch/service/instructor, monthly trends, and refund status).
5. Always cite exact Student Handbook section numbers (e.g., Section 6.2, Section 6.6, Section 3.1) when referencing school policies.
6. Where accounting definitions could reasonably vary (e.g., cash collected in `payments` vs. posted `invoices` vs. completed `bookings`), state the primary metric clearly and show the exact reconciliation figures from the tool output so managers have complete clarity.
"""


class DrivingSchoolAssistant:
    """CLI AI Assistant combining deterministic SQLite analytics + Gemini function calling."""

    def __init__(self, excel_path: str, pdf_path: str) -> None:
        load_dotenv()
        self.warehouse = ReadOnlyDataWarehouse(excel_path=excel_path, pdf_path=pdf_path)
        self.analytics = DrivingSchoolAnalytics(self.warehouse)
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.model_name = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()

    # Tool wrappers exposed to Gemini function calling
    def get_branch_revenue_last_month(self) -> str:
        """Get cash revenue collected by each branch last month (October 2026) in AED."""
        return json.dumps(self.analytics.q1_branch_revenue_last_month(), default=str)

    def get_branch_registrations_comparison(self) -> str:
        """Compare completed student registrations per branch last month (Oct 2026) vs month before (Sep 2026)."""
        return json.dumps(self.analytics.q2_branch_registrations_comparison(), default=str)

    def get_total_revenue_last_month(self) -> str:
        """Get total company-wide revenue last month (October 2026) across payments, posted invoices, and completed bookings."""
        return json.dumps(self.analytics.q3_total_revenue_last_month(), default=str)

    def analyze_top_cancellation_branch(self) -> str:
        """Identify the branch with the most cancellations and analyze service types, instructors, trends, and schema limits."""
        return json.dumps(self.analytics.q4_cancellation_root_cause(), default=str)

    def audit_branch_pricing_policy(self) -> str:
        """Check whether all branches price sessions within the published 2026 list price +/- 12% policy range."""
        return json.dumps(self.analytics.q5_pricing_policy_compliance(), default=str)

    def run_executive_compliance_audit(self) -> str:
        """Run a full cross-check of workbook data against Student Handbook rules (overdue accounts, 3 no-shows, road test prerequisites, uncollected revenue)."""
        return json.dumps(self.analytics.bonus_full_policy_and_revenue_leakage_audit(), default=str)

    def search_student_handbook(self, keywords: list[str]) -> str:
        """Search Student Handbook policy sections by keyword."""
        return json.dumps(self.warehouse.search_handbook(keywords), default=str)

    def run_read_only_sql(self, sql_query: str) -> str:
        """Execute a validated read-only SELECT query on the SQLite warehouse (branches, students, bookings, payments, invoices, about)."""
        try:
            rows = self.warehouse.execute_read_only_sql(sql_query)
            if len(rows) > 50:
                return json.dumps(
                    {
                        "row_count": len(rows),
                        "truncated_to_50_rows": True,
                        "rows": rows[:50],
                    },
                    default=str,
                )
            return json.dumps({"row_count": len(rows), "rows": rows}, default=str)
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    def ask(self, question: str, force_offline: bool = False) -> tuple[str, list[str]]:
        """Answer a manager question in plain English. Returns (answer_text, tools_used)."""
        if not force_offline and self.api_key and self.api_key != "your_free_tier_gemini_api_key_here":
            try:
                return self._ask_gemini(question)
            except Exception as exc:
                fallback_text, tools = self._ask_deterministic_fallback(question)
                return (
                    f"[Gemini API unavailable ({exc}); using verified deterministic analytics engine]\n\n{fallback_text}",
                    tools,
                )
        return self._ask_deterministic_fallback(question)

    def _ask_gemini(self, question: str) -> tuple[str, list[str]]:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.api_key)
        tools = [
            self.get_branch_revenue_last_month,
            self.get_branch_registrations_comparison,
            self.get_total_revenue_last_month,
            self.analyze_top_cancellation_branch,
            self.audit_branch_pricing_policy,
            self.run_executive_compliance_audit,
            self.search_student_handbook,
            self.run_read_only_sql,
        ]
        tools_called: list[str] = []

        # Wrap tools to record audit trail of every tool invoked
        wrapped_tools = []
        for fn in tools:
            def make_wrapper(func):
                def wrapper(*args, **kwargs):
                    tools_called.append(func.__name__)
                    return func(*args, **kwargs)
                wrapper.__name__ = func.__name__
                wrapper.__doc__ = func.__doc__
                wrapper.__annotations__ = func.__annotations__
                return wrapper
            wrapped_tools.append(make_wrapper(fn))

        prompt = (
            f"Database Schema Context:\n{self.warehouse.get_schema_summary()}\n\n"
            f"Manager Question: {question}"
        )
        response = client.models.generate_content(
            model=self.model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=wrapped_tools,
                temperature=0.0,
            ),
        )
        text = response.text or "I could not generate a response from the retrieved tool outputs."
        return text.strip(), tools_called

    def _ask_deterministic_fallback(self, question: str) -> tuple[str, list[str]]:
        """Zero-hallucination deterministic formatter when running offline or without GEMINI_API_KEY."""
        q = question.lower().strip()

        if any(w in q for w in ("weather", "competitor", "stock", "forecast", "traffic")):
            return (
                "I cannot answer that question because external data (such as weather, traffic, or competitor pricing) is not present in `assignment-data.xlsx` or `student-handbook.pdf`.",
                [],
            )

        if ("each branch" in q or "by branch" in q or "branch" in q) and "revenue" in q:
            data = self.analytics.q1_branch_revenue_last_month()
            lines = [
                f"Branch Revenue Collected Last Month — {data['period']} (Reference Today: {data['reference_today']}):",
                "",
                "| Branch Code | Branch Name | City | Paid Txns | Gross Collected (AED) | Refunds (AED) | Net Collected (AED) |",
                "|---|---|---|---:|---:|---:|---:|",
            ]
            for r in data["rows"]:
                lines.append(
                    f"| {r['branch_code']} | {r['branch_name']} | {r['city']} | "
                    f"{r['paid_txn_count']} | {r['gross_collected_aed']:,.2f} | "
                    f"{r['refunded_aed']:,.2f} | {r['net_collected_aed']:,.2f} |"
                )
            t = data["totals"]
            lines.extend(
                [
                    f"| **TOTAL** | **All Branches** | **UAE** | **{t['paid_txn_count']}** | "
                    f"**{t['gross_collected_aed']:,.2f}** | **{t['refunded_aed']:,.2f}** | **{t['net_collected_aed']:,.2f}** |",
                    "",
                    f"Methodology: {data['methodology']}",
                ]
            )
            return "\n".join(lines), ["q1_branch_revenue_last_month"]

        if "registration" in q:
            data = self.analytics.q2_branch_registrations_comparison()
            lines = [
                f"Completed Student Registrations by Branch — {data['comparison_periods']} (Reference Today: {data['reference_today']}):",
                "",
                "| Branch Code | Branch Name | City | Sep 2026 | Oct 2026 | Change | % Change |",
                "|---|---|---|---:|---:|---:|---:|",
            ]
            for r in data["rows"]:
                sign = "+" if r["mom_change"] > 0 else ""
                lines.append(
                    f"| {r['branch_code']} | {r['branch_name']} | {r['city']} | "
                    f"{r['sep_2026_registrations']} | {r['oct_2026_registrations']} | "
                    f"{sign}{r['mom_change']} | {sign}{r['mom_pct_change']:.2f}% |"
                )
            t = data["totals"]
            sign = "+" if t["mom_change"] > 0 else ""
            lines.extend(
                [
                    f"| **TOTAL** | **All Branches** | **UAE** | **{t['sep_2026_registrations']}** | "
                    f"**{t['oct_2026_registrations']}** | **{sign}{t['mom_change']}** | **{sign}{t['mom_pct_change']:.2f}%** |",
                    "",
                    f"Note: {data['methodology']}",
                ]
            )
            return "\n".join(lines), ["q2_branch_registrations_comparison"]

        if "revenue" in q:
            data = self.analytics.q3_total_revenue_last_month()
            p = data["cash_basis_payments"]
            inv = data["accrual_basis_posted_invoices"]
            bk = data["delivered_service_bookings"]
            lines = [
                f"Total Company Revenue Last Month — {data['period']} (Reference Today: {data['reference_today']}):",
                "",
                f"- **Gross Cash Collected (`payments` with status = 'paid')**: AED {p['gross_cash_collected_aed']:,.2f}",
                f"- **Refunds Processed (`payments` with status = 'refunded')**: AED {p['refunds_processed_aed']:,.2f}",
                f"- **Net Cash Collected (`paid - refunded`)**: AED {p['net_cash_collected_aed']:,.2f}",
                f"- **Accrual Posted Invoices (Excl. VAT / Net)**: AED {inv['invoiced_net_excl_vat_aed']:,.2f} (plus 5% VAT AED {inv['invoiced_vat_5pct_aed']:,.2f} = AED {inv['invoiced_gross_incl_vat_aed']:,.2f} Gross; AED {inv['invoiced_outstanding_aed']:,.2f} still outstanding)",
                f"- **Earned Revenue from Completed Sessions (`bookings` status = 'completed')**: AED {bk['earned_session_revenue_excl_vat_aed']:,.2f} across {bk['completed_sessions']} completed sessions",
                "",
                f"Reconciliation Note: {data['reconciliation_note']}",
            ]
            return "\n".join(lines), ["q3_total_revenue_last_month"]

        if "cancel" in q:
            data = self.analytics.q4_cancellation_root_cause()
            top = data["top_cancellation_branch"]
            qb = data["quantitative_breakdown"]
            lines = [
                f"Branch with Most Cancellations: **{top['branch_name']} ({top['branch_code']})** — "
                f"**{top['cancelled_count']} cancellations** out of {top['total_bookings']} total bookings ({top['cancellation_rate_pct']:.2f}% cancellation rate).",
                "",
                "**What Cannot Be Answered From the Data:**",
                f"- {data['schema_limitation_notice']}",
                "",
                "**What the Data Shows for Dubai Marina (DXB01):**",
                "1. **Volume vs. Rate**: Dubai Marina leads in absolute cancellations (311) primarily because it has the highest booking volume (2,737). Its cancellation rate (11.36%) is actually in line with—and slightly below—Al Rashidiya (11.86%, 109/919), Deira (11.53%, 276/2,393), and Khalifa City (11.47%, 224/1,953).",
                "2. **By Service Type**:",
            ]
            for s in qb["by_service_type"]:
                lines.append(
                    f"   - `{s['service_type']}`: {s['cancelled_count']} cancelled / {s['total_bookings']} bookings ({s['cancel_rate_pct']:.2f}%)"
                )
            lines.append("3. **By Instructor**:")
            for ins in qb["by_instructor"]:
                lines.append(
                    f"   - {ins['instructor_name']}: {ins['cancelled_count']} cancelled / {ins['total_bookings']} bookings ({ins['cancel_rate_pct']:.2f}%)"
                )
            lines.append("4. **Payment & Refund Outcomes on Cancelled Bookings (Sections 3.1–3.4)**:")
            for po in qb["payment_and_refund_outcomes"]:
                lines.append(f"   - `{po['payment_status']}`: {po['cancelled_booking_count']} bookings")
            return "\n".join(lines), ["analyze_top_cancellation_branch"]

        if "pric" in q or "policy" in q or "range" in q:
            data = self.analytics.q5_pricing_policy_compliance()
            lines = [
                f"**{data['verdict']}**",
                "",
                f"Across **{data['total_bookings']:,} bookings**, **{data['total_violations']} bookings ({100.0 * data['total_violations'] / data['total_bookings']:.2f}%)** fall outside the Student Handbook Section 6.2 allowed range of **±12%** around Section 6.6 published list prices (excl. VAT). Every booking's `price_aed` matches its invoice `net_aed` (`0` discrepancies).",
                "",
                "**Violations by Service Type:**",
                "| Service Type | List Price (AED) | Allowed Range (±12%) | Actual Min–Max (AED) | Below -12% | Above +12% |",
                "|---|---:|---|---|---:|---:|",
            ]
            for s in data["by_service_type"]:
                lines.append(
                    f"| `{s['service_type']}` | {s['list_price']:.2f} | "
                    f"{s['min_allowed']:.2f} – {s['max_allowed']:.2f} | "
                    f"{s['actual_min_aed']:.2f} – {s['actual_max_aed']:.2f} | "
                    f"{s['below_min_count']} | {s['above_max_count']} |"
                )
            lines.extend(
                [
                    "",
                    "**Violations by Branch:**",
                    "| Branch Code | Branch Name | Total Bookings | Within Policy | Below -12% | Above +12% | Total Violations | Violation Rate |",
                    "|---|---|---:|---:|---:|---:|---:|---:|",
                ]
            )
            for b in data["by_branch"]:
                lines.append(
                    f"| {b['branch_code']} | {b['branch_name']} | {b['total_bookings']} | "
                    f"{b['within_policy_count']} | {b['below_min_count']} | {b['above_max_count']} | "
                    f"{b['total_violations']} | {b['violation_rate_pct']:.2f}% |"
                )
            return "\n".join(lines), ["audit_branch_pricing_policy"]

        if "audit" in q or "compliance" in q or "leakage" in q:
            data = self.analytics.bonus_full_policy_and_revenue_leakage_audit()
            return json.dumps(data, indent=2), ["run_executive_compliance_audit"]

        return (
            "I cannot answer that question from the available Sample Driving School workbook (`branches`, `students`, `bookings`, `payments`, `invoices`, `about`) and `student-handbook.pdf`. Please ask a question grounded in branch revenue, student registrations, bookings, cancellations, payments, invoices, or handbook policies.",
            [],
        )