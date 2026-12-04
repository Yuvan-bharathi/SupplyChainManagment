import sys
from pathlib import Path
from email.message import EmailMessage
import smtplib
import uuid
from datetime import datetime, timedelta
import time
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def run_test():
    settings = get_settings()
    po_num = f"PO-WATCH-{uuid.uuid4().hex[:6].upper()}"
    client = "Apollo Aerospace Components Ltd"
    product = "Titanium High-Pressure Flange 50mm"
    qty = 20
    price = 8500.0
    total = qty * price
    delivery_date = (datetime.now() + timedelta(days=15)).strftime("%Y-%m-%d")

    msg = EmailMessage()
    msg_id = f"<watch-{uuid.uuid4().hex[:10]}@apollocomponents.com>"
    msg["Message-ID"] = msg_id
    msg["Subject"] = f"Purchase Order {po_num} - {client}"
    msg["From"] = f"{client} <{settings.smtp_user}>"
    msg["To"] = settings.smtp_user
    msg["Date"] = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000")

    body = f"""Dear Sales Team,

Please process our Purchase Order as detailed below:

Purchase Order: {po_num}
Company: {client}
Customer Tax ID / GSTIN: GSTIN29APOLL1234F1Z9
Payment Terms: Net 30
Currency: INR

Order Line Items:
--------------------------------------------------------------------------------
Item: {product}
SKU: SKU-APO-501
Quantity: {qty}
Unit Price: Rs {price:,.2f}
Line Total: Rs {total:,.2f}
Expected Delivery Date: {delivery_date}
--------------------------------------------------------------------------------

Shipping Address:
Aerospace SEZ Park, Sector 4, Devanahalli, Bengaluru, Karnataka 560300

Authorized Signature,
Col. V. Ramanathan
Chief Procurement Officer, {client}
"""
    msg.set_content(body)

    print(f"1. Sending test email via SMTP ({settings.smtp_host}:{settings.smtp_port})...")
    print(f"   Subject: {msg['Subject']}")
    print(f"   Message-ID: {msg_id}")
    print(f"   PO Number: {po_num}")

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)

    print("   [SUCCESS] Test email dispatched to mailbox!")
    print("\n2. Waiting for background mail watcher daemon to poll, classify, and store order...")

    # Poll database to observe when the email is processed
    start_time = time.time()
    found = False
    order_record = None

    while time.time() - start_time < 90:
        with psycopg.connect(settings.database_url) as conn:
            with conn.cursor() as cur:
                # Check processed_emails
                cur.execute(
                    "SELECT id, message_id, classification, processed_at FROM processed_emails WHERE message_id = %s",
                    (msg_id,)
                )
                pe = cur.fetchone()
                if pe:
                    print(f"   [FOUND in processed_emails] ID={pe[0]}, classification={pe[2]}, processed_at={pe[3]}")
                    # Check customer_orders
                    cur.execute(
                        """
                        SELECT id, order_id, client_name, customer_po_no, total_amount, status, confidence
                        FROM customer_orders
                        WHERE email_message_id = %s
                        """,
                        (msg_id,)
                    )
                    order_record = cur.fetchone()
                    if order_record:
                        print(f"   [FOUND in customer_orders] ID={order_record[0]}, order_id={order_record[1]}, client={order_record[2]}, PO={order_record[3]}, total={order_record[4]}, status={order_record[5]}, confidence={order_record[6]}")
                        
                        # Check customer_order_items
                        cur.execute(
                            """
                            SELECT id, item_id, product, quantity, unit_price, line_total, expected_delivery_date
                            FROM customer_order_items
                            WHERE order_fk_id = %s
                            """,
                            (order_record[0],)
                        )
                        items = cur.fetchall()
                        print(f"   [FOUND in customer_order_items] Items count: {len(items)}")
                        for it in items:
                            print(f"     - Item: {it[1]} | {it[2]} | Qty={it[3]} | UnitPrice={it[4]} | Total={it[5]} | Date={it[6]}")
                        found = True
                        break
        time.sleep(5)
        elapsed = int(time.time() - start_time)
        print(f"   ... waiting for watcher ({elapsed}s elapsed)")

    if found:
        print("\n" + "=" * 70)
        print("MAIL WATCHER END-TO-END TEST PASSED!")
        print("=" * 70)
        print(f"Email arrived in Gmail Inbox")
        print(f"Mail watcher picked up email automatically within polling interval")
        print(f"Domo LLM parsed and extracted Purchase Order details")
        print(f"Order saved into customer_orders with order_id={order_record[1]} and status={order_record[5]}")
        print(f"Items saved into customer_order_items linked via order_fk_id={order_record[0]}")
        print("=" * 70)
    else:
        print("\n[TIMEOUT] Mail watcher did not pick up the email within 90s.")

if __name__ == "__main__":
    run_test()
