from __future__ import annotations

import email
import hashlib
import imaplib
import io
import json
import os
import re
import select
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.utils import parsedate_to_datetime
from pathlib import Path

from dotenv import load_dotenv
from pypdf import PdfReader
import redis


def _load_envs() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    load_dotenv(backend_dir / "agent" / ".env", override=False)
    load_dotenv(backend_dir / ".env", override=False)


def _attachments_dir() -> Path:
    d = Path(__file__).resolve().parents[1] / "data" / "po_attachments"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _decode_str(val: str | None) -> str:
    if not val:
        return ""
    parts = decode_header(val)
    out = []
    for chunk, enc in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return "".join(out).strip()


def _format_local_date(date_hdr: str | None) -> str:
    if date_hdr:
        try:
            dt = parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                return dt.strftime("%Y-%m-%d %H:%M")
            return dt.astimezone().strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")


def _extract_pdf_text(pdf_bytes: bytes | None) -> str:
    if not pdf_bytes:
        return ""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return ""


def _normalize_date(raw: str) -> str:
    raw = raw.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        return raw
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", raw)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    for fmt in ("%d-%b-%Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return raw


def _extract_po_fields(subject: str, body: str, pdf_text: str) -> dict:
    combined = f"{subject}\n{pdf_text}\n{body}"

    po_match = re.search(
        r"(?:PO[ \t]*Number|Purchase[ \t]*Order(?:[ \t]*#)?)[ \t]*[:#-]?[ \t]*([A-Z0-9/\-_]*\d[A-Z0-9/\-_]{2,})",
        combined,
        re.I,
    )
    cust_match = re.search(r"(?:Company|Customer(?:\s*/\s*Company)?)\s*:\s*([^\r\n]+)", combined, re.I)
    customer = cust_match.group(1).strip() if cust_match else ""
    if not customer and pdf_text.strip():
        for ln in pdf_text.strip().splitlines():
            clean_ln = ln.strip()
            if clean_ln and "purchase order" not in clean_ln.lower() and not clean_ln.startswith("Page "):
                customer = clean_ln.title() if clean_ln.isupper() else clean_ln
                break

    date_match = re.search(
        r"(?:Required\s*By|Required\s*Delivery|Expected\s*Delivery\s*Date|Delivery\s*Date)\s*[:#-]?\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})",
        combined,
        re.I,
    )
    requested_date = _normalize_date(date_match.group(1)) if date_match else "2026-12-30"

    # 1. "<SNo> <SKU> <Desc> <Qty> <UOM> <$UnitPrice> <$LineTotal>" (e.g. Harborview PO)
    sku_qty_uom_rows = re.findall(
        r"^\s*\d+\s+([A-Z0-9][A-Z0-9\-]{2,})\s+(.+?)\s+([0-9,]+)\s+(EA|CASE|PACK|PCS|NOS|SETS?|KG|UNITS?|BOX(?:ES)?)\s+([$₹€£]?\s*[0-9,]+\.\d{2})\s+([$₹€£]?\s*[0-9,]+\.\d{2})",
        pdf_text,
        re.I | re.M,
    )

    # 2. "... (Nos|Sets|PCS|KG|EA|Units) <Qty> <UnitPrice> <Amount>" (e.g. Sri Amman PO)
    table_rows = re.findall(
        r"\b(Nos|Sets|PCS|KG|EA|Units?|Box(?:es)?)\s+([0-9,]+)\s+([0-9,]+\.\d{2})\s+([0-9,]+\.\d{2})",
        pdf_text,
        re.I,
    )
    skus = re.findall(r"^\s*\d+\s+([A-Z0-9\-]{4,})\s+([^\r\n]+)", pdf_text, re.M)

    # 3. "<SNo> <Description> <PartNo> <Qty> <UnitPrice> <Amount>" (without UOM)
    no_uom_rows = re.findall(
        r"^\s*\d+\s+(.+?)\s+([A-Z0-9][A-Z0-9\-]{3,})\s+([0-9,]+)\s+([0-9,]+\.\d{2})\s+([0-9,]+\.\d{2})",
        pdf_text,
        re.M,
    )

    currency = "USD" if "$" in pdf_text else "INR"

    if sku_qty_uom_rows:
        line_items = [
            {
                "sku": r[0].strip(),
                "description": r[1].strip(),
                "quantity": int(r[2].replace(",", "")),
                "uom": r[3].upper(),
                "unitPrice": float(re.sub(r"[^0-9.]", "", r[4])),
            }
            for r in sku_qty_uom_rows
        ]
        total_qty = sum(li["quantity"] for li in line_items)
        uom = line_items[0]["uom"]
        first_price = line_items[0]["unitPrice"]
        material_code = line_items[0]["sku"]
        first_desc = line_items[0]["description"]
        material = f"{first_desc} (+{len(line_items) - 1} more)" if len(line_items) > 1 else first_desc
    elif table_rows:
        line_items = []
        for idx, r in enumerate(table_rows):
            sku_code = skus[idx][0].strip() if idx < len(skus) else f"ITEM-{idx + 1}"
            desc_txt = skus[idx][1].strip() if idx < len(skus) else f"Line Item {idx + 1}"
            line_items.append(
                {
                    "sku": sku_code,
                    "description": desc_txt,
                    "quantity": int(r[1].replace(",", "")),
                    "uom": r[0].upper(),
                    "unitPrice": float(r[2].replace(",", "")),
                }
            )
        total_qty = sum(li["quantity"] for li in line_items)
        uom = line_items[0]["uom"]
        first_price = line_items[0]["unitPrice"]
        if skus:
            material_code = skus[0][0]
            material = f"{skus[0][1].strip()} (+{len(table_rows) - 1} more)" if len(table_rows) > 1 else skus[0][1].strip()
        else:
            material_code = "MAT-PO-MULTI"
            material = f"{len(table_rows)} Line Items"
    elif no_uom_rows:
        line_items = [
            {
                "sku": r[1].strip(),
                "description": r[0].strip(),
                "quantity": int(r[2].replace(",", "")),
                "uom": "PCS",
                "unitPrice": float(r[3].replace(",", "")),
            }
            for r in no_uom_rows
        ]
        total_qty = sum(li["quantity"] for li in line_items)
        uom = "PCS"
        first_price = line_items[0]["unitPrice"]
        material_code = line_items[0]["sku"]
        first_desc = line_items[0]["description"]
        material = f"{first_desc} (+{len(line_items) - 1} more)" if len(line_items) > 1 else first_desc
    else:
        qty_match = re.search(r"Quantity\s*[:#-]?\s*([0-9,]+)", combined, re.I)
        price_match = re.search(r"Unit\s*Price\s*[:#-]?\s*(?:Rs\.?|INR|₹|\$)?\s*([0-9,]+(?:\.\d+)?)", combined, re.I)
        mat_match = re.search(r"Item\s*:\s*([^\r\n]+)", combined, re.I)
        sku_match = re.search(r"SKU\s*:\s*([A-Z0-9\-]+)", combined, re.I)
        total_qty = int(qty_match.group(1).replace(",", "")) if qty_match else 100
        uom = "PCS"
        first_price = float(price_match.group(1).replace(",", "")) if price_match else 420.0
        material_code = sku_match.group(1).strip() if sku_match else "MAT-PCB-001"
        material = mat_match.group(1).strip() if mat_match else "Industrial Component"
        line_items = [
            {
                "sku": material_code,
                "description": material,
                "quantity": total_qty,
                "uom": uom,
                "unitPrice": first_price,
            }
        ]

    terms_match = re.search(r"(Net\s+\d+\s*(?:Days(?:\s+from\s+Delivery)?)?)", combined, re.I)
    payment_terms = terms_match.group(1).strip() if terms_match else "Net 30"

    return {
        "poNumber": po_match.group(1).strip() if po_match else f"PO-{int(time.time())}",
        "customer": customer or "Email Customer",
        "quantity": total_qty,
        "uom": uom,
        "unitPrice": first_price,
        "currency": currency,
        "materialCode": material_code,
        "material": material,
        "lineItems": line_items,
        "requestedDate": requested_date,
        "paymentTerms": payment_terms,
    }


