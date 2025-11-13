from __future__ import annotations
import os, re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone, date
from typing import Optional, List

import pandas as pd
from dateutil import parser as dateparser
from sqlalchemy import (
    create_engine, select, Integer, String, Numeric, DateTime, Date,
    ForeignKey, BigInteger
)
from sqlalchemy.orm import declarative_base, mapped_column, Mapped, relationship, Session
from dotenv import load_dotenv

# -----------------------------
# Config / DB
# -----------------------------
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
# Operational (OLTP) schema
# -----------------------------
Base = declarative_base()

class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True)
    orders: Mapped[List["Order"]] = relationship(back_populates="customer")

class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)  # added price column
    variants: Mapped[List["ProductVariant"]] = relationship(back_populates="product")

class ProductVariant(Base):
    __tablename__ = "product_variants"
    product_variant_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    color: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    size: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    product: Mapped["Product"] = relationship(back_populates="variants")
    order_items: Mapped[List["OrderItem"]] = relationship(back_populates="variant")

class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False)
    order_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    total: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)

    customer: Mapped["Customer"] = relationship(back_populates="orders")
    items: Mapped[List["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")

class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    product_variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.product_variant_id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)

    order: Mapped["Order"] = relationship(back_populates="items")
    variant: Mapped["ProductVariant"] = relationship(back_populates="order_items")

# -----------------------------
# Warehouse (OLAP) schema
# -----------------------------
DWBase = declarative_base()

class DimDate(DWBase):
    __tablename__ = "dw_dim_date"
    date_key: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    iso_week: Mapped[int] = mapped_column(Integer, nullable=False)

class DimCustomer(DWBase):
    __tablename__ = "dw_dim_customer"
    customer_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True)

class DimProduct(DWBase):
    __tablename__ = "dw_dim_product"
    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

class FactSales(DWBase):
    __tablename__ = "dw_fact_sales"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    order_item_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    date_key: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    product_variant_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)

# -----------------------------
# Helpers
# -----------------------------
def _d(x) -> Decimal:
    try:
        if x is None or (isinstance(x, float) and pd.isna(x)):
            return Decimal("0.00")
        if isinstance(x, Decimal):
            return x.quantize(Decimal("0.01"))
        return Decimal(str(x).strip()).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, AttributeError):
        return Decimal("0.00")

def _parse_dt(x):
    if x is None or (isinstance(x, float) and pd.isna(x)): return None
    try: return dateparser.parse(str(x))
    except Exception: return None

def _utc(dt: Optional[datetime]) -> datetime:
    if dt is None: return datetime.now(timezone.utc)
    if isinstance(dt, pd.Timestamp): dt = dt.to_pydatetime()
    if dt.tzinfo is None: return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _clean_email(e: Optional[str]) -> Optional[str]:
    if e is None or (isinstance(e, float) and pd.isna(e)): return None
    if not isinstance(e, str): e = str(e)
    e = e.strip().lower()
    return e or None

def yyyymmdd(dt: datetime) -> int:
    d = dt.date()
    return d.year*10000 + d.month*100 + d.day

# -----------------------------
# Init DB
# -----------------------------
def init_all():
    Base.metadata.create_all(engine)
    DWBase.metadata.create_all(engine)

# -----------------------------
# Load CSV -> OLTP
# -----------------------------
def clean_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["customer_name"] = df.get("customer_name", pd.Series(["Unknown"]*len(df))).fillna("Unknown").astype(str).str.strip()
    df["customer_email"] = df.get("customer_email", pd.Series([None]*len(df))).apply(_clean_email)
    df["product_sku"] = df.get("product_sku", pd.Series([""]*len(df))).fillna("").astype(str).str.upper().str.strip()
    df["product_name"] = df.get("product_name", pd.Series(["Unknown"]*len(df))).fillna("Unknown").astype(str).str.strip()
    df["unit_price"] = pd.to_numeric(df.get("unit_price", pd.Series([0]*len(df))), errors="coerce").fillna(0).apply(_d)
    df["quantity"] = df.get("quantity", pd.Series([1]*len(df))).fillna(1).astype(int).clip(lower=1)
    df["currency"] = df.get("currency", pd.Series(["USD"]*len(df))).fillna("USD")
    df["order_datetime"] = df.get("order_date", pd.Series([None]*len(df))).apply(_parse_dt)
    return df

