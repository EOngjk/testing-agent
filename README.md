# Annual Regulatory Audit Testing Agent

Automated batch-execution Python agent for performing annual regulatory audit testing across **4 audit missions**.

## Key Capabilities
- **Multi-Format Evidence Ingestion**: Parses PDFs (with automatic scanned-page Vision OCR fallback), Word (`.docx`), Excel/CSV (registered into DuckDB for deterministic SQL checks), images/screenshots, and Outlook `.msg` / `.eml` emails (recursively unpacking attachments with full provenance).
- **Enterprise Private Cloud LLM**: Provider-agnostic adapter (`litellm`) supporting **Azure OpenAI**, **AWS Bedrock**, and **Google Vertex AI**, plus an offline `--mock` mode for CI/testing.
- **Anti-Hallucination Citation Verifier**: Validates every cited file against the `EvidenceIndex` and automatically downgrades uncited `PASS` results to `PARTIALLY_TESTED`.
- **Audit-Ready Deliverables**:
  - Populated Excel workpapers preserving original template styling, plus `_AI_Run_Summary` and `_Evidence_Inventory` tabs.
  - Executive Audit Reports (`.docx` + `.md`) detailing **What Has Been Done**, **What Has Not Been Done**, **Limitations**, and **Audit Findings**.

## Quickstart

```powershell
# 1. Initialize annual folders for missions 1..4
audit-agent init-year --year 2026

# 2. Drop each mission's template.xlsx and raw evidence files into:
#    data/2026/mission_1/template.xlsx
#    data/2026/mission_1/evidence/

# 3. Configure .env with your enterprise LLM credentials (copy from .env.example)

# 4. Run all 4 missions end-to-end
audit-agent run --year 2026
```

## Running Automated Tests
```powershell
pytest
```
