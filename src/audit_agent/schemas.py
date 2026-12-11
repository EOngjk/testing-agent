"""Core Pydantic schemas for audit missions, evidence, and test results."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


class TestStatus(str, Enum):
    __test__ = False
    PASS = "PASS"
    FAIL = "FAIL"
    EXCEPTION = "EXCEPTION"
    PARTIALLY_TESTED = "PARTIALLY_TESTED"
    NOT_TESTED = "NOT_TESTED"


class ConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class WorkpaperColumns(BaseModel):
    test_id: str = "A"
    control_objective: str = "B"
    test_step: str = "C"
    referenced_materials: str = "D"
    status: str = "E"
    work_performed: str = "F"
    findings_and_limitations: str = "G"
    citations: str = "H"
    review_flag: str = "I"


class WorkpaperConfig(BaseModel):
    sheet_name: str = "Test Steps"
    header_row: int = 1
    start_row: int = 2
    columns: WorkpaperColumns = Field(default_factory=WorkpaperColumns)


class MissionConfig(BaseModel):
    mission_id: str
    mission_name: str
    description: str = ""
    workpaper: WorkpaperConfig = Field(default_factory=WorkpaperConfig)


class TestStep(BaseModel):
    __test__ = False
    row_number: int
    test_id: str
    control_objective: str = ""
    test_step: str
    referenced_materials: str = ""


class EvidenceChunk(BaseModel):
    chunk_id: str
    source_file: str  # Provenance path, e.g. "approval.msg -> signoff.pdf"
    location: str     # e.g. "Page 2", "Sheet 'Ledger' (24 rows)", "Email Body"
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvidenceItem(BaseModel):
    file_id: str
    source_file: str            # Display provenance path
    absolute_path: str
    file_type: Literal["pdf", "docx", "xlsx", "csv", "email", "image", "text", "archive", "unknown"]
    parent_file: str | None = None
    ingested_ok: bool = True
    ocr_used: bool = False
    limitations: list[str] = Field(default_factory=list)
    chunk_count: int = 0
    table_names: list[str] = Field(default_factory=list)


class Citation(BaseModel):
    source_file: str
    location: str
    excerpt: str


class TestStepResult(BaseModel):
    __test__ = False
    test_id: str
    mission_id: str
    row_number: int
    test_step: str
    status: TestStatus
    work_performed: list[str] = Field(default_factory=list)
    work_not_performed: list[str] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    needs_human_review: bool = False
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)


class MissionRunResult(BaseModel):
    mission_id: str
    mission_name: str
    audit_year: str
    run_id: str
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None
    template_path: str
    evidence_dir: str
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    ingestion_limitations: list[str] = Field(default_factory=list)
    step_results: list[TestStepResult] = Field(default_factory=list)
    output_excel_path: str | None = None
    output_markdown_report_path: str | None = None
    output_docx_report_path: str | None = None

    def status_counts(self) -> dict[str, int]:
        counts = {s.value: 0 for s in TestStatus}
        for res in self.step_results:
            counts[res.status.value] = counts.get(res.status.value, 0) + 1
        return counts


class LLMConfig(BaseModel):
    provider: str = "azure"
    reasoning_model: str = "azure/gpt-4o"
    vision_model: str = "azure/gpt-4o"
    temperature: float = 0.0
    max_tokens: int = 4096
    timeout_seconds: int = 120
    max_retries: int = 3
