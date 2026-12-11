"""Batch orchestrator for running 1..4 audit missions end-to-end with checkpointing."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from audit_agent.engine.step_agent import execute_test_step
from audit_agent.engine.verifier import verify_step_result
from audit_agent.engine.workpaper_reader import read_test_steps
from audit_agent.ingestion.indexer import ingest_evidence_directory
from audit_agent.llm.client import BaseLLMClient
from audit_agent.reporting.excel_writer import write_workpaper_results
from audit_agent.reporting.report_generator import (
    write_consolidated_report,
    write_mission_reports,
)
from audit_agent.schemas import MissionConfig, MissionRunResult, TestStepResult


def run_single_mission(
    mission_config: MissionConfig,
    audit_year: str,
    run_id: str,
    template_path: Path,
    evidence_dir: Path,
    output_dir: Path,
    llm_client: BaseLLMClient,
) -> MissionRunResult:
    """Ingest evidence, execute all test steps with checkpointing, verify, and generate deliverables."""
    mission_out = output_dir / mission_config.mission_id
    mission_out.mkdir(parents=True, exist_ok=True)
    staging_dir = mission_out / "_staging"
    state_path = mission_out / "state.json"

    # 1. Ingest all multi-format evidence
    evidence_index = ingest_evidence_directory(
        evidence_dir=evidence_dir,
        staging_dir=staging_dir,
        llm_client=llm_client,
    )

    try:
        # 2. Read test steps from the Excel workpaper
        steps = read_test_steps(template_path=template_path, mission_config=mission_config)

        # 3. Load checkpointed results if resuming a partial run
        completed_by_id: dict[str, TestStepResult] = {}
        if state_path.exists():
            raw_state = json.loads(state_path.read_text(encoding="utf-8"))
            for item in raw_state.get("step_results", []):
                res = TestStepResult(**item)
                completed_by_id[res.test_id] = res

        step_results: list[TestStepResult] = []
        for step in steps:
            if step.test_id in completed_by_id:
                step_results.append(completed_by_id[step.test_id])
                continue

            raw_result = execute_test_step(
                mission_config=mission_config,
                step=step,
                evidence_index=evidence_index,
                llm_client=llm_client,
            )
            verified_result = verify_step_result(raw_result, evidence_index)
            step_results.append(verified_result)

            # Checkpoint after every step
            checkpoint = {
                "mission_id": mission_config.mission_id,
                "run_id": run_id,
                "step_results": [r.model_dump(mode="json") for r in step_results],
            }
            state_path.write_text(json.dumps(checkpoint, indent=2), encoding="utf-8")

        mission_result = MissionRunResult(
            mission_id=mission_config.mission_id,
            mission_name=mission_config.mission_name,
            audit_year=audit_year,
            run_id=run_id,
            completed_at=datetime.now(timezone.utc),
            template_path=str(template_path.resolve()),
            evidence_dir=str(evidence_dir.resolve()),
            evidence_items=evidence_index.items,
            ingestion_limitations=evidence_index.ingestion_limitations,
            step_results=step_results,
        )

        # 4. Write populated Excel workpaper
        excel_out = mission_out / f"{mission_config.mission_id}_{audit_year}_workpaper_draft.xlsx"
        write_workpaper_results(
            template_path=template_path,
            output_path=excel_out,
            mission_config=mission_config,
            mission_result=mission_result,
        )
        mission_result.output_excel_path = str(excel_out.resolve())

        # 5. Generate Mission Audit Reports (Markdown + Word .docx)
        md_path, docx_path = write_mission_reports(
            mission_result=mission_result,
            output_dir=mission_out,
        )
        mission_result.output_markdown_report_path = str(md_path.resolve())
        mission_result.output_docx_report_path = str(docx_path.resolve())

        # Persist full immutable run summary JSON
        (mission_out / "mission_result.json").write_text(
            mission_result.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return mission_result
    finally:
        evidence_index.close()


def run_batch_missions(
    mission_configs: list[MissionConfig],
    audit_year: str,
    data_root: Path,
    runs_root: Path,
    llm_client: BaseLLMClient,
    run_id: str | None = None,
) -> tuple[list[MissionRunResult], Path, Path]:
    """Run all configured missions end-to-end and produce a consolidated annual report."""
    actual_run_id = run_id or datetime.now(timezone.utc).strftime("run_%Y%m%d_%H%M%S")
    run_dir = runs_root / audit_year / actual_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    results: list[MissionRunResult] = []
    for cfg in mission_configs:
        mission_data_dir = data_root / audit_year / cfg.mission_id
        template_path = mission_data_dir / "template.xlsx"
        evidence_dir = mission_data_dir / "evidence"
        if not template_path.exists():
            continue
        res = run_single_mission(
            mission_config=cfg,
            audit_year=audit_year,
            run_id=actual_run_id,
            template_path=template_path,
            evidence_dir=evidence_dir,
            output_dir=run_dir,
            llm_client=llm_client,
        )
        results.append(res)

    consolidated_md, consolidated_docx = write_consolidated_report(
        audit_year=audit_year,
        run_id=actual_run_id,
        mission_results=results,
        output_dir=run_dir,
    )
    return results, consolidated_md, consolidated_docx
