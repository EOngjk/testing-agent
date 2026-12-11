"""End-to-end and unit tests using a realistic synthetic multi-format audit mission."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path
import zipfile

import pymupdf
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw

from audit_agent.config import load_mission_config
from audit_agent.engine.orchestrator import run_batch_missions
from audit_agent.engine.verifier import verify_step_result
from audit_agent.ingestion.indexer import ingest_evidence_directory
from audit_agent.llm.mock_client import MockAuditLLMClient
from audit_agent.schemas import (
    Citation,
    ConfidenceLevel,
    TestStatus,
    TestStepResult,
)


def _create_synthetic_mission_pack(mission_dir: Path) -> tuple[Path, Path]:
    """Create a realistic synthetic template.xlsx + multi-format evidence pack."""
    evidence_dir = mission_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    # 1. Workpaper template.xlsx
    template_path = mission_dir / "template.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Test Steps"
    ws.append(
        [
            "Test ID",
            "Control Objective",
            "Test Step",
            "Referenced Materials",
            "Status",
            "Work Performed",
            "Findings & Limitations",
            "Citations",
            "Review Flag",
        ]
    )
    ws.append(
        [
            "T-01",
            "Annual Policy Governance",
            "Verify the 2026 Compliance Policy was reviewed and approved by the Risk Committee.",
            "compliance_policy.pdf, board_minutes.docx",
        ]
    )
    ws.append(
        [
            "T-02",
            "Regulatory Reporting Accuracy",
            "Reconcile reported regulatory amounts to the general ledger and confirm zero variance.",
            "reg_ledger.xlsx",
        ]
    )
    ws.append(
        [
            "T-03",
            "Portal Approval Evidence",
            "Inspect the Compliance Portal approval screenshot to confirm CCO sign-off.",
            "portal_approval.png",
        ]
    )
    ws.append(
        [
            "T-04",
            "CFO Filing Sign-Off Email",
            "Verify CFO email confirmation and attached filing attestation.",
            "cfo_signoff.eml",
        ]
    )
    ws.append(
        [
            "T-05",
            "Third-Party Security Attestation",
            "Obtain and review the annual SOC2 Type II report for the reporting vendor.",
            "vendor_soc2_2026.pdf",
        ]
    )
    wb.save(template_path)
    wb.close()

    # 2. Synthetic PDF (compliance_policy.pdf)
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page()
    page.insert_text(
        (72, 72),
        "2026 Regulatory Compliance Policy\n"
        "Version: 4.0\n"
        "Approved by: Risk & Compliance Committee on 2026-01-12.\n"
        "Next Review Date: 2027-01-12.",
    )
    pdf_doc.save(str(evidence_dir / "compliance_policy.pdf"))
    pdf_doc.close()

    # 3. Synthetic Word Document (board_minutes.docx)
    doc = Document()
    doc.add_heading("Risk Committee Minutes — January 2026", level=1)
    doc.add_paragraph(
        "Resolution 2026-01: The Committee unanimously approved the 2026 Regulatory Compliance Policy."
    )
    doc.save(str(evidence_dir / "board_minutes.docx"))

    # 4. Synthetic Excel Ledger with deliberate $500 variance (reg_ledger.xlsx)
    ledger_wb = Workbook()
    ledger_ws = ledger_wb.active
    ledger_ws.title = "Q4_Ledger"
    ledger_ws.append(["account_id", "reported_amount", "ledger_amount"])
    ledger_ws.append(["ACC-100", 10000.0, 10000.0])
    ledger_ws.append(["ACC-200", 25500.0, 25000.0])  # Intentional +500 variance
    ledger_ws.append(["ACC-300", 15000.0, 15000.0])
    ledger_wb.save(evidence_dir / "reg_ledger.xlsx")
    ledger_wb.close()

    # 5. Synthetic PNG Screenshot (portal_approval.png)
    img = Image.new("RGB", (400, 120), color=(245, 248, 250))
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "Compliance Portal: APPROVED (CCO 2026-01-15)", fill=(20, 40, 60))
    img.save(evidence_dir / "portal_approval.png")

    # 6. Synthetic Email with Embedded Attachment (cfo_signoff.eml)
    msg = EmailMessage()
    msg["From"] = "cfo@example.com"
    msg["To"] = "compliance@example.com"
    msg["Subject"] = "2026 Annual Regulatory Filing Sign-Off"
    msg["Date"] = "Fri, 16 Jan 2026 10:30:00 +0000"
    msg.set_content("Confirmed: I have reviewed and approved the 2026 regulatory filing.")
    msg.add_attachment(
        b"Signed CFO Attestation: All statutory schedules reviewed on 2026-01-16.",
        maintype="text",
        subtype="plain",
        filename="cfo_attestation.txt",
    )
    (evidence_dir / "cfo_signoff.eml").write_bytes(msg.as_bytes())

    return template_path, evidence_dir


def test_verifier_downgrades_uncited_pass(tmp_path: Path) -> None:
    """Anti-hallucination gate must strip fabricated citations and downgrade uncited PASS."""
    _, evidence_dir = _create_synthetic_mission_pack(tmp_path / "m1")
    llm = MockAuditLLMClient()
    index = ingest_evidence_directory(evidence_dir, tmp_path / "staging", llm_client=llm)

    try:
        fabricated = TestStepResult(
            test_id="T-99",
            mission_id="mission_1",
            row_number=2,
            test_step="Check nonexistent document",
            status=TestStatus.PASS,
            work_performed=["Checked policy"],
            citations=[
                Citation(
                    source_file="hallucinated_file.pdf",
                    location="Page 1",
                    excerpt="Looks compliant",
                )
            ],
            confidence=ConfidenceLevel.HIGH,
            needs_human_review=False,
        )
        verified = verify_step_result(fabricated, index)
        assert verified.citations == []
        assert verified.status == TestStatus.PARTIALLY_TESTED
        assert verified.needs_human_review is True
        assert any("unverified citation" in lim.lower() for lim in verified.limitations)
    finally:
        index.close()


def test_ingestion_unpacks_email_attachments_and_duckdb(tmp_path: Path) -> None:
    """Verify .eml attachments are recursively unpacked and Excel sheets are queryable in DuckDB."""
    _, evidence_dir = _create_synthetic_mission_pack(tmp_path / "m1")
    llm = MockAuditLLMClient()
    index = ingest_evidence_directory(evidence_dir, tmp_path / "staging", llm_client=llm)

    try:
        sources = index.known_source_files()
        assert "compliance_policy.pdf" in sources
        assert "board_minutes.docx" in sources
        assert "reg_ledger.xlsx" in sources
        assert "portal_approval.png" in sources
        assert "cfo_signoff.eml" in sources
        assert "cfo_signoff.eml -> cfo_attestation.txt" in sources

        ledger_item = next(i for i in index.items if i.source_file == "reg_ledger.xlsx")
        assert len(ledger_item.table_names) == 1
        sql_res = index.run_sql(
            f'SELECT SUM(reported_amount - ledger_amount) AS diff FROM "{ledger_item.table_names[0]}"'
        )
        assert sql_res["rows"][0]["diff"] == 500.0
    finally:
        index.close()


def test_end_to_end_batch_run(tmp_path: Path) -> None:
    """Run the full batch pipeline on a synthetic mission and verify Excel + Word + Markdown outputs."""
    data_root = tmp_path / "data"
    runs_root = tmp_path / "runs"
    mission_dir = data_root / "2026" / "mission_1"
    _create_synthetic_mission_pack(mission_dir)

    repo_root = Path(__file__).resolve().parents[1]
    mission_cfg = load_mission_config(repo_root / "config" / "missions" / "mission_1.yaml")

    results, consolidated_md, consolidated_docx = run_batch_missions(
        mission_configs=[mission_cfg],
        audit_year="2026",
        data_root=data_root,
        runs_root=runs_root,
        llm_client=MockAuditLLMClient(),
        run_id="test_run_01",
    )

    assert len(results) == 1
    res = results[0]
    by_id = {s.test_id: s for s in res.step_results}

    assert by_id["T-01"].status == TestStatus.PASS
    assert by_id["T-02"].status == TestStatus.FAIL  # DuckDB caught the $500 variance
    assert by_id["T-03"].status == TestStatus.PASS
    assert by_id["T-03"].needs_human_review is True  # Vision/OCR requires human review
    assert by_id["T-04"].status == TestStatus.PASS
    assert by_id["T-05"].status == TestStatus.NOT_TESTED  # Missing SOC2 report

    # Verify populated Excel workpaper
    excel_path = Path(res.output_excel_path)
    assert excel_path.exists()
    wb = load_workbook(excel_path)
    assert "_AI_Run_Summary" in wb.sheetnames
    assert "_Evidence_Inventory" in wb.sheetnames
    ws = wb["Test Steps"]
    assert ws["E2"].value == "PASS"
    assert ws["E3"].value == "FAIL"
    assert ws["E6"].value == "NOT_TESTED"
    wb.close()

    # Verify Markdown & Word mission reports contain all required audit sections
    md_text = Path(res.output_markdown_report_path).read_text(encoding="utf-8")
    assert "## 2. What Has Been Done" in md_text
    assert "## 3. What Has Not Been Done" in md_text
    assert "## 4. Limitations & Caveats" in md_text
    assert "## 5. Audit Findings & Exceptions" in md_text
    assert Path(res.output_docx_report_path).exists()

    # Verify consolidated annual reports
    assert consolidated_md.exists()
    assert consolidated_docx.exists()


def test_recursive_containers_zip_pdf_ooxml_and_depth_guard(tmp_path: Path) -> None:
    """Verify nested subfolders, .zip-in-.zip, PDF attachments, Office embeddings, and max_depth."""
    evidence_dir = tmp_path / "evidence"
    sub_dir = evidence_dir / "Q4_pack"
    sub_dir.mkdir(parents=True, exist_ok=True)

    # 1. Nested ZIP inside ZIP inside subfolder -> PDF
    deep_pdf_bytes = None
    pdoc = pymupdf.open()
    pdoc.new_page().insert_text((72, 72), "Deeply nested regulatory approval certificate 2026.")
    deep_pdf_bytes = pdoc.tobytes()
    pdoc.close()

    inner_zip_path = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner_zip_path, "w") as zf:
        zf.writestr("deep_policy.pdf", deep_pdf_bytes)

    outer_zip_path = sub_dir / "outer.zip"
    with zipfile.ZipFile(outer_zip_path, "w") as zf:
        zf.write(inner_zip_path, arcname="inner.zip")

    # 2. PDF with embedded CSV attachment (should be extracted and registered in DuckDB!)
    pdf_with_att = pymupdf.open()
    pdf_with_att.new_page().insert_text((72, 72), "Cover filing with embedded CSV schedule.")
    pdf_with_att.embfile_add(
        "schedule.csv",
        b"metric,amount\ncompliance_score,100\n",
        filename="schedule.csv",
    )
    pdf_with_att.save(str(evidence_dir / "filing_with_attachment.pdf"))
    pdf_with_att.close()

    # 3. Excel (.xlsx) with an embedded file in xl/embeddings/
    xlsx_path = evidence_dir / "workpaper_with_embed.xlsx"
    wb = Workbook()
    wb.active.append(["col1", "col2"])
    wb.active.append(["a", 1])
    wb.save(xlsx_path)
    wb.close()
    with zipfile.ZipFile(xlsx_path, "a") as zf:
        zf.writestr("xl/embeddings/approval_note.txt", b"Embedded Excel signoff note.")

    # 4. Word (.docx) with an embedded file in word/embeddings/
    docx_path = evidence_dir / "memo_with_embed.docx"
    wdoc = Document()
    wdoc.add_paragraph("Cover memo with embedded file.")
    wdoc.save(docx_path)
    with zipfile.ZipFile(docx_path, "a") as zf:
        zf.writestr("word/embeddings/memo_embed.txt", b"Embedded Word appendix text.")

    # Run full recursive ingestion
    index = ingest_evidence_directory(evidence_dir, tmp_path / "staging", llm_client=MockAuditLLMClient())
    try:
        sources = index.known_source_files()
        assert "Q4_pack/outer.zip -> inner.zip -> deep_policy.pdf" in sources
        assert "filing_with_attachment.pdf -> schedule.csv" in sources
        assert "workpaper_with_embed.xlsx -> approval_note.txt" in sources
        assert "memo_with_embed.docx -> memo_embed.txt" in sources

        # Confirm embedded CSV from PDF was automatically loaded into DuckDB
        csv_item = next(
            i for i in index.items if i.source_file == "filing_with_attachment.pdf -> schedule.csv"
        )
        assert len(csv_item.table_names) == 1
        sql_res = index.run_sql(f'SELECT amount FROM "{csv_item.table_names[0]}"')
        assert sql_res["rows"][0]["amount"] == 100
    finally:
        index.close()

    # Verify max_depth guard stops cleanly and logs a limitation
    shallow_index = ingest_evidence_directory(
        evidence_dir, tmp_path / "staging_shallow", llm_client=MockAuditLLMClient(), max_depth=1
    )
    try:
        assert "Q4_pack/outer.zip -> inner.zip -> deep_policy.pdf" not in shallow_index.known_source_files()
        assert any("maximum recursion depth" in lim.lower() for lim in shallow_index.ingestion_limitations)
    finally:
        shallow_index.close()
