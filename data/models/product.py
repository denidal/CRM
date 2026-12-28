from sqlalchemy import Column, Integer, String

from data.config.db import Base


class Product(Base):
    __tablename__ = "products"

    product_id = Column(Integer, primary_key=True, index=True)
    product_name = Column(String(255), nullable=False)
    billing_type = Column(String(50), nullable=False)
    speed_or_capacity_option = Column(String(255))
    table_reference = Column(String(50))
