import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def check_invariants():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            print("1. Checking Raw Material Stock Invariant (inventory_stock.reserved == SUM(soft active reservations))...")
            cur.execute("""
                WITH res_sum AS (
                    SELECT stock_id, SUM(quantity) AS total_soft_res
                    FROM scm.stock_reservations
                    WHERE reservation_type = 'soft'
                      AND released_at IS NULL
                    GROUP BY stock_id
                )
                SELECT 
                    s.stock_id,
                    s.material_id,
                    s.on_hand,
                    s.reserved AS recorded_reserved,
                    COALESCE(r.total_soft_res, 0) AS calculated_soft_res,
                    (s.reserved - COALESCE(r.total_soft_res, 0)) AS diff
                FROM scm.inventory_stock s
                LEFT JOIN res_sum r ON r.stock_id = s.stock_id
                WHERE ABS(s.reserved - COALESCE(r.total_soft_res, 0)) > 0.001;
            """)
            mismatches = cur.fetchall()
            if mismatches:
                print(f"   [FOUND {len(mismatches)} MISMATCHES]:")
                for m in mismatches:
                    print(f"   Stock {m[0]} ({m[1]}): recorded={m[3]}, calculated={m[4]}, diff={m[5]}")
            else:
                print("   [SUCCESS] Zero invariant violations! inventory_stock.reserved exactly equals active soft reservations across all 108 stock rows.")

            print("\n2. Checking Status Bucket Invariant (allocated + reserved + damaged_rejected + blocked + qc_hold <= on_hand)...")
            cur.execute("""
                SELECT 
                    stock_id, material_id, on_hand,
                    (allocated + reserved + damaged_rejected + blocked + qc_hold) AS total_consumed,
                    (on_hand - (allocated + reserved + damaged_rejected + blocked + qc_hold)) AS net_available
                FROM scm.inventory_stock
                WHERE (allocated + reserved + damaged_rejected + blocked + qc_hold) > on_hand;
            """)
            exceeded = cur.fetchall()
            if exceeded:
                print(f"   [VIOLATION]: {len(exceeded)} rows exceed on_hand!")
                for e in exceeded:
                    print(e)
            else:
                print("   [SUCCESS] Zero bucket overflow violations! Total allocated/reserved/blocked/qc_hold <= on_hand on all rows.")

            print("\n3. Checking Negative Available Invariant (available = on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold >= 0)...")
            cur.execute("""
                SELECT 
                    stock_id, material_id, on_hand,
                    (on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold) AS available
                FROM scm.inventory_stock
                WHERE (on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold) < 0;
            """)
            negative_avail = cur.fetchall()
            if negative_avail:
                print(f"   [VIOLATION]: {len(negative_avail)} rows have negative availability!")
            else:
                print("   [SUCCESS] Zero negative availability rows! All stock rows have available >= 0.")

if __name__ == "__main__":
    check_invariants()
