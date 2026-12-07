from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from data.models.customer_document import CustomerDocument

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPLOAD_ROOT = PROJECT_ROOT / "uploads"

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",
}


def _resolve_target_dir(
    *,
    customer_id: int,
    doc_type: str,
    scope: str,
    service_sale_id: int | None,
    folder_override: str | None,
) -> Path:
    if folder_override:
        override_path = Path(folder_override)
        return override_path if override_path.is_absolute() else (PROJECT_ROOT / override_path)

    clean_scope = (scope or ("service" if service_sale_id else "customer")).strip().lower()
    safe_doc_type = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in (doc_type or "doc"))

    if clean_scope == "service" and service_sale_id is not None:
        return UPLOAD_ROOT / "customers" / str(customer_id) / "services" / str(service_sale_id) / safe_doc_type

    return UPLOAD_ROOT / "customers" / str(customer_id) / safe_doc_type


async def save_uploaded_document(
    db: Session,
    *,
    upload: UploadFile | None,
    customer_id: int,
    doc_type: str,
    scope: str = "customer",
    service_sale_id: int | None = None,
    location_id: int | None = None,
    folder_override: str | None = None,
) -> CustomerDocument | None:
    if not upload or not upload.filename:
        return None

    ext = Path(upload.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Desteklenmeyen dosya türü ({ext}). Sadece PDF veya Word (.doc, .docx) yükleyin."
        )
    if upload.content_type and upload.content_type.lower() not in ALLOWED_CONTENT_TYPES:
        raise ValueError("Geçersiz dosya içeriği. Sadece PDF veya Word dosyası yüklenebilir.")

    content = await upload.read()
    if not content:
        return None

    normalized_scope = (scope or ("service" if service_sale_id else "customer")).strip().lower()
    base_dir = _resolve_target_dir(
        customer_id=customer_id,
        doc_type=doc_type,
        scope=normalized_scope,
        service_sale_id=service_sale_id,
        folder_override=folder_override,
    )
    base_dir.mkdir(parents=True, exist_ok=True)

    stored_name = f"{doc_type}_{uuid4().hex[:12]}{ext}"
    full_path = base_dir / stored_name
    full_path.write_bytes(content)

    try:
        stored_path = str(full_path.resolve().relative_to(PROJECT_ROOT.resolve())).replace("\\", "/")
    except ValueError:
        stored_path = str(full_path).replace("\\", "/")

    doc = CustomerDocument(
        customer_id=customer_id,
        service_sale_id=service_sale_id,
        location_id=location_id,
        scope=normalized_scope,
        doc_type=doc_type,
        original_filename=Path(upload.filename).name,
        stored_path=stored_path,
        content_type=upload.content_type,
        file_size=len(content),
    )
    db.add(doc)
    db.flush()
    return doc


def list_customer_documents(db: Session, customer_id: int) -> list[CustomerDocument]:
    stmt = (
        select(CustomerDocument)
        .where(CustomerDocument.customer_id == customer_id)
        .order_by(CustomerDocument.uploaded_at.desc(), CustomerDocument.id.desc())
    )
    return list(db.execute(stmt).scalars().all())


def list_service_documents(
    db: Session,
    service_sale_id: int,
    *,
    customer_id: int | None = None,
) -> list[CustomerDocument]:
    stmt = select(CustomerDocument).where(CustomerDocument.service_sale_id == service_sale_id)
    if customer_id is not None:
        stmt = stmt.where(CustomerDocument.customer_id == customer_id)
    stmt = stmt.order_by(CustomerDocument.uploaded_at.desc(), CustomerDocument.id.desc())
    return list(db.execute(stmt).scalars().all())