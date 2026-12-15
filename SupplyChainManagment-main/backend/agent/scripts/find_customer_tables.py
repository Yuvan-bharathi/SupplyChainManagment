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
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE '%customer%' ORDER BY table_name")
            print("Customer tables:")
            for r in cur.fetchall():
                print(" ", r[0])

if __name__ == "__main__":
    main()
