"""Reads audit test steps from a mission's Excel workpaper template."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from audit_agent.schemas import MissionConfig, TestStep


def _cell_str(val: object) -> str:
    if val is None:
        return ""
    return str(val).strip()


def read_test_steps(template_path: Path, mission_config: MissionConfig) -> list[TestStep]:
    """Load test steps from the configured sheet and columns of an Excel workpaper."""
    wb = load_workbook(filename=template_path, data_only=True)
    try:
        wp = mission_config.workpaper
        if wp.sheet_name not in wb.sheetnames:
            raise ValueError(
                f"Sheet '{wp.sheet_name}' not found in {template_path.name}. "
                f"Available sheets: {wb.sheetnames}"
            )
        ws = wb[wp.sheet_name]
        cols = wp.columns
        steps: list[TestStep] = []

        for row_idx in range(wp.start_row, ws.max_row + 1):
            test_id = _cell_str(ws[f"{cols.test_id}{row_idx}"].value)
            test_step = _cell_str(ws[f"{cols.test_step}{row_idx}"].value)
            if not test_id and not test_step:
                continue
            if not test_id:
                test_id = f"{mission_config.mission_id.upper()}-R{row_idx}"

            steps.append(
                TestStep(
                    row_number=row_idx,
                    test_id=test_id,
                    control_objective=_cell_str(ws[f"{cols.control_objective}{row_idx}"].value),
                    test_step=test_step,
                    referenced_materials=_cell_str(
                        ws[f"{cols.referenced_materials}{row_idx}"].value
                    ),
                )
            )
        return steps
    finally:
        wb.close()
