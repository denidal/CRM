import data.models
from sqlalchemy import text

from data.config.db import SessionLocal
from system.services.master_data_service import MasterDataService

with SessionLocal() as db:
    svc = MasterDataService(db)
    svc.ensure_schema()
    print("providers", [(p.code, p.name) for p in svc.list_providers()])
    cols = db.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='service_sales' AND column_name IN "
            "('ip_source','tedarikci_devre_no','p2p_circuit_type')"
        )
    ).all()
    print("sale cols", cols)
    addr = db.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='customer_addresses' AND column_name='lokasyon_kodu'"
        )
    ).all()
    print("addr", addr)
    tables = db.execute(
        text(
            "SELECT table_name FROM information_schema.tables WHERE table_name IN "
            "('account_managers','partners','providers','ip_pool','pops')"
        )
    ).all()
    print("tables", tables)
