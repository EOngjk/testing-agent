"""Executes a single regulatory audit test step using the hybrid LLM + tool loop."""

from __future__ import annotations

import json
import re
from typing import Any

from audit_agent.engine.tools import TOOL_SCHEMAS, AuditToolExecutor
from audit_agent.ingestion.indexer import EvidenceIndex
from audit_agent.llm.client import BaseLLMClient
from audit_agent.schemas import (
    Citation,
    ConfidenceLevel,
    MissionConfig,
    TestStatus,
    TestStep,
    TestStepResult,
)

SYSTEM_PROMPT = """You are a senior regulatory internal auditor performing annual compliance testing.
You have tools to inspect the available evidence pack (PDFs, Word docs, Excel/CSV tables via DuckDB SQL, Outlook emails & attachments, and screenshots/scans).

STRICT AUDIT RULES:
1. Always inspect the available evidence using your tools before reaching a conclusion.
2. For any numeric totals, reconciliations, counts, or date-range checks in Excel/CSV files, ALWAYS use `query_spreadsheet_sql` rather than doing arithmetic in prose.
3. NEVER assume compliance or fabricate citations. If a referenced document or required evidence is missing or incomplete, set status to `NOT_TESTED` or `PARTIALLY_TESTED` and clearly explain what could not be done in `work_not_performed` and `limitations`.
4. Every claim in `work_performed` or `findings` MUST be backed by an exact entry in `citations` using the exact `source_file` name returned by the tools.
5. When finished investigating, respond ONLY with a valid JSON object matching this exact schema:
{
  "status": "PASS" | "FAIL" | "EXCEPTION" | "PARTIALLY_TESTED" | "NOT_TESTED",
  "work_performed": ["list of concrete audit procedures executed"],
  "work_not_performed": ["list of procedures that could not be completed and why"],
  "findings": ["list of exceptions, variances, or control failures identified"],
  "limitations": ["data quality, missing docs, OCR/vision caveats, or scope limits"],
  "citations": [
    {"source_file": "exact source_file from tools", "location": "Page / Sheet / Row / Email Body", "excerpt": "brief verbatim quote or exact SQL figure"}
  ],
  "confidence": "HIGH" | "MEDIUM" | "LOW",
  "needs_human_review": true | false
}
"""


def _extract_json_block(text: str) -> dict[str, Any]:
    text = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        return json.loads(fence_match.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    return json.loads(text)


def execute_test_step(
    mission_config: MissionConfig,
    step: TestStep,
    evidence_index: EvidenceIndex,
    llm_client: BaseLLMClient,
    max_turns: int = 8,
) -> TestStepResult:
    """Run the tool-calling audit loop for a single TestStep."""
    if not evidence_index.items:
        return TestStepResult(
            test_id=step.test_id,
            mission_id=mission_config.mission_id,
            row_number=step.row_number,
            test_step=step.test_step,
            status=TestStatus.NOT_TESTED,
            work_performed=["Checked evidence directory for mission materials."],
            work_not_performed=[
                f"Could not execute test step '{step.test_id}' because no evidence files were provided."
            ],
            limitations=["Evidence pack directory was empty or missing."],
            confidence=ConfidenceLevel.HIGH,
            needs_human_review=True,
        )

    executor = AuditToolExecutor(evidence_index=evidence_index, llm_client=llm_client)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Mission: {mission_config.mission_name} ({mission_config.mission_id})\n"
                f"Test ID: {step.test_id}\n"
                f"Control Objective: {step.control_objective or 'N/A'}\n"
                f"Test Step: {step.test_step}\n"
                f"Referenced Materials: {step.referenced_materials or 'Not specified'}\n\n"
                "Please inspect the available evidence using your tools and output the final JSON assessment."
            ),
        },
    ]

    tool_trace: list[dict[str, Any]] = []
    final_content: str | None = None

    for _turn in range(max_turns):
        resp = llm_client.chat_with_tools(messages=messages, tools=TOOL_SCHEMAS)
        tool_calls = resp.get("tool_calls") or []
        content = resp.get("content")

        if tool_calls:
            messages.append(
                {
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"]),
                            },
                        }
                        for tc in tool_calls
                    ],
                }
            )
            for tc in tool_calls:
                output = executor.execute(tc["name"], tc["arguments"])
                tool_trace.append(
                    {
                        "tool": tc["name"],
                        "arguments": tc["arguments"],
                        "output_preview": output[:500],
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tc["name"],
                        "content": output,
                    }
                )
            continue

        if content:
            final_content = content
            break

    if not final_content:
        return TestStepResult(
            test_id=step.test_id,
            mission_id=mission_config.mission_id,
            row_number=step.row_number,
            test_step=step.test_step,
            status=TestStatus.NOT_TESTED,
            work_performed=["Initiated automated evidence review."],
            work_not_performed=[
                "Agent reached maximum tool-calling turns without producing a final assessment."
            ],
            limitations=["Exceeded max_turns limit; manual auditor review required."],
            confidence=ConfidenceLevel.LOW,
            needs_human_review=True,
            tool_trace=tool_trace,
        )

    try:
        parsed = _extract_json_block(final_content)
        citations = [Citation(**c) for c in parsed.get("citations", [])]
        return TestStepResult(
            test_id=step.test_id,
            mission_id=mission_config.mission_id,
            row_number=step.row_number,
            test_step=step.test_step,
            status=TestStatus(parsed.get("status", "NOT_TESTED")),
            work_performed=list(parsed.get("work_performed", [])),
            work_not_performed=list(parsed.get("work_not_performed", [])),
            findings=list(parsed.get("findings", [])),
            limitations=list(parsed.get("limitations", [])),
            citations=citations,
            confidence=ConfidenceLevel(parsed.get("confidence", "MEDIUM")),
            needs_human_review=bool(parsed.get("needs_human_review", False)),
            tool_trace=tool_trace,
        )
    except Exception as exc:
        return TestStepResult(
            test_id=step.test_id,
            mission_id=mission_config.mission_id,
            row_number=step.row_number,
            test_step=step.test_step,
            status=TestStatus.PARTIALLY_TESTED,
            work_performed=["Executed evidence review tools."],
            work_not_performed=["Could not parse structured JSON verdict from model output."],
            limitations=[f"Model output parsing error: {exc}"],
            confidence=ConfidenceLevel.LOW,
            needs_human_review=True,
            tool_trace=tool_trace,
        )
