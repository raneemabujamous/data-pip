from __future__ import annotations
import os
from decimal import Decimal
from datetime import datetime
from typing import Optional
from sqlalchemy import create_engine, select, inspect, text
from sqlalchemy.orm import Session
from dotenv import load_dotenv

load_dotenv()

def _build_url_from_env():
    host = os.getenv("PGHOST", "localhost")
    port = os.getenv("PGPORT", "5432")
    db   = os.getenv("PGDATABASE", "salesdb")
    usr  = os.getenv("PGUSER", "postgres")
    pwd  = os.getenv("PGPASSWORD", "postgres")
    return f"postgresql+psycopg2://{usr}:{pwd}@{host}:{port}/{db}"

DATABASE_URL = os.getenv("DATABASE_URL") or _build_url_from_env()
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# -----------------------------
# Import models from your pipeline
# -----------------------------
from simple_pipeline import (
    Base, DWBase,
    Customer, Product, ProductVariant, Order, OrderItem,
    DimDate, DimCustomer, DimProduct, FactSales,
    yyyymmdd
)

# -----------------------------
# Helpers
# -----------------------------
def _ensure_column_exists(table_name: str, column_name: str, column_type, default=None):
    inspector = inspect(engine)
    columns = [c["name"] for c in inspector.get_columns(table_name)]
    if column_name not in columns:
        with engine.connect() as conn:
            default_sql = f"DEFAULT {default}" if default is not None else ""
            sql = f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type} {default_sql};"
            conn.execute(text(sql))
            conn.commit()
            print(f"Added missing column: {table_name}.{column_name}")

def _d(x) -> Decimal:
    try:
        if x is None:
            return Decimal("0.00")
        if isinstance(x, Decimal):
            return x.quantize(Decimal("0.01"))
        return Decimal(str(x).strip()).quantize(Decimal("0.01"))
    except:
        return Decimal("0.00")

# -----------------------------
# Ensure DB schema matches models
# -----------------------------
def init_db():
    # Create missing tables
    Base.metadata.create_all(engine)
    DWBase.metadata.create_all(engine)
    # Ensure critical columns exist
    _ensure_column_exists("order_items", "unit_price", "numeric(12,2)", default=0)
    _ensure_column_exists("orders", "total", "numeric(12,2)", default=0)
    _ensure_column_exists("products", "price", "numeric(12,2)", default=0)

def sync_dw():
    with Session(engine) as db:
        # ---- DimDate ----
        dates = [r[0] for r in db.execute(select(Order.order_datetime)).all() if r[0]]
        seen = set()
        for dt in dates:
            key = yyyymmdd(dt)
            if key in seen: continue
            seen.add(key)
            d = dt.date()
            db.merge(DimDate(date_key=key, date=d, year=d.year, month=d.month, day=d.day, iso_week=d.isocalendar()[1]))

        # ---- DimCustomer ----
        for cid, name, email in db.execute(select(Customer.id, Customer.name, Customer.email)).all():
            db.merge(DimCustomer(customer_id=cid, name=name, email=email))

        # ---- DimProduct ----
        for pid, sku, name in db.execute(select(Product.id, Product.sku, Product.name)).all():
            db.merge(DimProduct(product_id=pid, sku=sku, name=name))

        # ---- FactSales (using Product.price) ----
        existing = set(x[0] for x in db.execute(select(FactSales.order_item_id)).all())
        rows = db.execute(
            select(
                OrderItem.id,
                OrderItem.order_id,
                Order.customer_id,
                Order.order_datetime,
                OrderItem.product_variant_id,
                OrderItem.quantity,
                Order.currency,
                Product.price
            )
            .join(ProductVariant, ProductVariant.product_variant_id == OrderItem.product_variant_id)
            .join(Product, Product.id == ProductVariant.product_id)
            .join(Order, OrderItem.order_id == Order.id)
        ).all()

        for oi_id, order_id, customer_id, odt, variant_id, qty, currency, product_price in rows:
            if oi_id in existing or odt is None:
                continue
            dk = yyyymmdd(odt)
            unit = _d(product_price)
            total = unit * qty
            db.add(FactSales(
                order_id=order_id,
                order_item_id=oi_id,
                date_key=dk,
                customer_id=customer_id,
                product_variant_id=variant_id,
                quantity=qty,
                unit_price=unit,
                total=total,
                currency=currency
            ))

        db.commit()
    print("DW sync completed successfully.")

# -----------------------------
# Run
# -----------------------------
if __name__ == "__main__":
    init_db()
    sync_dw()
