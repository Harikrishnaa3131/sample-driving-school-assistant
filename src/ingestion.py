"""Read-only data ingestion layer supporting local SQLite (default) and Google BigQuery Sandbox.

Guarantees:
1. Builds an in-memory read-only SQLite relational database directly from Excel (`assignment-data.xlsx`)
   with zero compiled C-extension (.pyd) dependencies, OR connects read-only to BigQuery Sandbox.
2. Extracts and chunks `student-handbook.pdf` by numbered policy section for exact citation retrieval.
3. Enforces read-only SQL execution (blocks INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, PRAGMA, ATTACH).
"""

from __future__ import annotations

import datetime as dt
import decimal
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
from pypdf import PdfReader

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|MERGE|COPY|ATTACH|DETACH|PRAGMA|VACUUM|EXPORT|IMPORT)\b",
    re.IGNORECASE,
)

WORKBOOK_TABLES = ("about", "branches", "students", "bookings", "payments", "invoices")


@dataclass(frozen=True)
class PolicySection:
    section_id: str
    title: str
    text: str
    page: int


def _normalize_cell(val: Any) -> Any:
    if isinstance(val, dt.datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, dt.date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, decimal.Decimal):
        return float(val)
    return val


def _infer_sqlite_type(values: list[Any]) -> str:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return "TEXT"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
        return "INTEGER"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return "REAL"
    return "TEXT"


def _parse_handbook_sections(pdf_path: Path) -> list[PolicySection]:
    if not pdf_path.exists():
        raise FileNotFoundError(f"Handbook PDF not found: {pdf_path}")

    reader = PdfReader(str(pdf_path))
    full_pages: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, start=1):
        full_pages.append((idx, page.extract_text() or ""))

    section_header = re.compile(r"^(\d+\.\d+)\s+(.+)$")
    current_id = "0.0"
    current_title = "Preamble & Effective Date"
    current_lines: list[str] = []
    current_page = 1
    sections: list[PolicySection] = []

    for page_num, text in full_pages:
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            m = section_header.match(line)
            if m:
                if current_lines:
                    sections.append(
                        PolicySection(
                            section_id=current_id,
                            title=current_title,
                            text="\n".join(current_lines),
                            page=current_page,
                        )
                    )
                current_id = m.group(1)
                current_title = m.group(2)
                current_lines = [line]
                current_page = page_num
            else:
                current_lines.append(line)

    if current_lines:
        sections.append(
            PolicySection(
                section_id=current_id,
                title=current_title,
                text="\n".join(current_lines),
                page=current_page,
            )
        )
    return sections


def _validate_read_only_sql(sql: str) -> str:
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("Empty SQL query.")
    if ";" in cleaned:
        raise PermissionError("Multiple SQL statements are blocked for safety.")
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise PermissionError("Only SELECT or WITH queries are permitted (read-only mode).")
    if FORBIDDEN_SQL_PATTERN.search(cleaned):
        raise PermissionError("Write/DDL/DML SQL keywords are strictly prohibited.")
    return cleaned


class _HandbookSearchMixin:
    policy_sections: list[PolicySection]

    def search_handbook(self, keywords: list[str]) -> list[dict[str, Any]]:
        """Retrieve relevant handbook sections matching any keyword (case-insensitive)."""
        lowered = [k.lower().strip() for k in keywords if k.strip()]
        matches: list[dict[str, Any]] = []
        for sec in self.policy_sections:
            haystack = f"{sec.section_id} {sec.title} {sec.text}".lower()
            score = sum(1 for kw in lowered if kw in haystack)
            if score > 0 or not lowered:
                matches.append(
                    {
                        "section_id": sec.section_id,
                        "title": sec.title,
                        "page": sec.page,
                        "score": score,
                        "text": sec.text,
                    }
                )
        matches.sort(key=lambda x: (-x["score"], x["section_id"]))
        return matches


