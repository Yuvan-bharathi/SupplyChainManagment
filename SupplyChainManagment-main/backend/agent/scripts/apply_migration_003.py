import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from src.platform.admin_db import admin_database_url
from src.config import get_settings

s = get_settings()
host_part = s.database_url.split("@")[1]
owner_url = os.getenv("OWNER_DATABASE_URL") or admin_database_url(None)

with psycopg.connect(owner_url) as conn:
    with conn.cursor() as cur:
        cur.execute(open("migrations/003_enquiries.sql").read())
        conn.commit()
        print("Migration 003 executed successfully via owner connection.")
        cur.execute("""
            SELECT column_name, data_type, is_nullable 
            FROM information_schema.columns 
            WHERE table_name='enquiries' 
            ORDER BY ordinal_position
        """)
        rows = cur.fetchall()
        print("Columns in enquiries table:")
        for r in rows:
            print(f"  {r[0]:<25} {r[1]:<20} nullable={r[2]}")

        cur.execute("""
            SELECT conname, pg_get_constraintdef(oid) 
            FROM pg_constraint 
            WHERE conname = 'processed_emails_classification_check';
        """)
        chk = cur.fetchone()
        print(f"\nConstraint: {chk[0]} -> {chk[1]}")
