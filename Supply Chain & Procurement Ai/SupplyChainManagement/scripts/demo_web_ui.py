"""Self-contained interactive Web UI for sending demo PO emails and viewing extraction."""

import http.server
import json
import os
import socketserver
import sys
import urllib.parse
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
import smtplib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

PORT = 8085
settings = get_settings()

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Email Order Intake - Live Demo Console</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: #f0f2f5; margin: 0; padding: 30px; color: #1a1a1a; }
    .container { max-width: 750px; margin: 0 auto; background: white; border-radius: 12px; box-shadow: 0 4px 20px rgba(0,0,0,0.08); padding: 30px; }
    h1 { margin-top: 0; color: #111827; font-size: 24px; display: flex; align-items: center; gap: 10px; }
    .badge { background: #e0f2fe; color: #0369a1; font-size: 13px; font-weight: 600; padding: 4px 10px; border-radius: 20px; }
    label { display: block; font-weight: 600; font-size: 13px; margin-bottom: 6px; color: #374151; }
    input, textarea, select { width: 100%; box-sizing: border-box; padding: 10px 12px; border: 1px solid #d1d5db; border-radius: 6px; font-size: 14px; margin-bottom: 15px; }
    input:focus, textarea:focus { border-color: #2563eb; outline: none; box-shadow: 0 0 0 3px rgba(37,99,235,0.15); }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 15px; }
    .btn { background: #2563eb; color: white; border: none; font-weight: 600; font-size: 15px; padding: 12px 20px; border-radius: 8px; cursor: pointer; width: 100%; transition: background 0.15s ease; }
    .btn:hover { background: #1d4ed8; }
    .status-box { margin-top: 20px; padding: 15px; border-radius: 8px; font-size: 14px; display: none; }
    .status-box.success { background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; display: block; }
    .status-box.error { background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; display: block; }
    .helper { font-size: 12px; color: #6b7280; margin-top: -10px; margin-bottom: 12px; }
    .steps { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 15px; margin-top: 25px; }
    .steps h3 { margin-top: 0; font-size: 14px; color: #0f172a; }
    .steps ol { margin: 0; padding-left: 20px; font-size: 13px; color: #475569; }
    .steps li { margin-bottom: 6px; }
    code { background: #e2e8f0; padding: 2px 6px; border-radius: 4px; font-family: monospace; }
  </style>
</head>
<body>
  <div class="container">
    <h1>Email Order Intake Agent <span class="badge">Live Demo</span></h1>
    <p style="color: #64748b; font-size: 14px; margin-top: -5px; margin-bottom: 25px;">
      Compose and send a live customer Purchase Order email to your connected intake mailbox: <code>""" + settings.smtp_user + """</code>
    </p>

    <form id="orderForm">
      <div class="grid">
        <div>
          <label>Customer / Company Name</label>
          <input type="text" id="client" value="Titan Precision Engineering Ltd" required>
        </div>
        <div>
          <label>Purchase Order Number</label>
          <input type="text" id="po" value="PO-2026-LIVE01" required>
        </div>
      </div>

      <div class="grid">
        <div>
          <label>Product Name / Description</label>
          <input type="text" id="product" value="Industrial CNC Ball Screw Assembly 25mm" required>
        </div>
        <div>
          <label>Quantity</label>
          <input type="number" id="qty" value="20" min="1" required>
        </div>
      </div>

      <div class="grid">
        <div>
          <label>Unit Price (INR)</label>
          <input type="number" id="price" value="12500" step="0.01" required>
        </div>
        <div>
          <label>Delivery In (Days)</label>
          <input type="number" id="days" value="21" min="1" required>
        </div>
      </div>

      <label>Special Instructions / Terms</label>
      <input type="text" id="terms" value="Payment: Net 30 days. Delivery to Peenya Industrial Area.">

      <button type="button" class="btn" onclick="sendMail()">Send Purchase Order Email</button>
    </form>

    <div id="status" class="status-box"></div>

    <div class="steps">
      <h3>Next Demo Steps:</h3>
      <ol>
        <li>Click <b>Send Purchase Order Email</b> above.</li>
        <li>View the live email received in <a href="https://ethereal.email/login" target="_blank"><b>Ethereal Webmail</b></a> (User: <code>""" + settings.smtp_user + """</code>).</li>
        <li>In your terminal, run the agent: <code>python -m src.main --once</code></li>
        <li>View the extracted row in NeonDB: <code>python scripts/print_db_audit.py</code></li>
      </ol>
    </div>
  </div>

  <script>
    async function sendMail() {
      const btn = document.querySelector('.btn');
      const status = document.getElementById('status');
      btn.disabled = true;
      btn.innerText = 'Dispatching email over SMTP...';
      status.style.display = 'none';

      const data = {
        client: document.getElementById('client').value,
        po: document.getElementById('po').value,
        product: document.getElementById('product').value,
        qty: parseInt(document.getElementById('qty').value),
        price: parseFloat(document.getElementById('price').value),
        days: parseInt(document.getElementById('days').value),
        terms: document.getElementById('terms').value
      };

      try {
        const res = await fetch('/send', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(data)
        });
        const resData = await res.json();
        if (res.ok) {
          status.className = 'status-box success';
          status.innerHTML = '<b>Email Sent Successfully!</b><br>Sent PO <b>' + data.po + '</b> for <b>' + data.client + '</b> to <code>' + resData.to + '</code>.<br>Now run <code>python -m src.main --once</code> in your terminal to extract!';
        } else {
          status.className = 'status-box error';
          status.innerText = 'Error sending: ' + resData.error;
        }
      } catch (err) {
        status.className = 'status-box error';
        status.innerText = 'Connection error: ' + err.message;
      } finally {
        btn.disabled = false;
        btn.innerText = 'Send Purchase Order Email';
      }
    }
  </script>
</body>
</html>
"""

class DemoHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(HTML_PAGE.encode("utf-8"))

    def do_POST(self):
        if self.path == "/send":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8")
            data = json.loads(body)

            client_name = data.get("client", "Demo Client")
            po_number = data.get("po", "PO-DEMO-001")
            product = data.get("product", "Industrial Spare")
            qty = data.get("qty", 10)
            price = data.get("price", 1000.0)
            days = data.get("days", 14)
            terms = data.get("terms", "Net 30")
            deliv_date = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")

            msg = EmailMessage()
            msg["Message-ID"] = f"<webdemo-{os.urandom(4).hex()}@{client_name.lower().replace(' ', '')}.com>"
            msg["Subject"] = f"Purchase Order {po_number} from {client_name}"
            msg["From"] = f"procurement@{client_name.lower().replace(' ', '')}.com"
            msg["To"] = settings.smtp_user
            msg["Date"] = datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000")

            content = f"""Dear Sales Team,

Please accept our official Purchase Order {po_number}:

Customer: {client_name}
PO Number: {po_number}
Terms: {terms}
Currency: INR

Line Items:
Item: {product}
Quantity: {qty}
Unit Price: Rs {price:,.2f}
Line Total: Rs {qty * price:,.2f}
Expected Delivery Date: {deliv_date}

Regards,
Procurement Officer, {client_name}
"""
            msg.set_content(content)

            try:
                with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
                    server.starttls()
                    server.login(settings.smtp_user, settings.smtp_password)
                    server.send_message(msg)

                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "ok", "to": settings.smtp_user}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

if __name__ == "__main__":
    from src.platform.test_db_guard import require_isolated_test_db

    require_isolated_test_db()
    with socketserver.TCPServer(("", PORT), DemoHandler) as httpd:
        print(f"============================================================")
        print(f"LIVE DEMO WEB CONSOLE RUNNING AT: http://localhost:{PORT}")
        print(f"Open http://localhost:{PORT} in your browser to send demo POs!")
        print(f"Press Ctrl+C to stop.")
        print(f"============================================================")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nDemo Web UI stopped.")
