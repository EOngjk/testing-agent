"""Recursive extractors for .zip archives and Office (.xlsx/.docx) embedded objects."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

MAX_ARCHIVE_UNCOMPRESSED_BYTES = 200 * 1024 * 1024  # 200 MB zip-bomb guard


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name.replace("\x00", "").strip()
    return cleaned or "embedded_file.bin"


def _parse_ole10_native(stream_bytes: bytes) -> tuple[str, bytes] | None:
    """Extract (filename, payload_bytes) from a Windows OLE10Native package stream."""
    try:
        if len(stream_bytes) < 12:
            return None
        # Header: 4-byte total size, 2-byte flags (0x0002), null-terminated label,
        # null-terminated org path, 2-byte flags, 2-byte unknown, 4-byte temp path len,
        # null-terminated temp path, 4-byte data size, raw data.
        pos = 6
        label_end = stream_bytes.find(b"\x00", pos)
        if label_end == -1:
            return None
        label = stream_bytes[pos:label_end].decode("utf-8", errors="replace")
        pos = label_end + 1

        path_end = stream_bytes.find(b"\x00", pos)
        if path_end == -1:
            return None
        pos = path_end + 1

        # Skip 4 bytes (flags/type) + 4-byte temp path length
        if pos + 8 > len(stream_bytes):
            return None
        temp_len = struct.unpack_from("<I", stream_bytes, pos + 4)[0]
        pos += 8 + temp_len

        if pos + 4 > len(stream_bytes):
            return None
        data_len = struct.unpack_from("<I", stream_bytes, pos)[0]
        pos += 4

        if data_len <= 0 or pos + data_len > len(stream_bytes):
            return None
        return _safe_filename(label), stream_bytes[pos : pos + data_len]
    except Exception:
        return None


def extract_zip_archive(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
    max_total_bytes: int = MAX_ARCHIVE_UNCOMPRESSED_BYTES,
) -> tuple[list[tuple[Path, str]], list[str]]:
    """Safely unpack a .zip archive into staging_dir with zip-slip and size guards."""
    extracted: list[tuple[Path, str]] = []
    limitations: list[str] = []

    try:
        if not zipfile.is_zipfile(file_path):
            limitations.append(f"Archive {source_label} is not a valid ZIP file.")
            return extracted, limitations

        out_root = (staging_dir / f"{file_path.stem}_zip").resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        total_bytes = 0

        with zipfile.ZipFile(file_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.flag_bits & 0x1:
                    limitations.append(
                        f"Member '{info.filename}' inside {source_label} is password-protected and skipped."
                    )
                    continue

                total_bytes += info.file_size
                if total_bytes > max_total_bytes:
                    limitations.append(
                        f"Archive {source_label} exceeded uncompressed size limit "
                        f"({max_total_bytes // (1024 * 1024)} MB); remaining members skipped."
                    )
                    break

                # Normalize member path and prevent zip-slip traversal
                rel_parts = [p for p in Path(info.filename).parts if p not in {"", ".", "..", "/", "\\"}]
                if not rel_parts:
                    continue
                rel_path = Path(*rel_parts)
                target_path = (out_root / rel_path).resolve()
                if not str(target_path).startswith(str(out_root)):
                    limitations.append(
                        f"Skipped unsafe path '{info.filename}' inside archive {source_label}."
                    )
                    continue

                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_bytes(zf.read(info))
                extracted.append((target_path, f"{source_label} -> {rel_path.as_posix()}"))
    except Exception as exc:
        limitations.append(f"Failed to unpack ZIP archive {source_label}: {exc}")

    return extracted, limitations


def extract_ooxml_embeddings(
    file_path: Path,
    source_label: str,
    staging_dir: Path,
) -> tuple[list[tuple[Path, str]], list[str]]:
    """Extract embedded files from Office OOXML containers (xl/embeddings/, word/embeddings/)."""
    extracted: list[tuple[Path, str]] = []
    limitations: list[str] = []

    if not zipfile.is_zipfile(file_path):
        return extracted, limitations

    try:
        out_root = staging_dir / f"{file_path.stem}_embeddings"
        with zipfile.ZipFile(file_path, "r") as zf:
            embedding_entries = [
                info
                for info in zf.infolist()
                if not info.is_dir()
                and (
                    info.filename.startswith("xl/embeddings/")
                    or info.filename.startswith("word/embeddings/")
                )
            ]
            if not embedding_entries:
                return extracted, limitations

            out_root.mkdir(parents=True, exist_ok=True)
            for idx, info in enumerate(embedding_entries, start=1):
                raw_bytes = zf.read(info)
                base_name = _safe_filename(info.filename)

                if base_name.lower().endswith(".bin"):
                    # Try unpacking Windows OLE10Native embedded package via olefile
                    unpacked = False
                    try:
                        import io
                        import olefile

                        if olefile.isOleFile(io.BytesIO(raw_bytes)):
                            with olefile.OleFileIO(io.BytesIO(raw_bytes)) as ole:
                                if ole.exists("\x01Ole10Native"):
                                    stream = ole.openstream("\x01Ole10Native").read()
                                    parsed = _parse_ole10_native(stream)
                                    if parsed:
                                        orig_name, payload = parsed
                                        out_path = out_root / f"{idx}_{orig_name}"
                                        out_path.write_bytes(payload)
                                        extracted.append(
                                            (out_path, f"{source_label} -> {orig_name}")
                                        )
                                        unpacked = True
                    except Exception:
                        unpacked = False

                    if not unpacked:
                        limitations.append(
                            f"Embedded OLE object '{base_name}' inside {source_label} could not be "
                            "unpacked automatically; inspect manually in Office."
                        )
                else:
                    out_path = out_root / f"{idx}_{base_name}"
                    out_path.write_bytes(raw_bytes)
                    extracted.append((out_path, f"{source_label} -> {base_name}"))
    except Exception as exc:
        limitations.append(f"Failed to inspect embedded objects in {source_label}: {exc}")

    return extracted, limitations
