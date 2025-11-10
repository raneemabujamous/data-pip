from __future__ import annotations
import os, re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone, date
from typing import Optional, List

import pandas as pd
from dateutil import parser as dateparser
from sqlalchemy import (
    create_engine, select, Integer, String, Numeric, DateTime, Date,
    ForeignKey, CheckConstraint, UniqueConstraint, text, BigInteger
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
DEFAULT_TAX = Decimal(os.getenv("DEFAULT_TAX_RATE", "0.10"))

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

class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    external_order_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False)
    order_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")

    subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)
    total: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("subtotal >= 0"),
        CheckConstraint("tax_amount >= 0"),
        CheckConstraint("total >= 0"),
    )

    customer: Mapped["Customer"] = relationship(back_populates="orders")
    items: Mapped[List["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")

class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)

    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False, default=0)
    line_subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5,4), nullable=False) # 0.1000 = 10%
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)

    order: Mapped["Order"] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship()

# -----------------------------
# Warehouse (OLAP) schema
# -----------------------------
DWBase = declarative_base()

class DimDate(DWBase):
    __tablename__ = "dw_dim_date"
    date_key: Mapped[int] = mapped_column(Integer, primary_key=True)  # yyyymmdd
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
    product_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)

    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    line_subtotal: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12,2), nullable=False)

    currency: Mapped[str] = mapped_column(String(8), nullable=False)

# -----------------------------
# Helpers
# -----------------------------
def _d(x) -> Decimal:
    if x is None: return Decimal("0.00")
    if isinstance(x, Decimal): return x.quantize(Decimal("0.01"))
    return Decimal(str(x)).quantize(Decimal("0.01"))

def _normalize_money(s) -> Decimal:
    if s is None or (isinstance(s, float) and pd.isna(s)): return Decimal("0.00")
    t = re.sub(r"[^\d,.\-]", "", str(s).strip().upper())
    # 1.234,56 -> 1234.56
    if t.count(",") == 1 and t.count(".") >= 1:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(",") > 1 and t.count(".") == 0:
        t = t.replace(",", "")
    elif t.count(",") == 1 and t.count(".") == 0:
        t = t.replace(",", ".")
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation:
        return Decimal("0.00")

def _normalize_tax(x) -> Decimal:
    if x is None or (isinstance(x, float) and pd.isna(x)): return DEFAULT_TAX
    s = str(x).strip().replace("%", "")
    try:
        v = Decimal(s)
        if v > 1: v = v / 100
        return v.quantize(Decimal("0.0001"))
    except Exception:
        return DEFAULT_TAX

def _parse_dt(x):
    if x is None or (isinstance(x, float) and pd.isna(x)): return None
    if isinstance(x, str) and x.strip().upper() == "NAT": return None
    try: return dateparser.parse(str(x))
    except Exception: return None

def _utc(dt: Optional[datetime]) -> datetime:
    if dt is None: return datetime.now(timezone.utc)
    # pandas type handling
    try:
        if dt is pd.NaT or (hasattr(pd, "isna") and pd.isna(dt)):
            return datetime.now(timezone.utc)
        if isinstance(dt, pd.Timestamp): dt = dt.to_pydatetime()
    except Exception: pass
    if dt.tzinfo is None: return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _clean_email(e: Optional[str]) -> Optional[str]:
    # Treat None/NaN as no email
    try:
        import pandas as pd  # already imported above
        if e is None or (isinstance(e, float) and pd.isna(e)):
            return None
    except Exception:
        if e is None:
            return None

    # Coerce to string if not already
    if not isinstance(e, str):
        e = str(e)

    e = e.strip().lower()
    return e or None

def yyyymmdd(dt: datetime) -> int:
    d = dt.date()
    return d.year * 10000 + d.month * 100 + d.day

# -----------------------------
# Create schema
# -----------------------------
def init_all():
    Base.metadata.create_all(engine)
    DWBase.metadata.create_all(engine)

