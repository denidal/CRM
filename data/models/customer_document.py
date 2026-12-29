from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from data.config.db import Base

if TYPE_CHECKING:
    from data.models.customer import Customer
    from data.models.service_sale import ServiceLocation, ServiceSale


REQUIRED_CUSTOMER_DOCS: list[tuple[str, str]] = [
    ("vergi_levhasi", "Vergi Levhası"),
    ("ticaret_sicil", "Ticari Sicil Gazetesi"),
    ("imza_beyannamesi", "İmza Beyannamesi"),
    ("yetkili_kimlik", "Kimlik Fotokopisi"),
]

SERVICE_DOC_TYPES: list[tuple[str, str]] = [
    ("siparis_formu", "Sipariş Formu"),
    ("servis_sozlesmesi", "Servis Sözleşmesi"),
    ("ek_sozlesme", "Ek Sözleşme"),
]

CUSTOMER_MASTER_DOC_TYPES: list[tuple[str, str]] = [
    ("msa", "MSA (Master Sözleşme)"),
    ("cerceve_sozlesmesi", "Çerçeve Sözleşmesi"),
    ("genel_sozlesme", "Genel Sözleşme"),
    ("gonderilen_sozlesme", "Gönderilen Sözleşme"),
]

MASTER_DOC_TYPE_KEYS: frozenset[str] = frozenset(
    {k for k, _ in CUSTOMER_MASTER_DOC_TYPES}
)
SERVICE_DOC_TYPE_KEYS: frozenset[str] = frozenset(
    {k for k, _ in SERVICE_DOC_TYPES}
)


class CustomerDocument(Base):
    __tablename__ = "customer_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_sale_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_sales.id", ondelete="CASCADE"), nullable=True, index=True
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="customer", index=True
    )  # "customer" | "service"
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    file_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    uploaded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.now(), nullable=True
    )

    customer: Mapped["Customer"] = relationship("Customer", back_populates="documents")
    service_sale: Mapped[Optional["ServiceSale"]] = relationship(
        "ServiceSale", back_populates="documents"
    )
    location: Mapped[Optional["ServiceLocation"]] = relationship("ServiceLocation")

    @property
    def is_master_contract(self) -> bool:
        return self.service_sale_id is None and self.doc_type in MASTER_DOC_TYPE_KEYS

    @property
    def is_order_form(self) -> bool:
        return self.doc_type == "siparis_formu"

    @property
    def is_service_contract(self) -> bool:
        return self.doc_type in {"servis_sozlesmesi", "ek_sozlesme"}