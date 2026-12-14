"""Verify least-privilege database role order_intake_service."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from src.config import get_settings

def verify_role():
    settings = get_settings()
    
    # Connect using configured DATABASE_URL (must be order_intake_service)
    print("1. Connecting to NeonDB as configured service role...")
    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user;")
            user = cur.fetchone()[0]
            print(f"   [SUCCESS] Connected as: {user}")
            assert user == "order_intake_service", f"Expected order_intake_service, got {user}"

            # Test SELECT
            cur.execute("SELECT count(*) FROM customer_orders;")
            count = cur.fetchone()[0]
            print(f"   [SUCCESS] SELECT permission verified. Customer orders count: {count}")

            # Test DELETE (must fail)
            try:
                cur.execute("DELETE FROM customer_orders;")
                conn.commit()
                print("   [CRITICAL FAILURE] DELETE unexpectedly succeeded!")
                raise AssertionError("Least privilege violated: DELETE succeeded")
            except psycopg.Error as e:
                conn.rollback()
                print(f"   [SUCCESS] PROOF OF LEAST PRIVILEGE - DELETE blocked: {e}")

            # Test DROP TABLE (must fail)
            try:
                cur.execute("DROP TABLE customer_orders CASCADE;")
                conn.commit()
                print("   [CRITICAL FAILURE] DROP TABLE unexpectedly succeeded!")
                raise AssertionError("Least privilege violated: DROP succeeded")
            except psycopg.Error as e:
                conn.rollback()
                print(f"   [SUCCESS] PROOF OF LEAST PRIVILEGE - DROP TABLE blocked: {e}")

    print("\nLEAST PRIVILEGE ROLE VERIFICATION COMPLETED SUCCESSFULLY!")

if __name__ == "__main__":
    verify_role()
