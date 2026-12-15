import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.platform.admin_db import admin_database_url
from src.config import get_settings

def run_migration():
    settings = get_settings()
    admin_url = admin_database_url()

    migration_sql = Path("migrations/010_inventory_agent.sql").read_text(encoding="utf-8")

    print("Connecting as neondb_owner to apply migrations/010_inventory_agent.sql...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(migration_sql)
    print("Migration 010_inventory_agent.sql applied successfully!")

if __name__ == "__main__":
    run_migration()
