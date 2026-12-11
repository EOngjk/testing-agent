"""Deterministic anti-hallucination verifier for TestStepResult."""

from __future__ import annotations

from audit_agent.ingestion.indexer import EvidenceIndex
from audit_agent.schemas import ConfidenceLevel, TestStatus, TestStepResult


def verify_step_result(
    result: TestStepResult,
    evidence_index: EvidenceIndex,
) -> TestStepResult:
    """Validate citations against the EvidenceIndex and enforce audit-grade guardrails."""
    known_files = evidence_index.known_source_files()
    known_lower = {f.lower(): f for f in known_files}
    ocr_files = {item.source_file.lower() for item in evidence_index.items if item.ocr_used}

    valid_citations = []
    invalid_sources: list[str] = []
    uses_ocr_evidence = False

    for cit in result.citations:
        key = cit.source_file.lower().strip()
        if key in known_lower:
            cit.source_file = known_lower[key]
            valid_citations.append(cit)
            if key in ocr_files:
                uses_ocr_evidence = True
        else:
            invalid_sources.append(cit.source_file)

    result.citations = valid_citations

    if invalid_sources:
        result.limitations.append(
            "Verifier removed unverified citation(s) not present in evidence pack: "
            + ", ".join(invalid_sources)
        )
        result.needs_human_review = True

    if result.status == TestStatus.PASS and not result.citations:
        result.status = TestStatus.PARTIALLY_TESTED
        result.work_not_performed.append(
            "Could not confirm PASS status because no verifiable evidence citation was provided."
        )
        result.limitations.append(
            "Automated verifier downgraded PASS to PARTIALLY_TESTED due to missing valid citations."
        )
        result.needs_human_review = True

    if uses_ocr_evidence:
        note = "Test relied on OCR/Vision-extracted evidence; manual spot-check recommended."
        if note not in result.limitations:
            result.limitations.append(note)
        result.needs_human_review = True

    if result.confidence == ConfidenceLevel.LOW:
        result.needs_human_review = True

    if result.status in {TestStatus.FAIL, TestStatus.EXCEPTION, TestStatus.NOT_TESTED}:
        result.needs_human_review = True

    return result