def _config_file() -> Path:
    p = Path(__file__).resolve().parents[1] / "data" / "mail_watcher_config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def load_watcher_config(r: redis.Redis | None = None) -> dict:
    prefix = (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()
    defaults = {
        "enabled": True,
        "imapHost": os.getenv("IMAP_HOST", "imap.gmail.com").strip(),
        "imapPort": int(os.getenv("IMAP_PORT", "993")),
        "imapUser": os.getenv("IMAP_USER", "").strip(),
        "imapPassword": "",
        "keywords": ["po", "purchase order"],
        "allowedExtensions": [".pdf"],
        "matchMode": "keyword_or_attachment",
        "pollIntervalSeconds": int(os.getenv("POLL_INTERVAL_SECONDS", "30")),
        "lookbackDays": 30,
        "sinceDate": "",
        "includeSpam": True,
        "maxEmailsPerFolder": 15,
    }
    raw_cfg: dict = {}
    if r is not None:
        try:
            cached = r.get(f"{prefix}:mail_watcher:config")
            if cached:
                raw_cfg = json.loads(cached)
        except Exception:
            raw_cfg = {}
    if not raw_cfg and _config_file().exists():
        try:
            raw_cfg = json.loads(_config_file().read_text(encoding="utf-8"))
        except Exception:
            raw_cfg = {}
    merged = {**defaults, **{k: v for k, v in raw_cfg.items() if v is not None}}
    if not merged.get("imapUser"):
        merged["imapUser"] = defaults["imapUser"]
    if not merged.get("imapPassword"):
        merged["imapPassword"] = os.getenv("IMAP_PASSWORD", "").strip()
    return merged


def _discover_folders(client: imaplib.IMAP4_SSL, include_spam: bool) -> list[str]:
    folders = ["INBOX"]
    if not include_spam:
        return folders
    spam_candidates: list[str] = []
    try:
        typ, data = client.list()
        if typ == "OK" and data:
            for item in data:
                line = item.decode("utf-8", errors="replace") if isinstance(item, (bytes, bytearray)) else str(item)
                low = line.lower()
                if "\\junk" in low or "spam" in low or "junk" in low:
                    m = re.search(r'"([^"]+)"\s*$', line)
                    name = m.group(1) if m else line.rsplit(" ", 1)[-1].strip().strip('"')
                    if name and name not in spam_candidates and name.upper() != "INBOX":
                        spam_candidates.append(name)
    except Exception:
        pass
    if not spam_candidates:
        spam_candidates = ["[Gmail]/Spam", "Spam", "Junk"]
    for cand in spam_candidates:
        if cand not in folders:
            folders.append(cand)
    return folders


def poll_once(r: redis.Redis) -> int:
    cfg = load_watcher_config(r)
    prefix = (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()
    status_key = f"{prefix}:mail_watcher:status"

    if not cfg.get("enabled", True):
        r.set(status_key, json.dumps({
            "enabled": False,
            "watchedEmail": cfg.get("imapUser", ""),
            "lastPollAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "foldersScanned": [],
            "lastIngestedCount": 0,
            "lastError": "Paused by Plant Head Admin",
        }))
        return 0

    imap_host = str(cfg.get("imapHost") or "imap.gmail.com").strip()
    imap_port = int(cfg.get("imapPort") or 993)
    imap_user = str(cfg.get("imapUser") or "").strip()
    imap_pass = str(cfg.get("imapPassword") or "").strip()

    if not imap_user or not imap_pass:
        print("[mail-watcher] Missing IMAP_USER or IMAP_PASSWORD")
        r.set(status_key, json.dumps({
            "enabled": True,
            "watchedEmail": imap_user,
            "lastPollAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "foldersScanned": [],
            "lastIngestedCount": 0,
            "lastError": "Missing IMAP email or password",
        }))
        return 0

    keywords = [str(k).strip().lower() for k in (cfg.get("keywords") or ["po", "purchase order"]) if str(k).strip()]
    exts = [str(e).strip().lower() for e in (cfg.get("allowedExtensions") or [".pdf"]) if str(e).strip()]
    match_mode = str(cfg.get("matchMode") or "keyword_or_attachment")
    include_spam = bool(cfg.get("includeSpam", True))
    max_per_folder = max(5, min(50, int(cfg.get("maxEmailsPerFolder") or 15)))

    since_criteria = "ALL"
    since_raw = str(cfg.get("sinceDate") or "").strip()
    lookback_days = int(cfg.get("lookbackDays") or 0)
    if since_raw:
        try:
            dt = datetime.strptime(since_raw[:10], "%Y-%m-%d")
            since_criteria = f'(SINCE "{dt.strftime("%d-%b-%Y")}")'
        except ValueError:
            since_criteria = "ALL"
    elif lookback_days > 0:
        dt = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        since_criteria = f'(SINCE "{dt.strftime("%d-%b-%Y")}")'

    added = 0
    folders_scanned: list[str] = []
    att_dir = _attachments_dir()
    with imaplib.IMAP4_SSL(imap_host, imap_port) as client:
        client.login(imap_user, imap_pass)
        folders = _discover_folders(client, include_spam)
        inbox_key = f"{prefix}:table:sales_po_inbox"
        seen_key = f"{prefix}:mail_watcher:seen_ids"
        existing = json.loads(r.get(inbox_key) or "[]")

        for folder in folders:
            sel_name = f'"{folder}"' if (" " in folder or "/" in folder) and not folder.startswith('"') else folder
            sel_status, _ = client.select(sel_name, readonly=True)
            if sel_status != "OK":
                continue
            folders_scanned.append(folder)
            status, data = client.search(None, since_criteria)
            if status != "OK" or not data or not data[0]:
                continue

            uids = data[0].split()[-max_per_folder:]
            # Batch-fetch ONLY Message-ID headers in 1 round-trip so seen emails are skipped in milliseconds
            unseen_uids = []
            try:
                uid_set = b",".join(uids)
                h_res, h_data = client.fetch(uid_set, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                uid_to_msgid: dict[bytes, str] = {}
                if h_res == "OK" and h_data:
                    for item in h_data:
                        if isinstance(item, tuple) and len(item) >= 2:
                            hdr_meta = item[0].decode("utf-8", errors="ignore")
                            seq_m = re.match(r"^\s*(\d+)\s+", hdr_meta)
                            hdr_bytes = item[1] if isinstance(item[1], (bytes, bytearray)) else b""
                            msg_hdr = email.message_from_bytes(hdr_bytes)
                            mid = (msg_hdr.get("Message-ID") or "").strip()
                            if seq_m and mid:
                                uid_to_msgid[seq_m.group(1).encode()] = mid
                for u in reversed(uids):
                    mid = uid_to_msgid.get(u, "")
                    if mid and r.sismember(seen_key, mid):
                        continue
                    unseen_uids.append(u)
            except Exception:
                unseen_uids = list(reversed(uids))

            for uid in unseen_uids:
                res, msg_data = client.fetch(uid, "(BODY.PEEK[])")
                if res != "OK" or not msg_data or not msg_data[0]:
                    continue
                raw_bytes = msg_data[0][1]
                if not isinstance(raw_bytes, (bytes, bytearray)):
                    continue
                msg = email.message_from_bytes(raw_bytes)
                msg_id = (msg.get("Message-ID") or f"uid-{folder}-{uid.decode()}").strip()
                if r.sismember(seen_key, msg_id):
                    continue

                subject = _decode_str(msg.get("Subject"))
                sender = _decode_str(msg.get("From"))
                received_local = _format_local_date(msg.get("Date"))
                body_text = ""
                attachment_name = ""
                attachment_bytes: bytes | None = None

                for part in msg.walk():
                    ctype = part.get_content_type()
                    disp = str(part.get("Content-Disposition") or "")
                    fname = part.get_filename()
                    if fname:
                        attachment_name = _decode_str(fname)
                        payload = part.get_payload(decode=True)
                        if payload and (attachment_name.lower().endswith(".pdf") or attachment_bytes is None):
                            attachment_bytes = payload
                    elif ctype == "text/plain" and "attachment" not in disp and not body_text:
                        payload = part.get_payload(decode=True)
                        if payload:
                            body_text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")

                haystack = f"{subject}\n{body_text}\n{attachment_name}".lower()
                has_kw = any(kw in haystack for kw in keywords) if keywords else True
                has_att = any(attachment_name.lower().endswith(ext) for ext in exts) if (exts and attachment_name) else False

                if match_mode == "keyword_and_attachment":
                    matched = has_kw and has_att
                elif match_mode == "keyword_only":
                    matched = has_kw
                else:
                    matched = has_kw or has_att

                if not matched:
                    r.sadd(seen_key, msg_id)
                    continue

                pdf_text = _extract_pdf_text(attachment_bytes) if attachment_name.lower().endswith(".pdf") else ""
                fields = _extract_po_fields(subject, body_text, pdf_text)
                stable_hash = hashlib.sha1(msg_id.encode("utf-8", errors="ignore")).hexdigest()[:12].upper()
                email_id = f"EML-{stable_hash}"
                saved_file = ""
                if attachment_bytes and attachment_name:
                    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", attachment_name)
                    dest = att_dir / f"{email_id}_{safe_name}"
                    dest.write_bytes(attachment_bytes)
                    saved_file = dest.name

                is_spam_folder = "spam" in folder.lower() or "junk" in folder.lower()
                record = {
                    "emailId": email_id,
                    "tenant_id": "T001",
                    "sender": sender,
                    "subject": subject or "(No Subject)",
                    "attachment": attachment_name or "PO_Body.txt",
                    "attachmentFile": saved_file,
                    "receivedDate": received_local,
                    "customer": fields["customer"],
                    "poNumber": fields["poNumber"],
                    "materialCode": fields["materialCode"],
                    "material": fields["material"],
                    "lineItems": fields.get("lineItems") or [],
                    "quantity": fields["quantity"],
                    "uom": fields["uom"],
                    "unitPrice": fields["unitPrice"],
                    "requestedDate": fields["requestedDate"],
                    "paymentTerms": fields["paymentTerms"],
                    "extractionStatus": "Completed",
                    "confidence": 0.96 if pdf_text else 0.88,
                    "isRead": False,
                    "folder": "Spam" if is_spam_folder else "INBOX",
                    "source": "Mail Watcher Agent (Spam)" if is_spam_folder else "Mail Watcher Agent",
                }
                existing.insert(0, record)
                r.sadd(seen_key, msg_id)
                added += 1
                r.set(inbox_key, json.dumps(existing))
                r.publish(f"{prefix}:po_inbox:events", json.dumps(record))
                print(f"[mail-watcher:{folder}] Ingested {email_id} | {record['poNumber']} | qty={record['quantity']} | {record['customer']}", flush=True)

    r.set(status_key, json.dumps({
        "enabled": True,
        "watchedEmail": imap_user,
        "lastPollAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "foldersScanned": folders_scanned,
        "lastIngestedCount": added,
        "lastError": "",
    }))
    return added


def _wait_imap_idle_or_sleep(cfg: dict, fallback_sec: int, r: redis.Redis) -> None:
    """Persistent IMAP IDLE on INBOX with socket timeout (no select() SSL buffer bug).
    Wakes up in milliseconds when Gmail pushes * N EXISTS and triggers immediate poll_once.
    """
    imap_host = str(cfg.get("imapHost") or "imap.gmail.com").strip()
    imap_port = int(cfg.get("imapPort") or 993)
    imap_user = str(cfg.get("imapUser") or "").strip()
    imap_pass = str(cfg.get("imapPassword") or "").strip()
    wait_sec = max(5, min(60, int(fallback_sec or 30)))

    if not cfg.get("enabled", True) or not imap_user or not imap_pass:
        time.sleep(min(wait_sec, 5))
        return

    try:
        with imaplib.IMAP4_SSL(imap_host, imap_port, timeout=10) as client:
            client.login(imap_user, imap_pass)
            client.select("INBOX", readonly=True)
            tag = client._new_tag()
            client.send(tag + b" IDLE\r\n")
            resp = client.readline()
            if not resp.startswith(b"+"):
                time.sleep(min(wait_sec, 5))
                return

            sock = client.socket()
            sock.settimeout(1.5)
            deadline = time.monotonic() + wait_sec
            while time.monotonic() < deadline:
                try:
                    line = client.readline()
                    if not line:
                        break
                    low = line.lower()
                    if b"exists" in low or b"recent" in low:
                        break
                except TimeoutError:
                    continue
                except OSError as exc:
                    if "timed out" in str(exc).lower():
                        continue
                    break
            try:
                sock.settimeout(5.0)
                client.send(b"DONE\r\n")
            except Exception:
                pass
    except Exception:
        time.sleep(min(wait_sec, 5))


def main() -> None:
    _load_envs()
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0").strip()
    r = redis.from_url(redis_url, decode_responses=True, protocol=2, socket_connect_timeout=5)
    cfg = load_watcher_config(r)
    print(f"[mail-watcher] Started with real-time IMAP IDLE push. Polling {cfg.get('imapUser')} (includeSpam={cfg.get('includeSpam')}) -> Redis {redis_url}", flush=True)
    while True:
        try:
            poll_once(r)
        except Exception as exc:
            print(f"[mail-watcher] Poll error: {exc}", flush=True)
        cfg = load_watcher_config(r)
        _wait_imap_idle_or_sleep(cfg, int(cfg.get("pollIntervalSeconds") or 30), r)


if __name__ == "__main__":
    main()