# -----------------------------
# Load CSV -> OLTP
# -----------------------------
def clean_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    # standardize columns (optional aliases)
    rename = {
        "date":"order_date","orderid":"order_id","sku":"product_sku","name":"product_name",
        "price":"unit_price","qty":"quantity","tax":"tax_rate","email":"customer_email","customer":"customer_name"
    }
    df = df.rename(columns={c: rename.get(c.lower(), c) for c in df.columns})

    for col in ["order_id","order_date","customer_name","customer_email","product_sku","product_name",
                "unit_price","currency","quantity","tax_rate","discount"]:
        if col not in df.columns: df[col]=None

    # normalize
    df["customer_name"] = df["customer_name"].fillna("").astype(str).str.strip().replace("", "Unknown")
    df["customer_email"] = df["customer_email"].apply(_clean_email)
    df["product_sku"] = df["product_sku"].fillna("").astype(str).str.upper().str.strip()
    df["product_name"] = df["product_name"].fillna("").astype(str).str.strip()
    df["currency"] = df["currency"].fillna("").astype(str).str.upper().replace("", "USD")
    df["unit_price"] = df["unit_price"].apply(_normalize_money)
    df["discount"] = df["discount"].apply(_normalize_money) if "discount" in df.columns else Decimal("0.00")
    df["quantity"] = df["quantity"].fillna(1).astype(int).clip(lower=1)
    df["tax_rate"] = df["tax_rate"].apply(_normalize_tax) if "tax_rate" in df.columns else DEFAULT_TAX
    df["order_datetime"] = df["order_date"].apply(_parse_dt)

    # fill order_id if missing (stable hash)
    df["order_id"] = df["order_id"].fillna("").astype(str)
    mask = df["order_id"].eq("") | df["order_id"].str.lower().eq("nan")
    df.loc[mask, "order_id"] = (
        "AUTO-" + pd.util.hash_pandas_object(
            df[["customer_email","order_datetime"]].fillna("").astype(str), index=False
        ).astype(str)
    )

    # drop dups (same order + sku + price + qty)
    df = df.drop_duplicates(subset=["order_id","product_sku","unit_price","quantity"], keep="first")
    # essential rows only
    df = df[df["product_sku"].astype(bool) & df["product_name"].astype(bool)]
    return df

def load_operational(df: pd.DataFrame):
    with Session(engine) as db:
        for oid, g in df.groupby("order_id"):
            # skip if already imported
            exists = db.execute(select(Order).where(Order.external_order_id==str(oid))).scalar_one_or_none()
            if exists: continue

            r0 = g.iloc[0]
            # choose a usable dt from group (fallback to now)
            odt = None
            for candidate in [g["order_datetime"].iloc[-1], g["order_datetime"].iloc[0], r0.get("order_datetime")]:
                if candidate is not None and not (hasattr(pd, "isna") and pd.isna(candidate)) and str(candidate).upper()!="NAT":
                    odt = candidate; break
            odt = _utc(odt)

            # customer
            email = _clean_email(r0.get("customer_email"))
            if email:
                cust = db.execute(select(Customer).where(Customer.email==email)).scalar_one_or_none()
                if cust:
                    if cust.name != r0["customer_name"]: cust.name = r0["customer_name"]
                else:
                    cust = Customer(name=r0["customer_name"], email=email)
                    db.add(cust); db.flush()
            else:
                cust = Customer(name=r0["customer_name"], email=None)
                db.add(cust); db.flush()

            # order
            order = Order(
                external_order_id=str(oid),
                customer_id=cust.id,
                order_datetime=odt,
                currency=r0["currency"]
            )
            db.add(order); db.flush()

            subtotal = Decimal("0.00"); tax_total = Decimal("0.00")

            for _, r in g.iterrows():
                # product
                sku = r["product_sku"]
                p = db.execute(select(Product).where(Product.sku==sku)).scalar_one_or_none()
                if p:
                    if r["product_name"] and p.name != r["product_name"]:
                        p.name = r["product_name"]
                else:
                    p = Product(sku=sku, name=r["product_name"] or sku)
                    db.add(p); db.flush()

                qty = int(r["quantity"])
                unit = _d(r["unit_price"])
                disc = _d(r.get("discount", 0))
                tax_rate = Decimal(str(r.get("tax_rate", DEFAULT_TAX)))

                line_sub = (unit * qty) - disc
                if line_sub < 0: line_sub = Decimal("0.00")
                tax_amt = (line_sub * tax_rate).quantize(Decimal("0.01"))
                line_total = (line_sub + tax_amt).quantize(Decimal("0.01"))

                db.add(OrderItem(
                    order_id=order.id, product_id=p.id,
                    quantity=qty, unit_price=unit, discount=disc,
                    line_subtotal=line_sub.quantize(Decimal("0.01")),
                    tax_rate=tax_rate, tax_amount=tax_amt, line_total=line_total
                ))

                subtotal += line_sub; tax_total += tax_amt

            order.subtotal = subtotal.quantize(Decimal("0.01"))
            order.tax_amount = tax_total.quantize(Decimal("0.01"))
            order.total = (order.subtotal + order.tax_amount).quantize(Decimal("0.01"))

        db.commit()

