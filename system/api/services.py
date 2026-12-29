from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from data.config.db import get_db
from system.services.abone_service import AboneService
from system.services.service_sale_service import ServiceSaleService

router = APIRouter()


class AddServiceBody(BaseModel):
    customer_id: int
    service_type: str
    fiyat: Optional[float] = None
    tutar: Optional[float] = None
    para_birimi: str = "TL"
    internet_hiz: Optional[str] = None
    paket_adi: Optional[str] = None
    sozlesme_suresi: Optional[str] = None
    sozlesme_tarihi: Optional[str] = None
    sozlesme_baslangic_tarihi: Optional[str] = None
    sozlesme_no: Optional[str] = None
    siparis_formu_no: Optional[str] = None
    pop_id: Optional[int] = None
    radius_username: Optional[str] = None
    hat_no: Optional[str] = None
    tedarikci_devre_no: Optional[str] = None
    ip_source: Optional[str] = None
    ip_pool_id: Optional[int] = None
    hizmet_tipi: Optional[str] = None


class AttachBody(BaseModel):
    pop_id: Optional[int] = None
    radius_username: Optional[str] = None


class AboneBody(BaseModel):
    customer_id: int
    hizmet_tipi: str
    paket: str
    fiyat: float
    para_birimi: str = "TL"
    hat_no: Optional[str] = None
    abone_baslangic: Optional[str] = None
    pop_id: Optional[int] = Field(
        default=None, description="Opsiyonel — zorunlu değil"
    )
    radius_username: Optional[str] = Field(
        default=None, description="Opsiyonel — zorunlu değil"
    )
    skip_validation: bool = False
    service_type: str = "internet"


def _sale_dict(s) -> dict[str, Any]:
    return {
        "id": s.id,
        "customer_id": s.customer_id,
        "service_type": s.service_type,
        "status": s.status,
        "pop_id": s.pop_id,
        "pop_kodu": s.pop_kodu,
        "radius_username": s.radius_username,
        "hat_no": s.hat_no,
        "tedarikci_devre_no": getattr(s, "tedarikci_devre_no", None),
        "paket_adi": s.paket_adi,
        "internet_hiz": s.internet_hiz,
        "fiyat": float(s.fiyat) if s.fiyat is not None else None,
        "para_birimi": s.para_birimi,
        "sozlesme_no": s.sozlesme_no,
        "siparis_formu_no": getattr(s, "siparis_formu_no", None),
        "ip_source": getattr(s, "ip_source", None),
        "hizmet_tipi": s.hizmet_tipi,
    }


@router.post("/services")
def add_service(body: AddServiceBody, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_customer_access, session_user

    assert_customer_access(db, session_user(request), body.customer_id)
    try:
        sale = ServiceSaleService(db).add_service(body.customer_id, body.model_dump())
        return {"success": True, "message": "Hizmet eklendi", "service": _sale_dict(sale)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.patch("/services/{service_id}")
def update_service(service_id: int, body: AddServiceBody, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_service_edit, session_user

    svc = ServiceSaleService(db)
    assert_service_edit(db, session_user(request), svc.get(service_id))
    try:
        sale = svc.update_service(service_id, body.model_dump(exclude_unset=True))
        return {"success": True, "service": _sale_dict(sale)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/services/{service_id}/attach")
def attach_tech(service_id: int, body: AttachBody, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_service_edit, session_user

    svc = ServiceSaleService(db)
    assert_service_edit(db, session_user(request), svc.get(service_id))
    try:
        fields = body.model_dump(exclude_unset=True)
        if "pop_id" in fields:
            svc.attach_pop(service_id, body.pop_id)
        if "radius_username" in fields:
            svc.attach_radius(service_id, body.radius_username)
        sale = svc.get(service_id)
        if not sale:
            raise ValueError("Hizmet bulunamadı")
        return {"success": True, "service": _sale_dict(sale)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/services/{service_id}/claim")
def claim_service(service_id: int, request: Request, db: Session = Depends(get_db)):
    from system.auth.rbac import claim_kurulum_service, session_user

    sale = claim_kurulum_service(db, session_user(request), service_id)
    return {"success": True, "service": _sale_dict(sale)}


@router.post("/services/{service_id}/assign")
def assign_service(service_id: int, request: Request, teknik_user_id: int, db: Session = Depends(get_db)):
    from system.auth.rbac import assign_kurulum_service, session_user

    sale = assign_kurulum_service(db, session_user(request), service_id, teknik_user_id)
    return {"success": True, "service": _sale_dict(sale)}


@router.delete("/services/{service_id}")
def remove_service(service_id: int, request: Request, hard: bool = False, db: Session = Depends(get_db)):
    from system.auth.rbac import assert_service_access, is_admin, session_user

    user = session_user(request)
    if not is_admin(user):
        raise HTTPException(403, "Servis silme yalnızca yönetici içindir.")
    assert_service_access(db, user, ServiceSaleService(db).get(service_id))
    ok = ServiceSaleService(db).remove(service_id, hard=hard)
    if not ok:
        raise HTTPException(404, "Hizmet bulunamadı")
    return {"success": True, "message": "Hizmet kaldırıldı"}


@router.post("/abone")
def create_abone(body: AboneBody, db: Session = Depends(get_db)):
    """Create abone + service_sale. POP is optional (not required)."""
    try:
        result = AboneService(db).create_abone(body.model_dump())
        return {
            "success": True,
            "hat_no": result["hat_no"],
            "pop_attached": result["pop_attached"],
            "radius_attached": result["radius_attached"],
            "service": _sale_dict(result["service_sale"]),
            "abone_id": result["abone"].id,
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
