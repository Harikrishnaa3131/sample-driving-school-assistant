from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path
from typing import Any

import openpyxl
from google.cloud import bigquery

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv() -> None:
        return None


def _serialize_cell(val: Any) -> Any:
    if isinstance(val, (dt.datetime, dt.date)):
        return val.strftime("%Y-%m-%d")
    return val


def _infer_bq_field(name: str, values: list[Any]) -> bigquery.SchemaField:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return bigquery.SchemaField(name, "STRING", mode="NULLABLE")
    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_null):
        return bigquery.SchemaField(name, "INT64", mode="NULLABLE")
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return bigquery.SchemaField(name, "FLOAT64", mode="NULLABLE")
    if all(isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-" for v in non_null):
        return bigquery.SchemaField(name, "DATE", mode="NULLABLE")
    return bigquery.SchemaField(name, "STRING", mode="NULLABLE")


def load_workbook_to_bigquery(
    excel_path: str | Path,
    project_id: str,
    dataset_id: str = "driving_school",
    location: str = "US",
) -> dict[str, int]:
    """Load every sheet in assignment-data.xlsx into BigQuery Sandbox tables."""
    path = Path(excel_path)
    if not path.exists():
        raise FileNotFoundError(f"Workbook not found: {path}")

    client = bigquery.Client(project=project_id, location=location)
    dataset_ref = bigquery.Dataset(f"{project_id}.{dataset_id}")
    dataset_ref.location = location
    client.create_dataset(dataset_ref, exists_ok=True)

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    loaded_counts: dict[str, int] = {}

    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            try:
                raw_headers = next(rows_iter)
            except StopIteration:
                continue

            headers = [str(h).strip() for h in raw_headers]
            records: list[dict[str, Any]] = []
            col_samples: dict[str, list[Any]] = {h: [] for h in headers}

            for raw_row in rows_iter:
                if all(cell is None for cell in raw_row):
                    continue
                rec: dict[str, Any] = {}
                for idx, h in enumerate(headers):
                    val = _serialize_cell(raw_row[idx] if idx < len(raw_row) else None)
                    rec[h] = val
                    col_samples[h].append(val)
                records.append(rec)

            schema = [_infer_bq_field(h, col_samples[h]) for h in headers]
            table_id = f"{project_id}.{dataset_id}.{sheet_name}"
            job_config = bigquery.LoadJobConfig(
                schema=schema,
                write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            )
            job = client.load_table_from_json(records, table_id, job_config=job_config)
            job.result()
            loaded_counts[sheet_name] = len(records)
            print(f"Loaded {len(records):>5} rows -> {table_id}")
    finally:
        wb.close()

    return loaded_counts


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Load assignment-data.xlsx into Google BigQuery Sandbox")
    parser.add_argument("--excel", default="data/assignment-data.xlsx", help="Path to assignment-data.xlsx")
    parser.add_argument("--project", default=os.getenv("GCP_PROJECT_ID", ""), help="GCP Project ID")
    parser.add_argument("--dataset", default=os.getenv("BQ_DATASET_ID", "driving_school"), help="BigQuery Dataset ID")
    parser.add_argument("--location", default=os.getenv("BQ_LOCATION", "US"), help="BigQuery dataset location")
    args = parser.parse_args()

    if not args.project:
        raise ValueError("Provide --project or set GCP_PROJECT_ID in .env")

    load_workbook_to_bigquery(
        excel_path=args.excel,
        project_id=args.project,
        dataset_id=args.dataset,
        location=args.location,
    )


if __name__ == "__main__":
    main()