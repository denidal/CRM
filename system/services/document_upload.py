from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy.orm import Session

from data.models.customer_document import CustomerDocument

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",
}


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

    base_dir = (
        Path(folder_override)
        if folder_override
        else Path("uploads") / "customer" / str(customer_id)
    )
    base_dir.mkdir(parents=True, exist_ok=True)

    stored_name = f"{doc_type}_{uuid4().hex[:12]}{ext}"
    full_path = base_dir / stored_name
    full_path.write_bytes(content)

    doc = CustomerDocument(
        customer_id=customer_id,
        service_sale_id=service_sale_id,
        location_id=location_id,
        scope=scope,
        doc_type=doc_type,
        original_filename=Path(upload.filename).name,
        stored_path=str(full_path).replace("\\", "/"),
        content_type=upload.content_type,
        file_size=len(content),
    )
    db.add(doc)
    db.flush()
    return doc