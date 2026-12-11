"""Image and screenshot evidence parser using the enterprise Vision LLM."""

from __future__ import annotations

from pathlib import Path

from audit_agent.llm.client import BaseLLMClient
from audit_agent.schemas import EvidenceChunk


def parse_image_file(
    file_path: Path,
    source_label: str,
    llm_client: BaseLLMClient | None = None,
) -> tuple[list[EvidenceChunk], bool, list[str]]:
    """Analyze a screenshot or scanned image and return an indexed EvidenceChunk."""
    chunks: list[EvidenceChunk] = []
    limitations: list[str] = []

    if llm_client is None:
        limitations.append(
            f"Image {source_label} could not be analyzed because no Vision LLM client was configured."
        )
        return chunks, False, limitations

    try:
        description = llm_client.inspect_image(
            file_path,
            (
                "Describe this audit evidence screenshot/image in detail. Transcribe all visible "
                "text, dates, usernames, approval statuses, figures, and UI states. Note any "
                "cropped or illegible areas."
            ),
        )
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{source_label}::image",
                source_file=source_label,
                location="Image / Screenshot",
                content=f"[Vision Analysis]\n{description}",
                metadata={"image_path": str(file_path)},
            )
        )
        limitations.append(
            f"Image {source_label} was interpreted via Vision LLM; verify critical details manually."
        )
        return chunks, True, limitations
    except Exception as exc:
        limitations.append(f"Failed to analyze image {source_label}: {exc}")
        return chunks, False, limitations
