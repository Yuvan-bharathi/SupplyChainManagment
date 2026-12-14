import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def run_migration():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    migration_sql = Path("migrations/010_inventory_agent.sql").read_text(encoding="utf-8")

    print("Connecting as neondb_owner to apply migrations/010_inventory_agent.sql...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(migration_sql)
    print("Migration 010_inventory_agent.sql applied successfully!")

if __name__ == "__main__":
    run_migration()
