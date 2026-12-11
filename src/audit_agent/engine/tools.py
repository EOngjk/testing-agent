"""Deterministic tools exposed to the Audit Step Agent."""

from __future__ import annotations

import json
from typing import Any

from audit_agent.ingestion.indexer import EvidenceIndex
from audit_agent.llm.client import BaseLLMClient

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_evidence",
            "description": (
                "List all ingested evidence files, their file types, DuckDB table names, "
                "and any ingestion limitations."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_evidence",
            "description": (
                "Search across all indexed PDFs, Word docs, emails, spreadsheets, and images "
                "for relevant excerpts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords or phrase to search for."},
                    "top_k": {"type": "integer", "description": "Maximum chunks to return (default 6)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "Read all indexed chunks/pages of a specific evidence file by source_file name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source_file": {
                        "type": "string",
                        "description": "Exact or partial source_file provenance name from list_evidence.",
                    }
                },
                "required": ["source_file"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_spreadsheet_sql",
            "description": (
                "Run a read-only DuckDB SELECT query against registered Excel/CSV tables "
                "for exact sums, counts, reconciliations, and date/threshold checks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "Read-only SQL SELECT statement targeting tables from list_evidence.",
                    }
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_image",
            "description": (
                "Ask the enterprise Vision model a specific verification question about an image "
                "or screenshot (e.g., verify signature, date, approval status)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_file": {"type": "string", "description": "Image source_file name."},
                    "question": {"type": "string", "description": "Specific audit verification question."},
                },
                "required": ["source_file", "question"],
            },
        },
    },
]


class AuditToolExecutor:
    """Executes tool calls against the mission's EvidenceIndex."""

    def __init__(self, evidence_index: EvidenceIndex, llm_client: BaseLLMClient) -> None:
        self.evidence_index = evidence_index
        self.llm_client = llm_client

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> str:
        if tool_name == "list_evidence":
            result = {
                "files": self.evidence_index.list_files_summary(),
                "ingestion_limitations": self.evidence_index.ingestion_limitations,
            }
        elif tool_name == "search_evidence":
            query = str(arguments.get("query", ""))
            top_k = int(arguments.get("top_k", 6))
            result = self.evidence_index.search_chunks(query=query, top_k=top_k)
        elif tool_name == "read_document":
            source_file = str(arguments.get("source_file", ""))
            result = self.evidence_index.read_file_chunks(source_file=source_file)
        elif tool_name == "query_spreadsheet_sql":
            sql = str(arguments.get("sql", ""))
            result = self.evidence_index.run_sql(sql)
        elif tool_name == "inspect_image":
            source_file = str(arguments.get("source_file", ""))
            question = str(arguments.get("question", "Describe what is visible."))
            img_path = self.evidence_index.find_image_path(source_file)
            if img_path is None:
                result = {"error": f"Image '{source_file}' not found in evidence index."}
            else:
                answer = self.llm_client.inspect_image(img_path, question)
                result = {"source_file": source_file, "vision_response": answer}
        else:
            result = {"error": f"Unknown tool: {tool_name}"}

        return json.dumps(result, default=str, ensure_ascii=False)