def load_operational(df: pd.DataFrame):
    with Session(engine) as db:
        for _, g in df.groupby(["customer_email","order_datetime"]):
            r0 = g.iloc[0]
            odt = _utc(r0["order_datetime"])
            email = _clean_email(r0.get("customer_email"))
            cust = db.execute(select(Customer).where(Customer.email==email)).scalar_one_or_none() if email else None
            if not cust:
                cust = Customer(name=r0["customer_name"], email=email)
                db.add(cust); db.flush()

            order = Order(customer_id=cust.id, order_datetime=odt, currency=r0["currency"])
            db.add(order); db.flush()

            total = Decimal("0.00")
            for _, r in g.iterrows():
                p = db.execute(select(Product).where(Product.sku==r["product_sku"])).scalar_one_or_none()
                if not p:
                    p = Product(sku=r["product_sku"], name=r["product_name"],price=_d(r["unit_price"])) 
                    db.add(p); db.flush()

                # For simplicity, auto-create a default variant if not exists
                variant = db.execute(select(ProductVariant).where(ProductVariant.product_id==p.id)).scalar_one_or_none()
                if not variant:
                    variant = ProductVariant(product_id=p.id, color=None, size=None)
                    db.add(variant); db.flush()

                qty = int(r["quantity"])
                unit = _d(r["unit_price"])
                total += unit * qty

                db.add(OrderItem(order_id=order.id, product_variant_id=variant.product_variant_id,
                                 quantity=qty, unit_price=unit))
            order.total = total.quantize(Decimal("0.01"))
        db.commit()

# -----------------------------
# Build DW
# -----------------------------
def build_dw():
    Base.metadata.create_all(engine)
    DWBase.metadata.create_all(engine)
    with Session(engine) as db:
        # DimDate
        dates = [r[0] for r in db.execute(select(Order.order_datetime)).all() if r[0]]
        seen = set()
        for dt in dates:
            key = yyyymmdd(dt)
            if key in seen: continue
            seen.add(key)
            d = dt.date()
            db.merge(DimDate(date_key=key, date=d, year=d.year, month=d.month, day=d.day, iso_week=d.isocalendar()[1]))

        # DimCustomer
        for cid, name, email in db.execute(select(Customer.id, Customer.name, Customer.email)).all():
            db.merge(DimCustomer(customer_id=cid, name=name, email=email))

        # DimProduct
        for pid, sku, name in db.execute(select(Product.id, Product.sku, Product.name)).all():
            db.merge(DimProduct(product_id=pid, sku=sku, name=name))

        # FactSales
        existing = set(x[0] for x in db.execute(select(FactSales.order_item_id)).all())
        rows = db.execute(
            select(OrderItem.id, OrderItem.order_id, Order.customer_id, Order.order_datetime,
                   OrderItem.product_variant_id, OrderItem.quantity, OrderItem.unit_price, Order.currency)
            .join(Order, OrderItem.order_id == Order.id)
        ).all()
        for oi_id, order_id, customer_id, odt, variant_id, qty, unit, currency in rows:
            if oi_id in existing or odt is None: continue
            dk = yyyymmdd(odt)
            db.add(FactSales(order_id=order_id, order_item_id=oi_id, date_key=dk,
                             customer_id=customer_id, product_variant_id=variant_id,
                             quantity=qty, unit_price=unit, total=unit*qty, currency=currency))
        db.commit()

# -----------------------------
# Orchestrator
# -----------------------------
def run_pipeline(csv_path: str):
    init_all()
    df = clean_csv(csv_path)
    load_operational(df)
    build_dw()
    print("Pipeline completed successfully.")

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python simple_pipeline.py sample_data.csv")
        raise SystemExit(1)
    run_pipeline(sys.argv[1])