# -----------------------------
# Build Warehouse
# -----------------------------
def build_dw():
    # ensure tables exist
    Base.metadata.create_all(engine)
    DWBase.metadata.create_all(engine)

    with Session(engine) as db:
        # DimDate
        dates = [r[0] for r in db.execute(select(Order.order_datetime)).all() if r[0]]
        seen = set()
        for dt in dates:
            d = dt.date()
            key = d.year*10000 + d.month*100 + d.day
            if key in seen: continue
            seen.add(key)
            db.merge(DimDate(
                date_key=key, date=d, year=d.year, month=d.month, day=d.day, iso_week=d.isocalendar().week
            ))

        # DimCustomer
        for cid, name, email in db.execute(select(Customer.id, Customer.name, Customer.email)).all():
            db.merge(DimCustomer(customer_id=cid, name=name, email=email))

        # DimProduct
        for pid, sku, name in db.execute(select(Product.id, Product.sku, Product.name)).all():
            db.merge(DimProduct(product_id=pid, sku=sku, name=name))

        db.commit()

        # FactSales (skip already loaded items)
        existing = set(x[0] for x in db.execute(text("SELECT order_item_id FROM dw_fact_sales")).all())
        rows = db.execute(
            select(
                OrderItem.id, OrderItem.order_id, Order.customer_id, Order.order_datetime, Order.currency,
                OrderItem.product_id, OrderItem.quantity, OrderItem.unit_price, OrderItem.discount,
                OrderItem.line_subtotal, OrderItem.tax_amount, OrderItem.line_total
            ).join(Order, OrderItem.order_id == Order.id)
        ).all()

        for (oi_id, order_id, customer_id, odt, currency, product_id, qty, unit, disc, sub, tax, total) in rows:
            if oi_id in existing or odt is None: continue
            dk = yyyymmdd(odt)
            db.add(FactSales(
                order_id=order_id, order_item_id=oi_id,
                date_key=dk, customer_id=customer_id, product_id=product_id,
                quantity=qty, unit_price=unit, discount=disc,
                line_subtotal=sub, tax_amount=tax, line_total=total,
                currency=currency
            ))
        db.commit()

# -----------------------------
# Orchestrator
# -----------------------------
def run_pipeline(csv_path: str):
    init_all()
    df = clean_csv(csv_path)
    load_operational(df)
    build_dw()
    print("Pipeline completed (simple).")

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python simple_pipeline.py sample_data.csv")
        raise SystemExit(1)
    run_pipeline(sys.argv[1])
