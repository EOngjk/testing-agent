"""Excel (.xlsx) and CSV parser that registers tables into DuckDB and extracts OOXML embeddings."""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pandas as pd

from audit_agent.ingestion.container_parser import extract_ooxml_embeddings
from audit_agent.schemas import EvidenceChunk


def _sanitize_table_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw).strip("_").lower()
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned[:60]


def parse_tabular_file(
    file_path: Path,
    source_label: str,
    duckdb_conn: duckdb.DuckDBPyConnection,
    existing_tables: set[str],
    staging_dir: Path,
) -> tuple[list[EvidenceChunk], list[str], list[tuple[Path, str]], list[str]]:
    """Load Excel sheets or CSV into DuckDB, summarize for LLM discovery, and unpack embeddings."""
    chunks: list[EvidenceChunk] = []
    registered_tables: list[str] = []
    attachments: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        suffix = file_path.suffix.lower()
        sheets: dict[str, pd.DataFrame] = {}

        if suffix == ".csv":
            sheets["Sheet1"] = pd.read_csv(file_path)
        else:
            sheets = pd.read_excel(file_path, sheet_name=None, engine="openpyxl")

        for sheet_name, df in sheets.items():
            base_name = _sanitize_table_name(f"{file_path.stem}_{sheet_name}")
            table_name = base_name
            counter = 2
            while table_name in existing_tables:
                table_name = f"{base_name}_{counter}"
                counter += 1
            existing_tables.add(table_name)

            # Register DataFrame into DuckDB as a persistent table for deterministic SQL queries
            duckdb_conn.register("_tmp_df", df)
            duckdb_conn.execute(f'CREATE TABLE "{table_name}" AS SELECT * FROM _tmp_df')
            duckdb_conn.unregister("_tmp_df")
            registered_tables.append(table_name)

            preview_rows = df.head(10).to_string(index=False)
            col_summary = ", ".join(f"{c} ({dtype})" for c, dtype in df.dtypes.items())
            summary_text = (
                f"DuckDB Table: {table_name}\n"
                f"Source Sheet: {sheet_name}\n"
                f"Row Count: {len(df)}\n"
                f"Columns: {col_summary}\n\n"
                f"First 10 rows:\n{preview_rows}"
            )
            chunks.append(
                EvidenceChunk(
                    chunk_id=f"{source_label}::sheet_{sheet_name}",
                    source_file=source_label,
                    location=f"Sheet '{sheet_name}' (table `{table_name}`, {len(df)} rows)",
                    content=summary_text,
                    metadata={"table_name": table_name, "sheet_name": sheet_name, "rows": len(df)},
                )
            )

        if suffix in {".xlsx", ".xlsm"}:
            emb_files, emb_lims = extract_ooxml_embeddings(file_path, source_label, staging_dir)
            attachments.extend(emb_files)
            limitations.extend(emb_lims)
    except Exception as exc:
        limitations.append(f"Failed to parse spreadsheet {source_label}: {exc}")

    return chunks, registered_tables, attachments, limitations
