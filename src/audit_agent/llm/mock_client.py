"""Deterministic mock LLM client for offline end-to-end testing of the agent pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from audit_agent.llm.client import BaseLLMClient


class MockAuditLLMClient(BaseLLMClient):
    """Simulates realistic multi-turn tool calling (evidence search, DuckDB SQL, vision) without network."""

    def inspect_image(self, image_path: Path, prompt: str) -> str:
        return (
            f"Screenshot '{image_path.name}' shows Compliance Portal Approval Dashboard: "
            "Policy Annual Review Status = APPROVED, Approver = Jane Doe (CCO), "
            "Timestamp = 2026-01-15 09:42 UTC."
        )

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        user_prompt = next((m["content"] for m in messages if m["role"] == "user"), "")
        tool_messages = [m for m in messages if m["role"] == "tool"]

        # Turn 1: always call list_evidence first
        if not tool_messages:
            return {
                "content": None,
                "tool_calls": [
                    {"id": "call_1", "name": "list_evidence", "arguments": {}},
                ],
            }

        # Parse list_evidence output
        list_payload = json.loads(tool_messages[0]["content"])
        files = list_payload.get("files", [])

        # Turn 2: call targeted tool depending on the test step
        if len(tool_messages) == 1:
            if "reconcil" in user_prompt.lower() or "ledger" in user_prompt.lower():
                table_name = None
                for f in files:
                    if f.get("table_names"):
                        table_name = f["table_names"][0]
                        break
                if table_name:
                    return {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_2",
                                "name": "query_spreadsheet_sql",
                                "arguments": {
                                    "sql": (
                                        f'SELECT COUNT(*) AS row_cnt, '
                                        f'SUM(reported_amount - ledger_amount) AS total_variance '
                                        f'FROM "{table_name}"'
                                    )
                                },
                            }
                        ],
                    }

            if "screenshot" in user_prompt.lower() or "portal" in user_prompt.lower():
                img_file = next((f["source_file"] for f in files if f["file_type"] == "image"), None)
                if img_file:
                    return {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_2",
                                "name": "inspect_image",
                                "arguments": {
                                    "source_file": img_file,
                                    "question": "Verify approval status, approver name, and date.",
                                },
                            }
                        ],
                    }

            return {
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_2",
                        "name": "search_evidence",
                        "arguments": {"query": user_prompt[:80], "top_k": 5},
                    }
                ],
            }

        # Turn 3: synthesize structured audit verdict based on actual tool output
        second_tool_name = tool_messages[1].get("name", "")
        second_payload = json.loads(tool_messages[1]["content"])

        # Case A: Reconciliation SQL check
        if second_tool_name == "query_spreadsheet_sql" and "rows" in second_payload:
            row = second_payload["rows"][0] if second_payload["rows"] else {}
            variance = row.get("total_variance", 0) or 0
            ledger_file = next((f["source_file"] for f in files if f["file_type"] in {"xlsx", "csv"}), "")
            if abs(float(variance)) > 0:
                verdict = {
                    "status": "FAIL",
                    "work_performed": [
                        f"Executed deterministic DuckDB reconciliation query across {row.get('row_cnt')} ledger records."
                    ],
                    "work_not_performed": [],
                    "findings": [
                        f"Unreconciled variance of {variance} identified between reported_amount and ledger_amount."
                    ],
                    "limitations": [],
                    "citations": [
                        {
                            "source_file": ledger_file,
                            "location": "DuckDB SQL Aggregation",
                            "excerpt": f"row_cnt={row.get('row_cnt')}, total_variance={variance}",
                        }
                    ],
                    "confidence": "HIGH",
                    "needs_human_review": True,
                }
            else:
                verdict = {
                    "status": "PASS",
                    "work_performed": [
                        f"Executed deterministic DuckDB reconciliation query across {row.get('row_cnt')} ledger records; variance is 0."
                    ],
                    "work_not_performed": [],
                    "findings": [],
                    "limitations": [],
                    "citations": [
                        {
                            "source_file": ledger_file,
                            "location": "DuckDB SQL Aggregation",
                            "excerpt": f"row_cnt={row.get('row_cnt')}, total_variance=0",
                        }
                    ],
                    "confidence": "HIGH",
                    "needs_human_review": False,
                }
            return {"content": json.dumps(verdict), "tool_calls": []}

        # Case B: Vision screenshot check
        if second_tool_name == "inspect_image":
            img_file = second_payload.get("source_file", "")
            verdict = {
                "status": "PASS",
                "work_performed": ["Inspected approval portal screenshot via Vision LLM."],
                "work_not_performed": [],
                "findings": [],
                "limitations": ["Relied on point-in-time screenshot rather than direct database export."],
                "citations": [
                    {
                        "source_file": img_file,
                        "location": "Image / Screenshot",
                        "excerpt": second_payload.get("vision_response", "")[:180],
                    }
                ],
                "confidence": "MEDIUM",
                "needs_human_review": True,
            }
            return {"content": json.dumps(verdict), "tool_calls": []}

        # Case C: Missing evidence test
        if "soc2" in user_prompt.lower() or "penetration" in user_prompt.lower():
            verdict = {
                "status": "NOT_TESTED",
                "work_performed": ["Searched entire evidence pack for referenced third-party attestation report."],
                "work_not_performed": [
                    "Could not verify annual third-party attestation because the referenced SOC2 / penetration report was not provided in the evidence folder."
                ],
                "findings": [],
                "limitations": ["Missing required evidence document referenced in workpaper."],
                "citations": [],
                "confidence": "HIGH",
                "needs_human_review": True,
            }
            return {"content": json.dumps(verdict), "tool_calls": []}

        # Case D: Standard document/email search check
        matches = second_payload if isinstance(second_payload, list) else []
        if matches:
            top = matches[0]
            verdict = {
                "status": "PASS",
                "work_performed": [
                    f"Reviewed '{top['source_file']}' ({top['location']}) to confirm compliance requirement."
                ],
                "work_not_performed": [],
                "findings": [],
                "limitations": [],
                "citations": [
                    {
                        "source_file": top["source_file"],
                        "location": top["location"],
                        "excerpt": top["excerpt"][:180],
                    }
                ],
                "confidence": "HIGH",
                "needs_human_review": False,
            }
        else:
            verdict = {
                "status": "NOT_TESTED",
                "work_performed": ["Searched indexed evidence pack for relevant documentation."],
                "work_not_performed": ["No matching evidence found for this test step."],
                "findings": [],
                "limitations": ["Referenced materials not found in evidence pack."],
                "citations": [],
                "confidence": "MEDIUM",
                "needs_human_review": True,
            }
        return {"content": json.dumps(verdict), "tool_calls": []}
