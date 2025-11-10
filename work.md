
CSV → OLTP (clean & load)
clean_csv(path)


Read CSV using pandas.


Rename columns if people used aliases (e.g., date → order_date, sku → product_sku).


Fill missing columns with None to simplify later code.


Normalize fields:


customer name (trim; default “Unknown”)


email (None if blank/NaN)


SKU uppercase


currency uppercase (default USD)


money fields via _normalize_money


quantity → int ≥ 1


tax rate via _normalize_tax


order_datetime via _parse_dt




Generate order_id if missing using a stable hash of (customer_email, order_datetime).


Drop duplicates by (order_id, product_sku, unit_price, quantity).


Keep only essential rows (must have SKU and product name).


Returns a clean DataFrame ready to load.
load_operational(df)
For each group of rows with the same order_id:


Skip if already imported (we check orders.external_order_id).


Pick a valid order datetime from the group; normalize to UTC.


Customer:


Find by email if present (update name if necessary).


Else create with email=None.




Order:


Create an order row with the external id, customer, datetime, currency.




Items:


For each row:


Upsert/find Product by SKU (update name if changed).


Compute line math:
line_subtotal = unit_price * quantity - discount (min 0)
tax_amount    = line_subtotal * tax_rate
line_total    = line_subtotal + tax_amount



Insert OrderItem.




Roll up order totals:
subtotal = sum(line_subtotal)
tax_amount = sum(line tax_amount)
total = subtotal + tax_amount





Commit at the end.



Build the warehouse
build_dw()


Ensure both OLTP and DW tables exist.


DimDate: read all order_datetime values, derive one row per day (with yyyymmdd key, year, month, day, iso_week).


DimCustomer: copy id/name/email from OLTP customers.


DimProduct: copy id/sku/name from OLTP products.


FactSales:


Read order_items joined to orders.


Skip facts you already loaded (by order_item_id).


For each item, compute date_key, then insert a fact row with all measures and FKs to dims.




Now your analytics queries are quick and simple (group by dw_dim_date, dw_dim_product, etc.).

Orchestrator (how to run)
def run_pipeline(csv_path: str):
    init_all()                   # make sure tables exist
    df = clean_csv(csv_path)     # read + clean CSV
    load_operational(df)         # load into OLTP
    build_dw()                   # build OLAP
    print("Pipeline completed (simple).")

CLI entry:
if __name__ == "__main__":
    ...
    run_pipeline(sys.argv[1])

Run it like:
python simple_pipeline.py sample_data.csv


Why this structure?


OLTP schema is normalized and write-friendly (clean updates, integrity).


DW star schema is read/aggregate-friendly (fast group-bys, simple queries).


Helpers centralize tricky bits (money/date/tax normalization, tz handling, emails).


Everything lives in one file to keep this exercise small and easy to grok.



What to tweak next


Add columns? Edit the models and re-run.


Different duplicate rule? Change the subset in drop_duplicates.


Multiple currencies? Add an FX table and convert in build_dw.


Dashboards? Plug the DW into your favorite BI tool or a quick Flask/FastAPI route.


If you want, I can also draw a small ERD diagram for these tables or generate a few ready-made SQLs for a dashboard (revenue over time, AOV, top products).