"""Reset DB tables via owner role, purge test inbox, and dispatch the 28 test emails."""

import imaplib
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from src.platform.admin_db import admin_database_url
from src.config import get_settings
from scripts.send_test_emails import send_all_test_emails

settings = get_settings()

host_part = settings.database_url.split("@")[1]
owner_url = os.getenv("OWNER_DATABASE_URL") or admin_database_url(None)

print("1. Truncating NeonDB tables via owner connection...")
with psycopg.connect(owner_url) as conn:
    with conn.cursor() as cur:
        cur.execute("TRUNCATE enquiries, order_items, orders, processed_emails CASCADE;")
    conn.commit()
print("NeonDB tables truncated successfully (including enquiries).")

print("2. Purging INBOX...")
client = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
client.login(settings.imap_user, settings.imap_password)
client.select("INBOX")
status, data = client.search(None, "ALL")
if data and data[0]:
    for num in data[0].split():
        client.store(num, "+FLAGS", "\\Deleted")
    client.expunge()
print("INBOX purged.")
client.close()
client.logout()

print("3. Dispatching all 28 test emails (12 original + 8 held-out + 8 enquiries)...")
send_all_test_emails()
print("All 28 test emails dispatched successfully.")
