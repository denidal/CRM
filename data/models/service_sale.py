"""ServiceSale — N commercial/technical services under one Customer."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from data.config.db import Base

if TYPE_CHECKING:
    from data.models.customer import Customer, CustomerDocument
    from data.models.pop import Pop


SERVICE_STATUSES: list[tuple[str, str]] = [
    ("teklif", "Teklif"),
    ("kurulum", "Kurulum"),
    ("handover", "Handover"),
    ("satis_onay", "Satış Onayı"),
    ("faturalama", "Faturalama"),
    ("iptal", "İptal"),
]

COMMITMENT_OPTIONS: list[tuple[str, str]] = [
    ("taahhutsuz", "Taahhütsüz (Tarife Fiyatı)"),
    ("12_ay", "12 Ay Taahhütlü"),
    ("24_ay", "24 Ay Taahhütlü"),
]


class ServiceLocation(Base):
    __tablename__ = "service_locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    address_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    lokasyon_kodu: Mapped[str] = mapped_column(String(30), unique=True, nullable=False, index=True)
    lokasyon_adi: Mapped[str] = mapped_column(String(255), nullable=False)
    il: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    ilce: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    acik_adres: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.now(), nullable=True
    )

    services: Mapped[list[ServiceSale]] = relationship(
        "ServiceSale",
        back_populates="location",
        foreign_keys="ServiceSale.location_id",
    )
    b_end_services: Mapped[list[ServiceSale]] = relationship(
        "ServiceSale",
        back_populates="b_location",
        foreign_keys="ServiceSale.b_location_id",
    )


class ServiceStatusLog(Base):
    __tablename__ = "service_status_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_sale_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("service_sales.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    new_status: Mapped[str] = mapped_column(String(50), nullable=False)
    changed_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    actor_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    actor_role: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    target_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target_user_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    action_kind: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    before_snapshot: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    after_snapshot: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, index=True
    )

    service_sale: Mapped[ServiceSale] = relationship("ServiceSale", back_populates="status_logs")


class ServiceSale(Base):
    __tablename__ = "service_sales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    location_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    b_location_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_locations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True
    )

    service_type: Mapped[str] = mapped_column(String(30), nullable=False)  # internet|hotspot|interfiber|p2p
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="teklif")

    # Related service linkage
    is_related_service: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false", index=True
    )
    related_service_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_sales.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Technical — optional, attached to the service
    pop_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("pops.id", ondelete="SET NULL"), nullable=True, index=True
    )
    radius_username: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    hat_no: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)

    # Network Parameters
    switch_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    vlan_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    port_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    ip_ownership: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    assigned_ip: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    ip_source: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    tedarikci_devre_no: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    p2p_circuit_type: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    # Commercial / contract snapshot
    l1_servis_adi: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    billing_frequency: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    servis_gosterim_adi: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    a_ucu: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    b_ucu: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    paket_adi: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    internet_hiz: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    taahhut_suresi: Mapped[Optional[str]] = mapped_column(
        String(30), nullable=True, default="taahhutsuz"
    )  # taahhutsuz | 12_ay | 24_ay
    catalog_price_key: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    fiyat: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2), nullable=True)
    para_birimi: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, default="TL")
    sozlesme_no: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    siparis_formu_no: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sozlesme_suresi: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    sozlesme_baslangic_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    sozlesme_bitis_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    tahmini_kurulum_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    teklif_giris_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    kurulum_baslangic_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    kurulum_tamamlanma_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    handover_kabul_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    faturalama_tarihi: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    commercial_change_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    commercial_stage: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    commercial_change_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    previous_fiyat: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2), nullable=True)
    previous_hiz: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    prorated_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(15, 2), nullable=True)
    billing_proration_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    iptal_nedeni: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    orijinal_sozlesme_no: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # BTK / ISS abone fields (optional at create)
    hizmet_tipi: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    abone_baslangic: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    abone_bitis: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    contract_durum: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, default="teklif"
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Legacy bridge
    legacy_table: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    legacy_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.now(), nullable=True
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=True
    )

    customer: Mapped[Customer] = relationship("Customer", back_populates="service_sales")
    location: Mapped[Optional[ServiceLocation]] = relationship(
        "ServiceLocation",
        back_populates="services",
        foreign_keys=[location_id],
    )
    b_location: Mapped[Optional[ServiceLocation]] = relationship(
        "ServiceLocation",
        back_populates="b_end_services",
        foreign_keys=[b_location_id],
    )
    related_service: Mapped[Optional[ServiceSale]] = relationship(
        "ServiceSale",
        remote_side=[id],
        foreign_keys=[related_service_id],
    )
    # Account Manager & Provider / Equipment
    acc_mnger: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    sales_channel: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    partner_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    account_manager_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    teknik_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    provider_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    equipment_ownership: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    pop: Mapped[Optional[Pop]] = relationship("Pop", back_populates="service_sales")
    status_logs: Mapped[list[ServiceStatusLog]] = relationship(
        "ServiceStatusLog",
        back_populates="service_sale",
        cascade="all, delete-orphan",
        order_by="ServiceStatusLog.changed_at.desc()",
    )
    documents: Mapped[list[CustomerDocument]] = relationship(
        "CustomerDocument",
        back_populates="service_sale",
        cascade="all, delete-orphan",
        order_by="CustomerDocument.uploaded_at.desc()",
    )

    @property
    def order_forms(self) -> list[CustomerDocument]:
        return [d for d in (self.documents or []) if d.doc_type == "siparis_formu"]

    @property
    def service_contracts(self) -> list[CustomerDocument]:
        return [
            d
            for d in (self.documents or [])
            if d.doc_type in {"servis_sozlesmesi", "ek_sozlesme"}
        ]

    def mark_related_with(self, prior_service: ServiceSale) -> None:
        """Mark both this service and the chosen prior service as related."""
        self.is_related_service = True
        prior_service.is_related_service = True
        if prior_service.id is not None:
            self.related_service_id = prior_service.id
        else:
            self.related_service = prior_service

    @property
    def pop_kodu(self) -> str | None:
        return self.pop.pop_kodu if self.pop else None

    @property
    def pop_adi(self) -> str | None:
        return self.pop.pop_adi if self.pop else None

    @property
    def lokasyon_kodu(self) -> str | None:
        return self.location.lokasyon_kodu if self.location else None

    @property
    def lokasyon_adi(self) -> str | None:
        return self.location.lokasyon_adi if self.location else None

    @property
    def b_lokasyon_kodu(self) -> str | None:
        return self.b_location.lokasyon_kodu if self.b_location else None

    @property
    def b_lokasyon_adi(self) -> str | None:
        return self.b_location.lokasyon_adi if self.b_location else None