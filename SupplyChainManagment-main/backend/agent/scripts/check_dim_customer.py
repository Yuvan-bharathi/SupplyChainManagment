import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.platform.admin_db import admin_database_url
from src.config import get_settings

def main():
    settings = get_settings()
    admin_url = admin_database_url()

    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'dim_customer'")
            print("dim_customer columns:")
            for c in cur.fetchall():
                print(" ", c)
            cur.execute("SELECT * FROM dim_customer LIMIT 5")
            print("dim_customer sample:")
            for r in cur.fetchall():
                print(" ", r)

if __name__ == "__main__":
    main()
