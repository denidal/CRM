"""Stage form uploads so validation errors do not wipe selected files."""

from __future__ import annotations

import json
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from starlette.datastructures import Headers

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DRAFT_ROOT = PROJECT_ROOT / "uploads" / "drafts"


def ensure_draft_id(raw: str | None) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(raw or ""))
    return cleaned or uuid.uuid4().hex


def _draft_dir(draft_id: str) -> Path:
    return DRAFT_ROOT / ensure_draft_id(draft_id)


def stage_files(draft_id: str, files: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Persist uploaded bytes and return field -> original filename."""
    folder = _draft_dir(draft_id)
    folder.mkdir(parents=True, exist_ok=True)
    staged: dict[str, str] = {}
    meta: dict[str, dict[str, str]] = {}
    for field, item in (files or {}).items():
        content = item.get("content") or b""
        filename = Path(str(item.get("filename") or f"{field}.bin")).name
        if not content or not filename:
            continue
        safe_field = re.sub(r"[^a-zA-Z0-9_-]", "_", field) or "file"
        stored = folder / f"{safe_field}__{filename}"
        stored.write_bytes(content)
        staged[field] = filename
        meta[field] = {
            "filename": filename,
            "stored": stored.name,
            "content_type": str(item.get("content_type") or ""),
        }
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return staged


def load_staged_files(draft_id: str | None) -> dict[str, dict[str, Any]]:
    if not draft_id:
        return {}
    folder = _draft_dir(draft_id)
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        return {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    loaded: dict[str, dict[str, Any]] = {}
    for field, item in (meta or {}).items():
        stored = folder / str(item.get("stored") or "")
        if not stored.is_file():
            continue
        loaded[field] = {
            "filename": item.get("filename") or stored.name,
            "content": stored.read_bytes(),
            "content_type": item.get("content_type") or None,
        }
    return loaded


def merge_uploads(
    uploaded: dict[str, dict[str, Any]] | None,
    staged: dict[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    merged = dict(staged or {})
    for field, item in (uploaded or {}).items():
        if item and item.get("content"):
            merged[field] = item
    return merged


def staged_filenames(draft_id: str | None) -> dict[str, str]:
    return {field: str(item.get("filename") or "") for field, item in load_staged_files(draft_id).items()}


def clear_draft(draft_id: str | None) -> None:
    if not draft_id:
        return
    folder = _draft_dir(draft_id)
    if not folder.exists():
        return
    for path in folder.iterdir():
        if path.is_file():
            path.unlink()
    try:
        folder.rmdir()
    except OSError:
        pass


def staged_as_upload(item: dict[str, Any] | None) -> UploadFile | None:
    if not item or not item.get("content"):
        return None
    filename = str(item.get("filename") or "upload.bin")
    content_type = str(item.get("content_type") or "application/octet-stream")
    return UploadFile(
        file=BytesIO(item["content"]),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )
