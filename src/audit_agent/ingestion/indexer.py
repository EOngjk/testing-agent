"""EvidenceIndex: unified searchable store for all ingested files, chunks, and DuckDB tables."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import duckdb

from audit_agent.ingestion.container_parser import extract_zip_archive
from audit_agent.ingestion.doc_parser import parse_docx_file, parse_pdf_file
from audit_agent.ingestion.email_parser import parse_eml_file, parse_msg_file
from audit_agent.ingestion.tabular_parser import parse_tabular_file
from audit_agent.ingestion.vision_parser import parse_image_file
from audit_agent.llm.client import BaseLLMClient
from audit_agent.schemas import EvidenceChunk, EvidenceItem

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".webp"}
TABULAR_EXTENSIONS = {".xlsx", ".xlsm", ".xls", ".csv"}
TEXT_EXTENSIONS = {".txt", ".md", ".json", ".log"}
ARCHIVE_EXTENSIONS = {".zip"}
DEFAULT_MAX_RECURSION_DEPTH = 5


class EvidenceIndex:
    """Holds all parsed chunks, file inventory, ingestion limitations, and a DuckDB connection."""

    def __init__(self) -> None:
        self.items: list[EvidenceItem] = []
        self.chunks: list[EvidenceChunk] = []
        self.ingestion_limitations: list[str] = []
        self.duckdb_conn: duckdb.DuckDBPyConnection = duckdb.connect(database=":memory:")
        self._table_names: set[str] = set()
        self._source_files: set[str] = set()

    def close(self) -> None:
        self.duckdb_conn.close()

    def known_source_files(self) -> set[str]:
        return set(self._source_files)

    def list_files_summary(self) -> list[dict[str, Any]]:
        return [
            {
                "file_id": item.file_id,
                "source_file": item.source_file,
                "file_type": item.file_type,
                "ingested_ok": item.ingested_ok,
                "ocr_used": item.ocr_used,
                "chunk_count": item.chunk_count,
                "table_names": item.table_names,
                "limitations": item.limitations,
            }
            for item in self.items
        ]

    def search_chunks(self, query: str, top_k: int = 6) -> list[dict[str, Any]]:
        """Lightweight lexical relevance search across all evidence chunks."""
        tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9_]+", query) if len(t) > 1]
        if not tokens:
            return [c.model_dump() for c in self.chunks[:top_k]]

        scored: list[tuple[int, EvidenceChunk]] = []
        for chunk in self.chunks:
            haystack = f"{chunk.source_file} {chunk.location} {chunk.content}".lower()
            score = sum(haystack.count(tok) for tok in tokens)
            if score > 0:
                scored.append((score, chunk))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "chunk_id": c.chunk_id,
                "source_file": c.source_file,
                "location": c.location,
                "excerpt": c.content[:1500],
            }
            for _, c in scored[:top_k]
        ]

    def read_file_chunks(self, source_file: str) -> list[dict[str, Any]]:
        matches = [
            {
                "chunk_id": c.chunk_id,
                "source_file": c.source_file,
                "location": c.location,
                "content": c.content,
            }
            for c in self.chunks
            if c.source_file.lower() == source_file.lower()
            or source_file.lower() in c.source_file.lower()
        ]
        return matches

    def run_sql(self, sql: str) -> dict[str, Any]:
        """Execute a read-only SELECT query against registered DuckDB evidence tables."""
        normalized = sql.strip().lower()
        if not (normalized.startswith("select") or normalized.startswith("with")):
            return {"error": "Only read-only SELECT/WITH queries are permitted."}
        try:
            rel = self.duckdb_conn.execute(sql)
            cols = [desc[0] for desc in rel.description]
            rows = rel.fetchall()
            limited_rows = [dict(zip(cols, r)) for r in rows[:100]]
            return {
                "columns": cols,
                "row_count": len(rows),
                "rows": limited_rows,
                "truncated": len(rows) > 100,
            }
        except Exception as exc:
            return {"error": str(exc)}

    def find_image_path(self, source_file: str) -> Path | None:
        for item in self.items:
            if item.file_type == "image" and (
                item.source_file.lower() == source_file.lower()
                or source_file.lower() in item.source_file.lower()
            ):
                return Path(item.absolute_path)
        return None


def ingest_evidence_directory(
    evidence_dir: Path,
    staging_dir: Path,
    llm_client: BaseLLMClient | None = None,
    max_depth: int = DEFAULT_MAX_RECURSION_DEPTH,
) -> EvidenceIndex:
    """Recursively ingest all supported files and embedded containers into an EvidenceIndex."""
    index = EvidenceIndex()
    staging_dir.mkdir(parents=True, exist_ok=True)

    if not evidence_dir.exists():
        index.ingestion_limitations.append(
            f"Evidence directory does not exist: {evidence_dir}"
        )
        return index

    # Queue entries: (file_path, source_label, parent_label, recursion_depth)
    queue: list[tuple[Path, str, str | None, int]] = []
    for path in sorted(evidence_dir.rglob("*")):
        if path.is_file() and not path.name.startswith("~$"):
            rel_label = path.relative_to(evidence_dir).as_posix()
            queue.append((path, rel_label, None, 0))

    if not queue:
        index.ingestion_limitations.append(
            f"Evidence directory is empty: {evidence_dir}"
        )
        return index

    file_counter = 0
    while queue:
        file_path, source_label, parent_label, depth = queue.pop(0)
        file_counter += 1
        file_id = f"EV-{file_counter:03d}"
        suffix = file_path.suffix.lower()

        chunks: list[EvidenceChunk] = []
        limitations: list[str] = []
        table_names: list[str] = []
        extracted_children: list[tuple[Path, str]] = []
        ocr_used = False
        file_type: Any = "unknown"

        if depth > max_depth:
            limitations.append(
                f"Reached maximum recursion depth ({max_depth}) at {source_label}; "
                "deeper embedded files were not unpacked."
            )
            index.items.append(
                EvidenceItem(
                    file_id=file_id,
                    source_file=source_label,
                    absolute_path=str(file_path.resolve()),
                    file_type="unknown",
                    parent_file=parent_label,
                    ingested_ok=False,
                    limitations=limitations,
                )
            )
            index.ingestion_limitations.extend(limitations)
            continue

        if suffix in ARCHIVE_EXTENSIONS:
            file_type = "archive"
            extracted_children, limitations = extract_zip_archive(
                file_path, source_label, staging_dir
            )
        elif suffix == ".pdf":
            file_type = "pdf"
            chunks, ocr_used, extracted_children, limitations = parse_pdf_file(
                file_path, source_label, staging_dir, llm_client=llm_client
            )
        elif suffix == ".docx":
            file_type = "docx"
            chunks, extracted_children, limitations = parse_docx_file(
                file_path, source_label, staging_dir
            )
        elif suffix in TABULAR_EXTENSIONS:
            file_type = "csv" if suffix == ".csv" else "xlsx"
            chunks, table_names, extracted_children, limitations = parse_tabular_file(
                file_path, source_label, index.duckdb_conn, index._table_names, staging_dir
            )
        elif suffix in {".msg", ".eml"}:
            file_type = "email"
            if suffix == ".msg":
                chunks, extracted_children, limitations = parse_msg_file(
                    file_path, source_label, staging_dir
                )
            else:
                chunks, extracted_children, limitations = parse_eml_file(
                    file_path, source_label, staging_dir
                )
        elif suffix in IMAGE_EXTENSIONS:
            file_type = "image"
            chunks, ocr_used, limitations = parse_image_file(
                file_path, source_label, llm_client=llm_client
            )
        elif suffix in TEXT_EXTENSIONS:
            file_type = "text"
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    chunks.append(
                        EvidenceChunk(
                            chunk_id=f"{source_label}::text",
                            source_file=source_label,
                            location="Full File",
                            content=text,
                        )
                    )
            except Exception as exc:
                limitations.append(f"Failed to read text file {source_label}: {exc}")
        else:
            limitations.append(
                f"Unsupported file format '{suffix}' for {source_label}; skipped."
            )

        # Queue any unpacked child files (attachments, zip members, PDF/Office embeddings)
        for child_path, child_label in extracted_children:
            queue.append((child_path, child_label, source_label, depth + 1))

        ingested_ok = len(chunks) > 0 or len(table_names) > 0 or len(extracted_children) > 0
        index.items.append(
            EvidenceItem(
                file_id=file_id,
                source_file=source_label,
                absolute_path=str(file_path.resolve()),
                file_type=file_type,
                parent_file=parent_label,
                ingested_ok=ingested_ok,
                ocr_used=ocr_used,
                limitations=limitations,
                chunk_count=len(chunks),
                table_names=table_names,
            )
        )
        index._source_files.add(source_label)
        for chunk in chunks:
            index._source_files.add(chunk.source_file)
        index.chunks.extend(chunks)
        index.ingestion_limitations.extend(limitations)

    return index
