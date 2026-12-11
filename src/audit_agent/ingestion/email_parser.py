"""Outlook .msg and standard .eml parser with recursive attachment unpacking."""

from __future__ import annotations

import email
from email import policy
from pathlib import Path

from audit_agent.schemas import EvidenceChunk


def parse_eml_file(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
) -> tuple[list[EvidenceChunk], list[tuple[Path, str]], list[str]]:
    """Parse an .eml file, returning (chunks, extracted_attachments, limitations)."""
    chunks: list[EvidenceChunk] = []
    attachments: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        raw = file_path.read_bytes()
        msg = email.message_from_bytes(raw, policy=policy.default)
        headers = [
            f"From: {msg.get('From', '')}",
            f"To: {msg.get('To', '')}",
            f"Cc: {msg.get('Cc', '')}",
            f"Date: {msg.get('Date', '')}",
            f"Subject: {msg.get('Subject', '')}",
        ]
        body_parts: list[str] = []
        attach_dir = staging_dir / f"{file_path.stem}_attachments"

        if msg.is_multipart():
            for part in msg.walk():
                disposition = str(part.get_content_disposition() or "")
                filename = part.get_filename()
                if filename or "attachment" in disposition.lower():
                    payload = part.get_payload(decode=True)
                    if payload and filename:
                        attach_dir.mkdir(parents=True, exist_ok=True)
                        safe_name = Path(filename).name
                        out_path = attach_dir / safe_name
                        out_path.write_bytes(payload)
                        attachments.append((out_path, f"{source_label} -> {safe_name}"))
                    else:
                        limitations.append(
                            f"Attachment in {source_label} could not be decoded or lacked a filename."
                        )
                elif part.get_content_type() == "text/plain":
                    text = part.get_content()
                    if isinstance(text, str) and text.strip():
                        body_parts.append(text.strip())
        else:
            text = msg.get_content()
            if isinstance(text, str) and text.strip():
                body_parts.append(text.strip())

        body_text = "\n\n".join(body_parts) or "(No plain-text email body)"
        content = "\n".join(headers) + "\n\nBody:\n" + body_text
        chunks.append(
            EvidenceChunk(
                chunk_id=f"{source_label}::email_body",
                source_file=source_label,
                location="Email Headers & Body",
                content=content,
                metadata={"subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", ""))},
            )
        )
    except Exception as exc:
        limitations.append(f"Failed to parse .eml file {source_label}: {exc}")

    return chunks, attachments, limitations


def parse_msg_file(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
) -> tuple[list[EvidenceChunk], list[tuple[Path, str]], list[str]]:
    """Parse an Outlook .msg file using extract-msg and unpack attachments."""
    chunks: list[EvidenceChunk] = []
    attachments: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        import extract_msg

        msg = extract_msg.Message(str(file_path))
        try:
            headers = [
                f"From: {msg.sender or ''}",
                f"To: {msg.to or ''}",
                f"Cc: {msg.cc or ''}",
                f"Date: {msg.date or ''}",
                f"Subject: {msg.subject or ''}",
            ]
            body = (msg.body or "").strip() or "(No plain-text email body)"
            content = "\n".join(headers) + "\n\nBody:\n" + body
            chunks.append(
                EvidenceChunk(
                    chunk_id=f"{source_label}::email_body",
                    source_file=source_label,
                    location="Email Headers & Body",
                    content=content,
                    metadata={"subject": str(msg.subject or ""), "date": str(msg.date or "")},
                )
            )

            attach_dir = staging_dir / f"{file_path.stem}_attachments"
            for idx, att in enumerate(msg.attachments or []):
                filename = (
                    getattr(att, "longFilename", None)
                    or getattr(att, "shortFilename", None)
                    or getattr(att, "name", None)
                )
                data = getattr(att, "data", None)
                att_type = str(getattr(att, "type", "")).lower()

                if isinstance(data, (bytes, bytearray)):
                    attach_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = Path(str(filename or f"attachment_{idx + 1}.bin")).name
                    out_path = attach_dir / f"{idx + 1}_{safe_name}"
                    out_path.write_bytes(bytes(data))
                    attachments.append((out_path, f"{source_label} -> {safe_name}"))
                elif att_type == "msg" or hasattr(data, "body"):
                    # Nested Outlook .msg object attached directly inside another .msg
                    nested_msg = data
                    nested_name = str(
                        filename or getattr(nested_msg, "subject", None) or f"nested_email_{idx + 1}"
                    )
                    nested_label = f"{source_label} -> {nested_name}"
                    nested_headers = [
                        f"From: {getattr(nested_msg, 'sender', '') or ''}",
                        f"To: {getattr(nested_msg, 'to', '') or ''}",
                        f"Cc: {getattr(nested_msg, 'cc', '') or ''}",
                        f"Date: {getattr(nested_msg, 'date', '') or ''}",
                        f"Subject: {getattr(nested_msg, 'subject', '') or ''}",
                    ]
                    nested_body = (getattr(nested_msg, "body", "") or "").strip() or "(No plain-text email body)"
                    chunks.append(
                        EvidenceChunk(
                            chunk_id=f"{nested_label}::email_body",
                            source_file=nested_label,
                            location="Nested Email Headers & Body",
                            content="\n".join(nested_headers) + "\n\nBody:\n" + nested_body,
                        )
                    )
                    for sub_idx, sub_att in enumerate(getattr(nested_msg, "attachments", None) or []):
                        sub_name = (
                            getattr(sub_att, "longFilename", None)
                            or getattr(sub_att, "shortFilename", None)
                            or f"nested_attachment_{sub_idx + 1}.bin"
                        )
                        sub_data = getattr(sub_att, "data", None)
                        if isinstance(sub_data, (bytes, bytearray)):
                            attach_dir.mkdir(parents=True, exist_ok=True)
                            safe_sub = Path(str(sub_name)).name
                            out_sub = attach_dir / f"{idx + 1}_{sub_idx + 1}_{safe_sub}"
                            out_sub.write_bytes(bytes(sub_data))
                            attachments.append((out_sub, f"{nested_label} -> {safe_sub}"))
                else:
                    limitations.append(
                        f"Attachment #{idx + 1} in {source_label} was embedded or non-binary and skipped."
                    )
        finally:
            msg.close()
    except Exception as exc:
        limitations.append(f"Failed to parse Outlook .msg file {source_label}: {exc}")

    return chunks, attachments, limitations
