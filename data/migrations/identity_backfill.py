"""Backfill customer public IDs, Luhn circuit numbers, and catalog billing."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from data.models.customer import Customer
from data.models.service_sale import ServiceSale
from system.domain.circuit_number import luhn_is_valid, next_circuit_number
from system.domain.customer_public import new_customer_public_id
from system.domain.service_hierarchy import get_l1_rule


def backfill_identity(db: Session) -> None:
    customers = list(db.scalars(select(Customer)).all())
    used_public = {c.public_id for c in customers if c.public_id}
    for customer in customers:
        if customer.public_id:
            continue
        public_id = new_customer_public_id()
        while public_id in used_public:
            public_id = new_customer_public_id()
        customer.public_id = public_id
        used_public.add(public_id)
        db.add(customer)

    sales = list(db.scalars(select(ServiceSale).order_by(ServiceSale.id)).all())
    used_hat = {s.hat_no for s in sales if s.hat_no}
    for sale in sales:
        if not sale.hat_no or not luhn_is_valid(sale.hat_no):
            sale.hat_no = next_circuit_number(used_hat)
            used_hat.add(sale.hat_no)
        rule = get_l1_rule(sale.l1_servis_adi)
        if rule and rule.get("billing"):
            sale.billing_frequency = rule["billing"]
        db.add(sale)
    db.commit()
    _repair_pending_invoice_vat(db)
    from system.services.service_sale_service import ServiceSaleService

    ServiceSaleService(db).ensure_billing_invoices()


def _repair_pending_invoice_vat(db: Session) -> None:
    from decimal import Decimal

    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT i.id AS invoice_id, t.id AS item_id, t.quantity, t.unit_price, t.discount_rate
            FROM financial_invoices i
            JOIN financial_invoice_items t ON t.invoice_id = i.id
            WHERE i.status = 'PENDING' AND COALESCE(t.vat_rate, 0) = 0
            """
        )
    ).mappings().all()
    touched: set[int] = set()
    for row in rows:
        qty = Decimal(str(row["quantity"] or 1))
        unit = Decimal(str(row["unit_price"] or 0))
        disc = Decimal(str(row["discount_rate"] or 0))
        line = qty * unit * (Decimal("1") - disc / Decimal("100"))
        line = (line * Decimal("1.20")).quantize(Decimal("0.01"))
        db.execute(
            text(
                "UPDATE financial_invoice_items SET vat_rate = 20, total_price = :total WHERE id = :id"
            ),
            {"total": line, "id": row["item_id"]},
        )
        touched.add(int(row["invoice_id"]))
    for invoice_id in touched:
        total = db.execute(
            text("SELECT COALESCE(SUM(total_price), 0) FROM financial_invoice_items WHERE invoice_id = :id"),
            {"id": invoice_id},
        ).scalar()
        db.execute(
            text("UPDATE financial_invoices SET amount = :amount WHERE id = :id"),
            {"amount": total, "id": invoice_id},
        )
    if touched:
        db.commit()
