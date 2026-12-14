"""Interactive script to send a custom demo Purchase Order email to Ethereal."""

import argparse
from email.message import EmailMessage
import smtplib
import sys
import uuid
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def send_demo_email(client: str, po_number: str, product: str, qty: int, price: float, delivery_days: int = 14):
    settings = get_settings()
    delivery_date = (datetime.now() + timedelta(days=delivery_days)).strftime("%Y-%m-%d")
    total = qty * price

    msg = EmailMessage()
    msg["Message-ID"] = f"<demo-{uuid.uuid4().hex[:8]}@{client.lower().replace(' ', '')}.com>"
    msg["Subject"] = f"Purchase Order {po_number} from {client}"
    msg["From"] = f"procurement@{client.lower().replace(' ', '')}.com"
    msg["To"] = settings.smtp_user
    msg["Date"] = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000")

    body = f"""Dear Sales & Fulfillment Team,

Please find our Purchase Order details below:

Purchase Order: {po_number}
Customer / Company: {client}
Tax ID / GSTIN: GSTIN29ABCDE1234F1Z5
Payment Terms: Net 30
Currency: INR

Line Items:
----------------------------------------------------------------------
Item: {product}
Quantity: {qty}
Unit Price: Rs {price:,.2f}
Line Total: Rs {total:,.2f}
Expected Delivery Date: {delivery_date}
----------------------------------------------------------------------

Ship To:
Plot 108, Phase 2, Peenya Industrial Area, Bengaluru, Karnataka 560058

Authorized by:
Rajesh Sharma
Head of Procurement, {client}
"""
    msg.set_content(body)

    print(f"Connecting to Ethereal SMTP ({settings.smtp_host}:{settings.smtp_port})...")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)

    print("\n" + "=" * 70)
    print("DEMO EMAIL DISPATCHED SUCCESSFULLY!")
    print("=" * 70)
    print(f"To:               {settings.smtp_user}")
    print(f"Client:           {client}")
    print(f"PO Number:        {po_number}")
    print(f"Product:          {product}")
    print(f"Quantity:         {qty}")
    print(f"Unit Price:       Rs {price:,.2f}")
    print(f"Total Amount:     Rs {total:,.2f}")
    print(f"Expected Date:    {delivery_date}")
    print("=" * 70)
    print("\nHOW TO VIEW & COMPLETE YOUR DEMO:")
    print("1. View in Ethereal Webmail:")
    print("   Open: https://ethereal.email/login")
    print(f"   Username: {settings.smtp_user}")
    print(f"   Password: {settings.smtp_password}")
    print("   Click on 'Messages' tab to see the incoming email rendered in the browser.")
    print("\n2. Run the Intake Agent:")
    print("   python -m src.main --once")
    print("\n3. Verify Order Created in NeonDB:")
    print("   python scripts/print_db_audit.py")
    print("=" * 70)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Send a demo PO email to Ethereal mailbox")
    parser.add_argument("--client", default="Titan Precision Engineering Ltd", help="Customer/Client name")
    parser.add_argument("--po", default=f"PO-{uuid.uuid4().hex[:6].upper()}", help="PO Number")
    parser.add_argument("--product", default="Industrial CNC Ball Screw Assembly 25mm", help="Product description")
    parser.add_argument("--qty", type=int, default=15, help="Quantity")
    parser.add_argument("--price", type=float, default=12500.0, help="Unit price")
    parser.add_argument("--days", type=int, default=20, help="Delivery days from today")

    args = parser.parse_args()
    send_demo_email(args.client, args.po, args.product, args.qty, args.price, args.days)
