import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def main():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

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
