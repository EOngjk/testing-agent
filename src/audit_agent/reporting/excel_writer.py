"""Populates the mission's Excel workpaper template while preserving original formatting."""

from __future__ import annotations

import shutil
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

from audit_agent.schemas import MissionConfig, MissionRunResult, TestStatus

STATUS_FILLS = {
    TestStatus.PASS: PatternFill(start_color="D8F3DC", end_color="D8F3DC", fill_type="solid"),
    TestStatus.FAIL: PatternFill(start_color="F8D7DA", end_color="F8D7DA", fill_type="solid"),
    TestStatus.EXCEPTION: PatternFill(start_color="F8D7DA", end_color="F8D7DA", fill_type="solid"),
    TestStatus.PARTIALLY_TESTED: PatternFill(
        start_color="FFF3CD", end_color="FFF3CD", fill_type="solid"
    ),
    TestStatus.NOT_TESTED: PatternFill(
        start_color="E2E3E5", end_color="E2E3E5", fill_type="solid"
    ),
}


def write_workpaper_results(
    template_path: Path,
    output_path: Path,
    mission_config: MissionConfig,
    mission_result: MissionRunResult,
) -> Path:
    """Copy template_path to output_path and populate test results + audit trail tabs."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_path, output_path)

    wb = load_workbook(filename=output_path)
    try:
        wp = mission_config.workpaper
        ws = wb[wp.sheet_name]
        cols = wp.columns
        wrap = Alignment(wrap_text=True, vertical="top")

        for res in mission_result.step_results:
            r = res.row_number

            status_cell = ws[f"{cols.status}{r}"]
            status_cell.value = res.status.value
            status_cell.alignment = wrap
            if fill := STATUS_FILLS.get(res.status):
                status_cell.fill = fill

            work_lines: list[str] = []
            if res.work_performed:
                work_lines.append("Done:\n- " + "\n- ".join(res.work_performed))
            if res.work_not_performed:
                work_lines.append("Not Done:\n- " + "\n- ".join(res.work_not_performed))
            work_cell = ws[f"{cols.work_performed}{r}"]
            work_cell.value = "\n\n".join(work_lines)
            work_cell.alignment = wrap

            fl_lines: list[str] = []
            if res.findings:
                fl_lines.append("Findings:\n- " + "\n- ".join(res.findings))
            if res.limitations:
                fl_lines.append("Limitations:\n- " + "\n- ".join(res.limitations))
            fl_cell = ws[f"{cols.findings_and_limitations}{r}"]
            fl_cell.value = "\n\n".join(fl_lines) if fl_lines else "None"
            fl_cell.alignment = wrap

            cit_text = "\n".join(
                f"[{c.source_file} | {c.location}] {c.excerpt}" for c in res.citations
            )
            cit_cell = ws[f"{cols.citations}{r}"]
            cit_cell.value = cit_text or "No citations"
            cit_cell.alignment = wrap

            review_cell = ws[f"{cols.review_flag}{r}"]
            review_cell.value = (
                f"REVIEW REQUIRED ({res.confidence.value})"
                if res.needs_human_review
                else f"OK ({res.confidence.value})"
            )
            review_cell.alignment = wrap

        # Add _AI_Run_Summary tab
        if "_AI_Run_Summary" in wb.sheetnames:
            del wb["_AI_Run_Summary"]
        summary_ws = wb.create_sheet("_AI_Run_Summary")
        bold = Font(bold=True)
        summary_rows = [
            ("Mission ID", mission_result.mission_id),
            ("Mission Name", mission_result.mission_name),
            ("Audit Year", mission_result.audit_year),
            ("Run ID", mission_result.run_id),
            ("Total Test Steps", len(mission_result.step_results)),
            ("Evidence Files Ingested", len(mission_result.evidence_items)),
            ("", ""),
            ("Status", "Count"),
        ]
        for status_name, count in mission_result.status_counts().items():
            summary_rows.append((status_name, count))

        for idx, (k, v) in enumerate(summary_rows, start=1):
            summary_ws.cell(row=idx, column=1, value=k).font = bold if idx in {1, 8} else Font()
            summary_ws.cell(row=idx, column=2, value=v)

        # Add _Evidence_Inventory tab
        if "_Evidence_Inventory" in wb.sheetnames:
            del wb["_Evidence_Inventory"]
        ev_ws = wb.create_sheet("_Evidence_Inventory")
        headers = [
            "File ID",
            "Source File (Provenance)",
            "Type",
            "Ingested OK",
            "OCR/Vision Used",
            "Chunks",
            "DuckDB Tables",
            "Limitations",
        ]
        for col_idx, h in enumerate(headers, start=1):
            ev_ws.cell(row=1, column=col_idx, value=h).font = bold

        for row_idx, item in enumerate(mission_result.evidence_items, start=2):
            ev_ws.cell(row=row_idx, column=1, value=item.file_id)
            ev_ws.cell(row=row_idx, column=2, value=item.source_file)
            ev_ws.cell(row=row_idx, column=3, value=item.file_type)
            ev_ws.cell(row=row_idx, column=4, value="Yes" if item.ingested_ok else "No")
            ev_ws.cell(row=row_idx, column=5, value="Yes" if item.ocr_used else "No")
            ev_ws.cell(row=row_idx, column=6, value=item.chunk_count)
            ev_ws.cell(row=row_idx, column=7, value=", ".join(item.table_names))
            ev_ws.cell(row=row_idx, column=8, value="; ".join(item.limitations))

        wb.save(output_path)
    finally:
        wb.close()

    return output_path