class ReadOnlyDataWarehouse(_HandbookSearchMixin):
    """In-memory read-only SQLite warehouse over assignment-data.xlsx + handbook chunks."""

    def __init__(self, excel_path: str | Path, pdf_path: str | Path) -> None:
        self.backend_name = "sqlite"
        self.excel_path = Path(excel_path)
        self.pdf_path = Path(pdf_path)
        if not self.excel_path.exists():
            raise FileNotFoundError(f"Workbook not found: {self.excel_path}")

        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.today_str: str = ""
        self.table_schemas: dict[str, list[tuple[str, str]]] = {}
        self.policy_sections: list[PolicySection] = _parse_handbook_sections(self.pdf_path)

        self._load_excel()

    def _load_excel(self) -> None:
        wb = openpyxl.load_workbook(self.excel_path, read_only=True, data_only=True)
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows_iter = ws.iter_rows(values_only=True)
                try:
                    raw_headers = next(rows_iter)
                except StopIteration:
                    continue

                headers = [str(h).strip() for h in raw_headers]
                normalized_rows: list[tuple[Any, ...]] = []
                for row in rows_iter:
                    if all(cell is None for cell in row):
                        continue
                    normalized_rows.append(tuple(_normalize_cell(cell) for cell in row[: len(headers)]))

                col_defs: list[str] = []
                schema_pairs: list[tuple[str, str]] = []
                for idx, col_name in enumerate(headers):
                    col_vals = [r[idx] for r in normalized_rows if idx < len(r)]
                    sql_type = _infer_sqlite_type(col_vals)
                    col_defs.append(f'"{col_name}" {sql_type}')
                    schema_pairs.append((col_name, sql_type))

                self.con.execute(f'CREATE TABLE "{sheet_name}" ({", ".join(col_defs)})')
                if normalized_rows:
                    placeholders = ", ".join("?" for _ in headers)
                    self.con.executemany(
                        f'INSERT INTO "{sheet_name}" VALUES ({placeholders})',
                        normalized_rows,
                    )
                self.table_schemas[sheet_name] = schema_pairs
        finally:
            wb.close()

        self.con.commit()
        self.con.execute("PRAGMA query_only = ON;")

        row = self.con.execute("SELECT value FROM about WHERE lower(item) = 'today'").fetchone()
        if not row:
            raise ValueError("Missing 'Today' row in 'about' sheet.")
        self.today_str = str(row["value"]).strip()

    def execute_read_only_sql(self, sql: str) -> list[dict[str, Any]]:
        """Validate that SQL is a pure read-only SELECT/WITH statement and return list of row dicts."""
        cleaned = _validate_read_only_sql(sql)
        cur = self.con.execute(cleaned)
        return [dict(row) for row in cur.fetchall()]

    def get_schema_summary(self) -> str:
        lines = [
            f"Warehouse Backend: SQLite (in-memory read-only from {self.excel_path.name})",
            f"Reference Today Date (from about sheet): {self.today_str}",
            "Tables:",
        ]
        for tbl, cols in self.table_schemas.items():
            col_str = ", ".join(f"{name} ({dtype})" for name, dtype in cols)
            lines.append(f"  - {tbl}: {col_str}")
        return "\n".join(lines)


