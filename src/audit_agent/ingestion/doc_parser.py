"""PDF (with scanned-page Vision fallback + embedded attachments) and Word (.docx) evidence parsers."""

from __future__ import annotations

from pathlib import Path

from audit_agent.ingestion.container_parser import extract_ooxml_embeddings
from audit_agent.llm.client import BaseLLMClient
from audit_agent.schemas import EvidenceChunk

SCANNED_PAGE_CHAR_THRESHOLD = 40


def parse_pdf_file(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
    llm_client: BaseLLMClient | None = None,
) -> tuple[list[EvidenceChunk], bool, list[tuple[Path, str]], list[str]]:
    """Extract text page-by-page + embedded PDF attachments; route scanned pages to Vision LLM."""
    chunks: list[EvidenceChunk] = []
    ocr_used = False
    attachments: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        import pymupdf

        doc = pymupdf.open(str(file_path))
        try:
            if doc.is_encrypted:
                limitations.append(f"PDF {source_label} is password-protected and could not be read.")
                return chunks, ocr_used, attachments, limitations

            for page_idx in range(len(doc)):
                page = doc[page_idx]
                page_num = page_idx + 1
                raw_text = (page.get_text("text") or "").strip()
                text = raw_text

                if len(raw_text) < SCANNED_PAGE_CHAR_THRESHOLD:
                    # Treat as scanned / image-heavy page
                    if llm_client is not None:
                        ocr_used = True
                        img_dir = staging_dir / "rendered_pages"
                        img_dir.mkdir(parents=True, exist_ok=True)
                        pix = page.get_pixmap(dpi=180)
                        img_path = img_dir / f"{file_path.stem}_p{page_num}.png"
                        pix.save(str(img_path))
                        vision_text = llm_client.inspect_image(
                            img_path,
                            (
                                "Extract all visible text, tables, dates, signatures, and approval "
                                "stamps from this scanned audit document page. Be strictly factual "
                                "and note any illegible areas."
                            ),
                        )
                        text = f"[OCR/Vision Extracted]\n{vision_text}"
                        limitations.append(
                            f"{source_label} Page {page_num} had minimal digital text and was "
                            "processed via Vision OCR; verify key figures/signatures manually."
                        )
                    else:
                        limitations.append(
                            f"{source_label} Page {page_num} appears scanned/image-only and no "
                            "Vision model was configured."
                        )

                if text:
                    chunks.append(
                        EvidenceChunk(
                            chunk_id=f"{source_label}::page_{page_num}",
                            source_file=source_label,
                            location=f"Page {page_num}",
                            content=text,
                            metadata={"page": page_num, "ocr_used": len(raw_text) < SCANNED_PAGE_CHAR_THRESHOLD},
                        )
                    )

            # Extract any embedded PDF attachments / portfolio files
            emb_names = list(doc.embfile_names() or [])
            if emb_names:
                emb_dir = staging_dir / f"{file_path.stem}_pdf_attachments"
                emb_dir.mkdir(parents=True, exist_ok=True)
                for idx, emb_name in enumerate(emb_names, start=1):
                    try:
                        info = doc.embfile_info(emb_name) or {}
                        filename = info.get("filename") or emb_name
                        safe_name = Path(str(filename)).name or f"attachment_{idx}.bin"
                        payload = doc.embfile_get(emb_name)
                        out_path = emb_dir / f"{idx}_{safe_name}"
                        out_path.write_bytes(payload)
                        attachments.append((out_path, f"{source_label} -> {safe_name}"))
                    except Exception as emb_exc:
                        limitations.append(
                            f"Failed to extract embedded attachment '{emb_name}' from {source_label}: {emb_exc}"
                        )
        finally:
            doc.close()
    except Exception as exc:
        limitations.append(f"Failed to parse PDF {source_label}: {exc}")

    return chunks, ocr_used, attachments, limitations


def parse_docx_file(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
) -> tuple[list[EvidenceChunk], list[tuple[Path, str]], list[str]]:
    """Extract paragraphs, tables, and embedded OOXML files from a Word (.docx) file."""
    chunks: list[EvidenceChunk] = []
    attachments: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        from docx import Document

        doc = Document(str(file_path))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        if paragraphs:
            chunks.append(
                EvidenceChunk(
                    chunk_id=f"{source_label}::body",
                    source_file=source_label,
                    location="Document Body",
                    content="\n".join(paragraphs),
                )
            )

        for t_idx, table in enumerate(doc.tables, start=1):
            rows_text: list[str] = []
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                rows_text.append(" | ".join(cells))
            if rows_text:
                chunks.append(
                    EvidenceChunk(
                        chunk_id=f"{source_label}::table_{t_idx}",
                        source_file=source_label,
                        location=f"Table {t_idx}",
                        content="\n".join(rows_text),
                    )
                )

        emb_files, emb_lims = extract_ooxml_embeddings(file_path, source_label, staging_dir)
        attachments.extend(emb_files)
        limitations.extend(emb_lims)

        if not chunks and not attachments:
            limitations.append(f"Word document {source_label} contained no extractable text or tables.")
    except Exception as exc:
        limitations.append(f"Failed to parse Word document {source_label}: {exc}")

    return chunks, attachments, limitations
