"""Script to load all 94 supply chain CSV tables into NeonDB database 'supply_chain_management'."""

import csv
import io
import os
import sys
import time
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

# Add repo root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings


def psql_insert_copy(table, conn, keys, data_iter):
    """Fast batch loader using PostgreSQL COPY FROM STDIN."""
    dbapi_conn = conn.connection
    with dbapi_conn.cursor() as cur:
        s_buf = io.StringIO()
        writer = csv.writer(s_buf, quoting=csv.QUOTE_MINIMAL)
        writer.writerows(data_iter)
        s_buf.seek(0)
        columns = ", ".join(f'"{k}"' for k in keys)
        table_name = f'"{table.name}"'
        sql = f'COPY {table_name} ({columns}) FROM STDIN WITH (FORMAT CSV, NULL "")'
        with cur.copy(sql) as copy:
            copy.write(s_buf.read())


def main():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    db_name = "supply_chain_management"
    url = f"postgresql+psycopg://neondb_owner:npg_0dl7KytrDCgL@{host_part}/{db_name}?sslmode=require"
    
    print(f"Connecting to database '{db_name}'...")
    engine = create_engine(url, pool_pre_ping=True)
    
    csv_dir = Path("cache/supply_chain_data/supply_chain_agent_data_v1_2_1")
    if not csv_dir.exists():
        csv_dir = Path("cache/supply_chain_data")
        
    csv_files = sorted(list(csv_dir.glob("*.csv")))
    print(f"Found {len(csv_files)} CSV files in {csv_dir}")
    
    if not csv_files:
        print("ERROR: No CSV files found!")
        return
        
    total_start = time.time()
    results = []
    
    for idx, csv_path in enumerate(csv_files, start=1):
        table_name = csv_path.stem
        file_size_kb = csv_path.stat().st_size / 1024
        t0 = time.time()
        
        try:
            df = pd.read_csv(csv_path, low_memory=False, keep_default_na=True)
            row_count = len(df)
            
            # Clean column names (strip whitespace)
            df.columns = [c.strip() for c in df.columns]
            
            # If empty (0 rows), create empty table structure
            if row_count == 0:
                df.to_sql(table_name, engine, if_exists="replace", index=False)
            else:
                # Use fast COPY method
                df.to_sql(table_name, engine, if_exists="replace", index=False, method=psql_insert_copy)
                
            elapsed = time.time() - t0
            print(f"[{idx:02d}/{len(csv_files)}] {table_name:<32} {row_count:>7} rows ({file_size_kb:>7.1f} KB) in {elapsed:5.2f}s")
            results.append((table_name, row_count, "OK", elapsed))
            
        except Exception as e:
            elapsed = time.time() - t0
            print(f"[{idx:02d}/{len(csv_files)}] {table_name:<32} ERROR: {str(e)[:80]}")
            # Try fallback to standard chunked to_sql
            try:
                print(f"   Retrying {table_name} with standard to_sql...")
                df = pd.read_csv(csv_path, low_memory=False)
                df.columns = [c.strip() for c in df.columns]
                df.to_sql(table_name, engine, if_exists="replace", index=False, chunksize=1000)
                elapsed = time.time() - t0
                print(f"   Fallback succeeded for {table_name}: {len(df)} rows in {elapsed:5.2f}s")
                results.append((table_name, len(df), "OK (fallback)", elapsed))
            except Exception as inner_e:
                print(f"   Fallback also failed: {inner_e}")
                results.append((table_name, 0, f"FAILED: {inner_e}", elapsed))

    total_time = time.time() - total_start
    total_rows = sum(r[1] for r in results if "OK" in r[2])
    success_count = sum(1 for r in results if "OK" in r[2])
    
    print("\n" + "=" * 60)
    print(f"SUMMARY: Loaded {success_count}/{len(csv_files)} tables, total {total_rows:,} rows in {total_time:.1f}s")
    print("=" * 60)
    
    # Verify directly via SQL query
    with engine.connect() as conn:
        res = conn.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';"))
        actual_tables = res.scalar()
        print(f"Verified tables in public schema of '{db_name}': {actual_tables}")


if __name__ == "__main__":
    main()
