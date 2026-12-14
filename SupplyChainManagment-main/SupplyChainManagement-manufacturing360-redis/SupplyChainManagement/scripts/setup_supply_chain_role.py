"""Configure colleague role (`supply_chain_user`) with full schema/table DDL & row CRUD on `supply_chain_management` only."""

import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings
from src.platform.admin_db import admin_database_url, secret_setting


def main() -> None:

    # The password lives only in the git-ignored .env (SUPPLY_CHAIN_USER_DATABASE_URL), never in code.
    colleague_url = secret_setting("SUPPLY_CHAIN_USER_DATABASE_URL")
    if not colleague_url:
        raise SystemExit(
            "Set SUPPLY_CHAIN_USER_DATABASE_URL=postgresql://supply_chain_user:<password>@<host>/supply_chain_management"
            "?sslmode=require in .env first (generate the password with: python -c \"import secrets; print(secrets.token_urlsafe(24))\")."
        )
    password = unquote(urlsplit(colleague_url).password or "")
    role_name = "supply_chain_user"
    co_owner_role = "supply_chain_admin"

    # 1. Connect to neondb to manage login role, co-ownership role, and DB-level CONNECT/CREATE isolation
    owner_url_neondb = admin_database_url("neondb")
    with psycopg.connect(owner_url_neondb, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (co_owner_role,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE ROLE {} WITH NOLOGIN;").format(sql.Identifier(co_owner_role)))
                print(f"Co-ownership role '{co_owner_role}' created.")

            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (role_name,))
            if not cur.fetchone():
                cur.execute(
                    sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {};").format(
                        sql.Identifier(role_name),
                        sql.Literal(password),
                    )
                )
                print(f"Role '{role_name}' created.")
            else:
                cur.execute(
                    sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {};").format(
                        sql.Identifier(role_name),
                        sql.Literal(password),
                    )
                )
                print(f"Role '{role_name}' password updated.")

            # Grant both neondb_owner (creator already holds ADMIN) and supply_chain_user inherited co-ownership
            cur.execute(
                sql.SQL("GRANT {} TO neondb_owner WITH INHERIT TRUE, SET TRUE;").format(
                    sql.Identifier(co_owner_role)
                )
            )
            cur.execute(
                sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE;").format(
                    sql.Identifier(co_owner_role),
                    sql.Identifier(role_name),
                )
            )

            # Keep neondb strictly isolated
            cur.execute("REVOKE CONNECT ON DATABASE neondb FROM PUBLIC;")
            cur.execute("GRANT CONNECT ON DATABASE neondb TO order_intake_service;")
            cur.execute("GRANT CONNECT ON DATABASE neondb TO neondb_owner;")
            cur.execute(sql.SQL("REVOKE ALL ON DATABASE neondb FROM {};").format(sql.Identifier(role_name)))
            cur.execute(sql.SQL("REVOKE ALL ON DATABASE neondb FROM {};").format(sql.Identifier(co_owner_role)))

            # Grant full DB privileges (CONNECT, CREATE schemas, TEMP) on supply_chain_management
            cur.execute(
                sql.SQL("GRANT ALL PRIVILEGES ON DATABASE supply_chain_management TO {};").format(
                    sql.Identifier(co_owner_role)
                )
            )
            cur.execute(
                sql.SQL("GRANT ALL PRIVILEGES ON DATABASE supply_chain_management TO {};").format(
                    sql.Identifier(role_name)
                )
            )
            print("Database privileges configured: full access on supply_chain_management, neondb blocked.")

    # 2. Connect to supply_chain_management to grant schema & table DDL + DML ownership/privileges
    owner_url_scm = admin_database_url()
    with psycopg.connect(owner_url_scm, autocommit=True) as conn:
        with conn.cursor() as cur:
            # Co-own scm (and public if permitted) + grant ALL on both schemas
            cur.execute(sql.SQL("ALTER SCHEMA scm OWNER TO {};").format(sql.Identifier(co_owner_role)))
            try:
                cur.execute(sql.SQL("ALTER SCHEMA public OWNER TO {};").format(sql.Identifier(co_owner_role)))
            except psycopg.Error as exc:
                print(f"[INFO] ALTER SCHEMA public owner skipped ({exc.sqlstate}); GRANT ALL applied instead.")

            for schema_name in ("public", "scm"):
                cur.execute(
                    sql.SQL("GRANT ALL PRIVILEGES ON SCHEMA {} TO {}, {};").format(
                        sql.Identifier(schema_name),
                        sql.Identifier(co_owner_role),
                        sql.Identifier(role_name),
                    )
                )
                cur.execute(
                    sql.SQL("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA {} TO {}, {};").format(
                        sql.Identifier(schema_name),
                        sql.Identifier(co_owner_role),
                        sql.Identifier(role_name),
                    )
                )
                cur.execute(
                    sql.SQL("GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA {} TO {}, {};").format(
                        sql.Identifier(schema_name),
                        sql.Identifier(co_owner_role),
                        sql.Identifier(role_name),
                    )
                )
                cur.execute(
                    sql.SQL("GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA {} TO {}, {};").format(
                        sql.Identifier(schema_name),
                        sql.Identifier(co_owner_role),
                        sql.Identifier(role_name),
                    )
                )

            # Transfer ownership of tables, partitioned tables, views, matviews, foreign tables & standalone sequences
            # in public & scm to supply_chain_admin (preserving neondb_owner SECURITY DEFINER function ownership).
            cur.execute(
                """
                SELECT n.nspname, c.relname, c.relkind
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname IN ('public', 'scm')
                  AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
                  AND pg_get_userbyid(c.relowner) <> %s
                ORDER BY
                    CASE c.relkind WHEN 'r' THEN 1 WHEN 'p' THEN 1 WHEN 'S' THEN 2 ELSE 3 END,
                    n.nspname, c.relname;
                """,
                (co_owner_role,),
            )
            rel_rows = cur.fetchall()
            transferred = 0
            for nsp, rel, kind in rel_rows:
                ident = sql.SQL("{}.{}").format(sql.Identifier(nsp), sql.Identifier(rel))
                if kind in ("r", "p"):
                    cur.execute(sql.SQL("ALTER TABLE {} OWNER TO {};").format(ident, sql.Identifier(co_owner_role)))
                elif kind in ("v", "m"):
                    stmt = "ALTER MATERIALIZED VIEW {} OWNER TO {};" if kind == "m" else "ALTER VIEW {} OWNER TO {};"
                    cur.execute(sql.SQL(stmt).format(ident, sql.Identifier(co_owner_role)))
                elif kind == "f":
                    cur.execute(sql.SQL("ALTER FOREIGN TABLE {} OWNER TO {};").format(ident, sql.Identifier(co_owner_role)))
                elif kind == "S":
                    # Sequences bound to a column are updated automatically when their table's owner changes; ignore notice/noop
                    cur.execute(sql.SQL("ALTER SEQUENCE {} OWNER TO {};").format(ident, sql.Identifier(co_owner_role)))
                transferred += 1
            print(f"Transferred ownership of {transferred} existing table/view/sequence objects to '{co_owner_role}'.")

            # Ensure future tables/sequences created by neondb_owner or supply_chain_admin stay accessible
            for creator in ("neondb_owner", co_owner_role):
                for schema_name in ("public", "scm"):
                    cur.execute(
                        sql.SQL(
                            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT ALL ON TABLES TO {}, {};"
                        ).format(
                            sql.Identifier(creator),
                            sql.Identifier(schema_name),
                            sql.Identifier(co_owner_role),
                            sql.Identifier(role_name),
                        )
                    )
                    cur.execute(
                        sql.SQL(
                            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT ALL ON SEQUENCES TO {}, {};"
                        ).format(
                            sql.Identifier(creator),
                            sql.Identifier(schema_name),
                            sql.Identifier(co_owner_role),
                            sql.Identifier(role_name),
                        )
                    )
            print("Schema-level & table-level DDL + DML CRUD permissions granted successfully.")


    # Also set default privileges as supply_chain_user so objects it creates are shared cleanly with co-owners
    with psycopg.connect(colleague_url, autocommit=True) as conn, conn.cursor() as cur:
        for schema_name in ("public", "scm"):
            cur.execute(
                sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT ALL ON TABLES TO {}, neondb_owner;").format(
                    sql.Identifier(schema_name),
                    sql.Identifier(co_owner_role),
                )
            )
            cur.execute(
                sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT ALL ON SEQUENCES TO {}, neondb_owner;").format(
                    sql.Identifier(schema_name),
                    sql.Identifier(co_owner_role),
                )
            )

    # 3. Rolled-back verification as supply_chain_user
    print("\n--- Testing verification ---")

    with psycopg.connect(colleague_url) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute("SELECT current_user, current_database();")
                print("1. Connection to supply_chain_management: SUCCESS ->", cur.fetchone())

                # Schema DDL: CREATE, ALTER, DROP schema
                cur.execute("CREATE SCHEMA temp_colleague_schema;")
                cur.execute("CREATE TABLE temp_colleague_schema.temp_tbl (id SERIAL PRIMARY KEY, label TEXT);")
                cur.execute("ALTER TABLE temp_colleague_schema.temp_tbl ADD COLUMN qty INT DEFAULT 0;")
                cur.execute("INSERT INTO temp_colleague_schema.temp_tbl (label, qty) VALUES ('a', 5);")
                cur.execute("TRUNCATE TABLE temp_colleague_schema.temp_tbl;")
                cur.execute("DROP TABLE temp_colleague_schema.temp_tbl;")
                cur.execute("DROP SCHEMA temp_colleague_schema;")
                print("2. Schema DDL (CREATE/DROP SCHEMA) + Table DDL (CREATE/ALTER/TRUNCATE/DROP TABLE): SUCCESS")

                # Existing table DDL (ALTER + ROLLBACK) inside rolled-back tx
                cur.execute("ALTER TABLE public.tenants ADD COLUMN IF NOT EXISTS _ddl_check_col TEXT;")
                cur.execute("ALTER TABLE scm.inventory_lots ADD COLUMN IF NOT EXISTS _ddl_check_col TEXT;")
                print("3. Existing table ALTER TABLE in public & scm: SUCCESS")

                # Row-level DML
                cur.execute("SELECT count(*) FROM customer_orders;")
                print("4. SELECT on customer_orders: SUCCESS -> count =", cur.fetchone()[0])

    # Test blocked connection to neondb (Should FAIL)
    blocked_url = urlunsplit(urlsplit(colleague_url)._replace(path="/neondb"))
    try:
        with psycopg.connect(blocked_url):
            print("5. Connection to neondb: UNEXPECTED SUCCESS (security violation!)")
    except (psycopg.errors.InsufficientPrivilege, psycopg.OperationalError) as exc:
        if "permission denied" not in str(exc).lower():
            raise
        print("5. Connection to neondb: EXPECTED FAILURE -> permission denied for database 'neondb'")

    # Test order_intake_service still connects to neondb
    with psycopg.connect(get_settings().database_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_user, current_database();")
        print("6. Existing order_intake_service connection: INTACT ->", cur.fetchone())


if __name__ == "__main__":
    main()
