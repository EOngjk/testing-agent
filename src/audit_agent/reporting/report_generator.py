"""Generates Mission and Consolidated Executive Audit Reports in Markdown and Word (.docx)."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from audit_agent.schemas import MissionRunResult, TestStatus


def _build_mission_markdown(res: MissionRunResult) -> str:
    counts = res.status_counts()
    lines: list[str] = [
        f"# Regulatory Audit Testing Report — {res.mission_name}",
        "",
        f"- **Mission ID:** `{res.mission_id}`",
        f"- **Audit Year:** {res.audit_year}",
        f"- **Run ID:** `{res.run_id}`",
        f"- **Total Test Steps:** {len(res.step_results)}",
        f"- **Evidence Items Ingested:** {len(res.evidence_items)}",
        "",
        "## 1. Executive Summary",
        "",
        "| Status | Count |",
        "| --- | ---: |",
    ]
    for status, count in counts.items():
        lines.append(f"| {status} | {count} |")

    # Section 2: What Has Been Done
    lines.extend(["", "## 2. What Has Been Done", ""])
    done_steps = [s for s in res.step_results if s.work_performed]
    if done_steps:
        for s in done_steps:
            lines.append(f"### {s.test_id} — `{s.status.value}`")
            lines.append(f"- **Test Step:** {s.test_step}")
            for item in s.work_performed:
                lines.append(f"- **Performed:** {item}")
            if s.citations:
                lines.append("- **Evidence Cited:**")
                for c in s.citations:
                    lines.append(f"  - `{c.source_file}` ({c.location}): {c.excerpt}")
            lines.append("")
    else:
        lines.append("No test procedures were completed.")

    # Section 3: What Has Not Been Done
    lines.extend(["", "## 3. What Has Not Been Done", ""])
    not_done_steps = [
        s
        for s in res.step_results
        if s.work_not_performed or s.status in {TestStatus.NOT_TESTED, TestStatus.PARTIALLY_TESTED}
    ]
    if not_done_steps:
        for s in not_done_steps:
            lines.append(f"- **{s.test_id} (`{s.status.value}`)**:")
            if s.work_not_performed:
                for item in s.work_not_performed:
                    lines.append(f"  - {item}")
            else:
                lines.append("  - Step was not fully completed; see limitations.")
    else:
        lines.append("All planned test steps were executed with available evidence.")

    # Section 4: Limitations
    lines.extend(["", "## 4. Limitations & Caveats", ""])
    all_limitations: list[str] = []
    for lim in res.ingestion_limitations:
        all_limitations.append(f"[Ingestion] {lim}")
    for s in res.step_results:
        for lim in s.limitations:
            all_limitations.append(f"[{s.test_id}] {lim}")
    if all_limitations:
        for lim in all_limitations:
            lines.append(f"- {lim}")
    else:
        lines.append("No material scope or data-quality limitations were recorded.")

    # Section 5: Audit Findings & Exceptions
    lines.extend(["", "## 5. Audit Findings & Exceptions", ""])
    finding_steps = [
        s for s in res.step_results if s.findings or s.status in {TestStatus.FAIL, TestStatus.EXCEPTION}
    ]
    if finding_steps:
        for s in finding_steps:
            lines.append(f"### Finding — {s.test_id} (`{s.status.value}`)")
            for f_item in s.findings:
                lines.append(f"- {f_item}")
            if s.citations:
                for c in s.citations:
                    lines.append(f"  - *Citation:* `{c.source_file}` ({c.location}) — {c.excerpt}")
            lines.append("")
    else:
        lines.append("No audit exceptions or control failures were identified in tested steps.")

    # Section 6: Evidence Inventory
    lines.extend(["", "## 6. Evidence Inventory", ""])
    lines.append("| File ID | Source File | Type | OCR/Vision | Tables |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in res.evidence_items:
        lines.append(
            f"| {item.file_id} | `{item.source_file}` | {item.file_type} | "
            f"{'Yes' if item.ocr_used else 'No'} | {', '.join(item.table_names) or '-'} |"
        )

    return "\n".join(lines) + "\n"


def _write_mission_docx(res: MissionRunResult, docx_path: Path) -> None:
    doc = Document()
    doc.add_heading(f"Regulatory Audit Testing Report — {res.mission_name}", level=0)
    doc.add_paragraph(
        f"Mission ID: {res.mission_id} | Audit Year: {res.audit_year} | Run ID: {res.run_id}"
    )

    # 1. Executive Summary
    doc.add_heading("1. Executive Summary", level=1)
    table = doc.add_table(rows=1, cols=2)
    table.style = "Light Grid Accent 1"
    hdr = table.rows[0].cells
    hdr[0].text = "Test Status"
    hdr[1].text = "Count"
    for status, count in res.status_counts().items():
        row = table.add_row().cells
        row[0].text = status
        row[1].text = str(count)

    # 2. What Has Been Done
    doc.add_heading("2. What Has Been Done", level=1)
    for s in res.step_results:
        if s.work_performed:
            doc.add_heading(f"{s.test_id} ({s.status.value})", level=2)
            doc.add_paragraph(f"Test Step: {s.test_step}")
            for item in s.work_performed:
                doc.add_paragraph(item, style="List Bullet")
            for c in s.citations:
                doc.add_paragraph(
                    f"Citation [{c.source_file} | {c.location}]: {c.excerpt}",
                    style="List Bullet",
                )

    # 3. What Has Not Been Done
    doc.add_heading("3. What Has Not Been Done", level=1)
    not_done_any = False
    for s in res.step_results:
        if s.work_not_performed or s.status in {TestStatus.NOT_TESTED, TestStatus.PARTIALLY_TESTED}:
            not_done_any = True
            items = s.work_not_performed or ["Step not fully completed; see limitations."]
            for item in items:
                doc.add_paragraph(f"{s.test_id} ({s.status.value}): {item}", style="List Bullet")
    if not not_done_any:
        doc.add_paragraph("All planned test steps were executed with available evidence.")

    # 4. Limitations
    doc.add_heading("4. Limitations & Caveats", level=1)
    lim_count = 0
    for lim in res.ingestion_limitations:
        doc.add_paragraph(f"[Ingestion] {lim}", style="List Bullet")
        lim_count += 1
    for s in res.step_results:
        for lim in s.limitations:
            doc.add_paragraph(f"[{s.test_id}] {lim}", style="List Bullet")
            lim_count += 1
    if lim_count == 0:
        doc.add_paragraph("No material scope or data-quality limitations were recorded.")

    # 5. Findings
    doc.add_heading("5. Audit Findings & Exceptions", level=1)
    findings_any = False
    for s in res.step_results:
        if s.findings or s.status in {TestStatus.FAIL, TestStatus.EXCEPTION}:
            findings_any = True
            doc.add_heading(f"{s.test_id} ({s.status.value})", level=2)
            for f_item in s.findings:
                doc.add_paragraph(f_item, style="List Bullet")
    if not findings_any:
        doc.add_paragraph("No audit exceptions or control failures were identified in tested steps.")

    doc.save(str(docx_path))


def write_mission_reports(
    mission_result: MissionRunResult,
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write Markdown and Word (.docx) reports for a single mission."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{mission_result.mission_id}_{mission_result.audit_year}_audit_report"
    md_path = output_dir / f"{stem}.md"
    docx_path = output_dir / f"{stem}.docx"

    md_path.write_text(_build_mission_markdown(mission_result), encoding="utf-8")
    _write_mission_docx(mission_result, docx_path)
    return md_path, docx_path


def write_consolidated_report(
    audit_year: str,
    run_id: str,
    mission_results: list[MissionRunResult],
    output_dir: Path,
) -> tuple[Path, Path]:
    """Generate a consolidated annual summary report across all executed missions."""
    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / f"consolidated_{audit_year}_audit_report.md"
    docx_path = output_dir / f"consolidated_{audit_year}_audit_report.docx"

    lines = [
        f"# Consolidated Annual Regulatory Audit Report ({audit_year})",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Missions Executed:** {len(mission_results)}",
        "",
        "## Mission Status Overview",
        "",
        "| Mission | Total | PASS | FAIL | EXCEPTION | PARTIALLY_TESTED | NOT_TESTED |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for m in mission_results:
        c = m.status_counts()
        lines.append(
            f"| {m.mission_name} (`{m.mission_id}`) | {len(m.step_results)} | "
            f"{c['PASS']} | {c['FAIL']} | {c['EXCEPTION']} | "
            f"{c['PARTIALLY_TESTED']} | {c['NOT_TESTED']} |"
        )

    lines.extend(["", "## Key Findings Across Missions", ""])
    any_findings = False
    for m in mission_results:
        for s in m.step_results:
            if s.findings:
                any_findings = True
                for f_item in s.findings:
                    lines.append(f"- **[{m.mission_id} / {s.test_id}]** {f_item}")
    if not any_findings:
        lines.append("No findings recorded across executed missions.")

    lines.extend(["", "## Key Untested Items & Limitations", ""])
    any_gaps = False
    for m in mission_results:
        for s in m.step_results:
            for nd in s.work_not_performed:
                any_gaps = True
                lines.append(f"- **[{m.mission_id} / {s.test_id} — Not Done]** {nd}")
            for lim in s.limitations:
                any_gaps = True
                lines.append(f"- **[{m.mission_id} / {s.test_id} — Limitation]** {lim}")
    if not any_gaps:
        lines.append("No untested items or limitations recorded.")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Word version
    doc = Document()
    doc.add_heading(f"Consolidated Annual Regulatory Audit Report ({audit_year})", level=0)
    doc.add_paragraph(f"Run ID: {run_id} | Missions Executed: {len(mission_results)}")
    doc.add_heading("Mission Status Overview", level=1)
    table = doc.add_table(rows=1, cols=7)
    table.style = "Light Grid Accent 1"
    for idx, h in enumerate(
        ["Mission", "Total", "PASS", "FAIL", "EXCEPTION", "PARTIALLY_TESTED", "NOT_TESTED"]
    ):
        table.rows[0].cells[idx].text = h
    for m in mission_results:
        c = m.status_counts()
        row = table.add_row().cells
        row[0].text = f"{m.mission_name} ({m.mission_id})"
        row[1].text = str(len(m.step_results))
        row[2].text = str(c["PASS"])
        row[3].text = str(c["FAIL"])
        row[4].text = str(c["EXCEPTION"])
        row[5].text = str(c["PARTIALLY_TESTED"])
        row[6].text = str(c["NOT_TESTED"])
    doc.save(str(docx_path))

    return md_path, docx_path