class BigQueryReadOnlyWarehouse(_HandbookSearchMixin):
    """Read-only Google BigQuery Sandbox warehouse matching ReadOnlyDataWarehouse."""

    def __init__(
        self,
        project_id: str,
        dataset_id: str = "driving_school",
        pdf_path: str | Path = "data/student-handbook.pdf",
        location: str = "US",
    ) -> None:
        if not project_id:
            raise ValueError("GCP project_id is required for BigQuery backend.")

        os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
        from google.cloud import bigquery

        self.backend_name = "bigquery"
        self.project_id = project_id
        self.dataset_id = dataset_id
        self.location = location
        self.pdf_path = Path(pdf_path)
        self.client = bigquery.Client(project=project_id, location=location)
        self.policy_sections: list[PolicySection] = _parse_handbook_sections(self.pdf_path)
        self.table_schemas: dict[str, list[tuple[str, str]]] = {}

        for tbl_item in self.client.list_tables(f"{project_id}.{dataset_id}"):
            tbl = self.client.get_table(tbl_item.reference)
            self.table_schemas[tbl.table_id] = [(f.name, f.field_type) for f in tbl.schema]

        rows = self.execute_read_only_sql("SELECT value FROM about WHERE LOWER(item) = 'today'")
        if not rows:
            raise ValueError("Missing 'Today' row in BigQuery 'about' table.")
        self.today_str = str(rows[0]["value"]).strip()

    def _to_bigquery_sql(self, sql: str) -> str:
        """Qualify table names and adapt SQLite idioms to BigQuery Standard SQL."""
        table_pattern = "|".join(WORKBOOK_TABLES)
        bq_sql = re.sub(
            rf"\b(FROM|JOIN)\s+({table_pattern})\b",
            rf"\1 `{self.project_id}.{self.dataset_id}.\2`",
            sql,
            flags=re.IGNORECASE,
        )
        # Convert SQLite strftime('%Y-%m', col) -> BigQuery FORMAT_DATE('%Y-%m', SAFE_CAST(col AS DATE))
        bq_sql = re.sub(
            r"strftime\(\s*'([^']+)'\s*,\s*([^)]+)\)",
            r"FORMAT_DATE('\1', SAFE_CAST(\2 AS DATE))",
            bq_sql,
            flags=re.IGNORECASE,
        )
        # Convert SQLite substr(date_col, 1, 7) on DATE columns -> SUBSTR(CAST(date_col AS STRING), 1, 7)
        bq_sql = re.sub(
            r"\bsubstr\(\s*([a-zA-Z0-9_.]+)\s*,",
            r"SUBSTR(CAST(\1 AS STRING),",
            bq_sql,
            flags=re.IGNORECASE,
        )
        return bq_sql

    def execute_read_only_sql(self, sql: str) -> list[dict[str, Any]]:
        """Validate read-only SQL and execute against Google BigQuery Sandbox."""
        cleaned = _validate_read_only_sql(sql)
        bq_sql = self._to_bigquery_sql(cleaned)
        result = self.client.query(bq_sql).result()
        return [{k: _normalize_cell(v) for k, v in row.items()} for row in result]

    def get_schema_summary(self) -> str:
        lines = [
            f"Warehouse Backend: Google BigQuery Sandbox ({self.project_id}.{self.dataset_id})",
            f"Reference Today Date (from about table): {self.today_str}",
            "Tables:",
        ]
        for tbl, cols in self.table_schemas.items():
            col_str = ", ".join(f"{name} ({dtype})" for name, dtype in cols)
            lines.append(f"  - {tbl}: {col_str}")
        return "\n".join(lines)


def create_warehouse(
    excel_path: str | Path = "data/assignment-data.xlsx",
    pdf_path: str | Path = "data/student-handbook.pdf",
    backend: str | None = None,
    project_id: str | None = None,
    dataset_id: str | None = None,
    location: str | None = None,
) -> ReadOnlyDataWarehouse | BigQueryReadOnlyWarehouse:
    """Factory selecting local SQLite (default) or BigQuery Sandbox based on flag/env."""
    chosen = (backend or os.getenv("WAREHOUSE_BACKEND", "sqlite")).strip().lower()
    if chosen == "bigquery":
        resolved_project = (project_id or os.getenv("GCP_PROJECT_ID", "")).strip()
        resolved_dataset = (dataset_id or os.getenv("BQ_DATASET_ID", "driving_school")).strip()
        resolved_location = (location or os.getenv("BQ_LOCATION", "US")).strip()
        return BigQueryReadOnlyWarehouse(
            project_id=resolved_project,
            dataset_id=resolved_dataset,
            pdf_path=pdf_path,
            location=resolved_location,
        )
    return ReadOnlyDataWarehouse(excel_path=excel_path, pdf_path=pdf_path)