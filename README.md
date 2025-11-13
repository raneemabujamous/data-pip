# Sales Service (Step 1) + Warehouse Pipeline (Step 4)

This repo includes:
- A **Sales Service** in Python with a local PostgreSQL DB
- A **CSV ingestion & cleaning** step (standardizes dates/currency, handles missing fields, removes duplicates, normalizes names)
- A **minimal star-schema warehouse** (dim_date, dim_customer, dim_product, fact_sales)
- A **single pipeline command** to run: Raw CSV → Cleaned → Operational Tables → Warehouse

## 1) Setup

### Prereqs
- Python 3.11+
- PostgreSQL running locally (or via Docker)
- A database (e.g., `salesdb`) created and accessible

### Install
```bash
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python3 simple_pipeline.py sample_data.csv
