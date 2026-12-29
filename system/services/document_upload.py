from __future__ import annotations

import re
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from data.models.customer import Customer
from data.models.customer_document import CustomerDocument

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPLOAD_ROOT = PROJECT_ROOT / "uploads"

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".eml", ".msg"}
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/x-pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",
    "binary/octet-stream",
    "image/jpeg",
    "image/pjpeg",
    "image/png",
    "image/jpg",
    "image/x-png",
    "message/rfc822",
    "application/vnd.ms-outlook",
    "text/plain",
}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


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


def _safe_extension(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Desteklenmeyen dosya türü ({ext or 'yok'}). PDF, Word, e-posta veya görsel (JPG, PNG) yükleyin."
        )
    return ext


def _customer_code(db: Session, customer_id: int) -> str:
    customer = db.get(Customer, customer_id)
    raw = (getattr(customer, "musteri_no", None) or f"IF{customer_id:04d}") if customer else f"C{customer_id}"
    code = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    return code or f"C{customer_id}"


def standard_document_name(
    db: Session,
    *,
    customer_id: int,
    doc_type: str,
    extension: str,
    service_sale_id: int | None = None,
    version: int = 1,
) -> str:
    code = _customer_code(db, customer_id)
    safe_type = re.sub(r"[^a-z0-9_]", "_", (doc_type or "doc").strip().lower()) or "doc"
    ext = extension if extension.startswith(".") else f".{extension}"
    ext = ext.lower()
    if service_sale_id is not None:
        stem = f"{code}_S{int(service_sale_id)}_{safe_type}"
    else:
        stem = f"{code}_{safe_type}"
    if version > 1:
        stem = f"{stem}_v{version}"
    return f"{stem}{ext}"


def _next_standard_name(
    db: Session,
    *,
    customer_id: int,
    doc_type: str,
    extension: str,
    service_sale_id: int | None,
    directory: Path,
) -> str:
    version = 1
    while True:
        name = standard_document_name(
            db,
            customer_id=customer_id,
            doc_type=doc_type,
            extension=extension,
            service_sale_id=service_sale_id,
            version=version,
        )
        if not (directory / name).exists():
            return name
        version += 1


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

    ext = _safe_extension(upload.filename)
    content_type = (upload.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_CONTENT_TYPES:
        raise ValueError("Geçersiz dosya içeriği. PDF, Word, e-posta veya görsel (JPG, PNG) yüklenebilir.")

    content = await upload.read()
    if not content:
        raise ValueError("Dosya boş veya okunamadı. Lütfen dosyayı yeniden seçin.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("Dosya 15 MB sınırını aşıyor.")

    normalized_scope = (scope or ("service" if service_sale_id else "customer")).strip().lower()
    base_dir = _resolve_target_dir(
        customer_id=customer_id,
        doc_type=doc_type,
        scope=normalized_scope,
        service_sale_id=service_sale_id,
        folder_override=folder_override,
    )
    base_dir.mkdir(parents=True, exist_ok=True)

    stored_name = _next_standard_name(
        db,
        customer_id=customer_id,
        doc_type=doc_type,
        extension=ext,
        service_sale_id=service_sale_id,
        directory=base_dir,
    )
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
        original_filename=stored_name,
        stored_path=stored_path,
        content_type=upload.content_type,
        file_size=len(content),
    )
    db.add(doc)
    db.flush()
    return doc


def display_document_name(db: Session, doc: CustomerDocument) -> str:
    stored = Path(doc.stored_path or "").name
    ext = Path(stored or doc.original_filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        ext = ".pdf"
    expected = standard_document_name(
        db,
        customer_id=doc.customer_id,
        doc_type=doc.doc_type,
        extension=ext,
        service_sale_id=doc.service_sale_id,
    )
    current = (doc.original_filename or "").strip()
    if current == expected or re.fullmatch(
        re.escape(expected[:-len(ext)]) + r"_v\d+" + re.escape(ext),
        current,
    ):
        return current
    if stored == expected or re.fullmatch(
        re.escape(expected[:-len(ext)]) + r"_v\d+" + re.escape(ext),
        stored,
    ):
        return stored
    return expected


def standardize_stored_document(db: Session, doc: CustomerDocument) -> CustomerDocument:
    path = Path(doc.stored_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.exists():
        return doc
    ext = path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return doc
    target_name = display_document_name(db, doc)
    if path.name == target_name and doc.original_filename == target_name:
        return doc
    target = path.with_name(target_name)
    if target.exists() and target.resolve() != path.resolve():
        target_name = _next_standard_name(
            db,
            customer_id=doc.customer_id,
            doc_type=doc.doc_type,
            extension=ext,
            service_sale_id=doc.service_sale_id,
            directory=path.parent,
        )
        target = path.with_name(target_name)
    if target.resolve() != path.resolve():
        path.rename(target)
    try:
        stored_path = str(target.resolve().relative_to(PROJECT_ROOT.resolve())).replace("\\", "/")
    except ValueError:
        stored_path = str(target).replace("\\", "/")
    doc.stored_path = stored_path
    doc.original_filename = target_name
    db.add(doc)
    db.commit()
    db.refresh(doc)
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