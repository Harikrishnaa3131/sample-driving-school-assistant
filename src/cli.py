"""Command-line interface for Sample Driving School AI Assistant."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv() -> None:
        return None

from .assistant import DrivingSchoolAssistant
from .ingestion import create_warehouse

FIVE_ASSIGNMENT_QUESTIONS = [
    "1. How much revenue did each branch collect last month?",
    "2. How many registrations did each branch have last month, compared with the month before?",
    "3. What was our revenue last month?",
    "4. Why are customers cancelling bookings at the branch with the most cancellations?",
    "5. Are branches pricing their sessions within the range our policy allows?",
]


def _build_assistant(
    excel_path: str,
    pdf_path: str,
    backend: str | None,
    project_id: str | None,
    dataset_id: str | None,
) -> DrivingSchoolAssistant:
    warehouse = create_warehouse(
        excel_path=excel_path,
        pdf_path=pdf_path,
        backend=backend,
        project_id=project_id,
        dataset_id=dataset_id,
    )
    try:
        return DrivingSchoolAssistant(excel_path=excel_path, pdf_path=pdf_path, warehouse=warehouse)
    except TypeError:
        # Backwards-compatible fallback if DrivingSchoolAssistant.__init__ does not take warehouse=
        assistant = DrivingSchoolAssistant(excel_path=excel_path, pdf_path=pdf_path)
        assistant.warehouse = warehouse
        if hasattr(assistant, "analytics") and hasattr(assistant.analytics, "warehouse"):
            assistant.analytics.warehouse = warehouse
        return assistant


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Sample Driving School — Grounded CLI Business Analyst Assistant"
    )
    parser.add_argument(
        "--excel",
        default="data/assignment-data.xlsx",
        help="Path to assignment-data.xlsx (default: data/assignment-data.xlsx)",
    )
    parser.add_argument(
        "--pdf",
        default="data/student-handbook.pdf",
        help="Path to student-handbook.pdf (default: data/student-handbook.pdf)",
    )
    parser.add_argument(
        "--backend",
        choices=["sqlite", "bigquery"],
        default=None,
        help="Warehouse backend: 'sqlite' (default offline/portable) or 'bigquery' (GCP Sandbox).",
    )
    parser.add_argument(
        "--project",
        default=os.getenv("GCP_PROJECT_ID", ""),
        help="GCP Project ID when using --backend bigquery (default: GCP_PROJECT_ID env var).",
    )
    parser.add_argument(
        "--dataset",
        default=os.getenv("BQ_DATASET_ID", "driving_school"),
        help="BigQuery Dataset ID when using --backend bigquery (default: driving_school).",
    )
    parser.add_argument(
        "--question",
        "-q",
        type=str,
        default=None,
        help="Ask a single plain-English question and exit.",
    )
    parser.add_argument(
        "--run-all",
        action="store_true",
        help="Run all five mandatory management questions and optionally save output.",
    )
    parser.add_argument(
        "--save-output",
        type=str,
        default=None,
        help="Optional file path to save the output transcript (e.g., outputs/five_questions_output.txt).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Force deterministic local analytics engine without calling Gemini API.",
    )
    args = parser.parse_args()

    assistant = _build_assistant(
        excel_path=args.excel,
        pdf_path=args.pdf,
        backend=args.backend,
        project_id=args.project,
        dataset_id=args.dataset,
    )
    backend_label = getattr(assistant.warehouse, "backend_name", "sqlite").upper()
    output_blocks: list[str] = []

    if args.run_all:
        header = (
            "====================================================================\n"
            "SAMPLE DRIVING SCHOOL — AI BUSINESS ANALYST ASSISTANT REPORT\n"
            f"Warehouse Backend: {backend_label}\n"
            f"Reference Date (from workbook 'about' sheet): {assistant.warehouse.today_str}\n"
            "====================================================================\n"
        )
        print(header)
        output_blocks.append(header)

        for q in FIVE_ASSIGNMENT_QUESTIONS:
            answer, tools = assistant.ask(q, force_offline=args.offline)
            block = (
                f"QUESTION {q}\n"
                f"[Backend: {backend_label} | Verified Tools Used: {', '.join(tools) if tools else 'none'}]\n"
                f"{'-' * 68}\n"
                f"{answer}\n"
                f"{'=' * 68}\n"
            )
            print(block)
            output_blocks.append(block)

        if args.save_output:
            out_path = Path(args.save_output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("\n".join(output_blocks), encoding="utf-8")
            print(f"Saved report to {out_path}")
        return

    if args.question:
        answer, tools = assistant.ask(args.question, force_offline=args.offline)
        print(f"\n[Backend: {backend_label} | Verified Tools Used: {', '.join(tools) if tools else 'none'}]\n")
        print(answer)
        return

    # Interactive CLI loop
    print(f"Sample Driving School CLI Assistant (Read-Only Grounded Mode | Backend: {backend_label})")
    print(f"Reference Today: {assistant.warehouse.today_str}")
    print("Type a question in plain English, 'audit' for full policy audit, or 'exit' to quit.\n")
    while True:
        try:
            user_input = input("Manager > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit", "q"}:
            print("Goodbye.")
            break
        answer, tools = assistant.ask(user_input, force_offline=args.offline)
        print(f"\n[Backend: {backend_label} | Verified Tools Used: {', '.join(tools) if tools else 'none'}]")
        print(f"{answer}\n")


if __name__ == "__main__":
    main()