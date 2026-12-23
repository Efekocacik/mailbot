import imaplib
import re
import smtplib
import ssl
import threading
import time
from email import message_from_bytes
from email.header import decode_header
from email.mime.text import MIMEText
from email.utils import make_msgid, parseaddr

import metrics
import rag
from ebay import EbayProcessor, missing_ebay_config
from llm import PARSE_FAILED, generate_reply, missing_config
from rules import PLACEHOLDER, detect_injection

NET_TIMEOUT = 30


class EmailBot:
    def __init__(self, storage):
        self.storage = storage
        self._thread = None
        self._stop_event = threading.Event()
        self._status_lock = threading.Lock()
        # "Check now" and the background loop must never process the same messages concurrently.
        self._check_lock = threading.Lock()
        self._status = {"running": False, "last_check": None, "last_error": None}
        self.channels = []  # adapters with automatic replies; app.py fills this in

    # ---- status -----------------------------------------------------
    def get_status(self):
        with self._status_lock:
            return dict(self._status)

    def _set_status(self, **kwargs):
        with self._status_lock:
            self._status.update(kwargs)

    # ---- lifecycle ----------------------------------------------------
    def _config_error(self, settings):
        if settings.get("source") == "ebay":
            error = missing_ebay_config(settings)
            if any(a.live and settings.get(f"{a.key}_auto_reply") for a in self.channels):
                error = None
        elif not settings.get("email") or not settings.get("app_password"):
            error = "Önce e-posta adresini ve uygulama şifresini kaydedin."
        else:
            error = None
        return error or missing_config(settings)

    def start(self):
        error = self._config_error(self.storage.get_settings())
        if error:
            return False, error
        if self._thread and self._thread.is_alive():
            return True, "Bot zaten çalışıyor."

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._set_status(running=True, last_error=None)
        return True, "Bot başlatıldı."

    def stop(self):
        self._stop_event.set()
        self._set_status(running=False)
        return True, "Bot durduruldu."

    def check_now(self):
        error = self._config_error(self.storage.get_settings())
        if error:
            return False, error
        try:
            count = self._check_once()
            self._set_status(last_error=None)
            return True, f"{count} yeni mesaj işlendi."
        except Exception as e:
            self._set_status(last_error=str(e))
            return False, str(e)

    def _run_loop(self):
        while not self._stop_event.is_set():
            try:
                self._check_once()
                self._set_status(last_error=None)
            except Exception as e:
                self._set_status(last_error=str(e))
            settings = self.storage.get_settings()
            interval = max(15, int(settings.get("poll_interval_seconds", 60)))
            self._stop_event.wait(interval)
        self._set_status(running=False)

    # ---- email parsing helpers ----------------------------------------
    def _decode(self, value):
        if not value:
            return ""
        parts = decode_header(value)
        out = ""
        for text, enc in parts:
            if isinstance(text, bytes):
                out += text.decode(enc or "utf-8", errors="ignore")
            else:
                out += text
        return out

    def _get_body(self, msg):
        if msg.is_multipart():
            for part in msg.walk():
                ctype = part.get_content_type()
                disp = str(part.get("Content-Disposition") or "")
                if ctype == "text/plain" and "attachment" not in disp:
                    charset = part.get_content_charset() or "utf-8"
                    payload = part.get_payload(decode=True) or b""
                    return payload.decode(charset, errors="ignore")
            for part in msg.walk():
                ctype = part.get_content_type()
                if ctype == "text/html":
                    charset = part.get_content_charset() or "utf-8"
                    payload = part.get_payload(decode=True) or b""
                    html = payload.decode(charset, errors="ignore")
                    return re.sub("<[^<]+?>", " ", html)
            return ""
        else:
            charset = msg.get_content_charset() or "utf-8"
            payload = msg.get_payload(decode=True)
            if payload is None:
                return str(msg.get_payload())
            return payload.decode(charset, errors="ignore")

    def _is_ignored(self, from_addr, msg, settings):
        from_lower = (from_addr or "").lower()
        for kw in settings.get("ignore_keywords", []):
            if kw and kw.lower() in from_lower:
                return True
        if msg.get("List-Unsubscribe"):
            return True
        if str(msg.get("Auto-Submitted", "no")).lower() != "no":
            return True
        if str(msg.get("Precedence", "")).lower() in ("bulk", "junk", "list"):
            return True
        return False

    # ---- core loop ----------------------------------------------------
    def _check_once(self):
        with self._check_lock:
            settings = self.storage.get_settings()
            self._set_status(last_check=time.strftime("%Y-%m-%d %H:%M:%S"))
            rag.prune_history(settings)  # history_days applies even when history is switched off
            processed = sum(adapter.process_new() for adapter in self.channels)
            if settings.get("source") != "ebay":
                return processed + self._check_imap(settings)
            if not missing_ebay_config(settings):
                processed += EbayProcessor(self.storage, settings).check()
            return processed

    def _check_imap(self, settings):
        seen_ids = self.storage.get_seen_ids()

        imap = imaplib.IMAP4_SSL(settings["imap_host"], int(settings["imap_port"]),
                                 ssl_context=ssl.create_default_context(), timeout=NET_TIMEOUT)
        try:
            imap.login(settings["email"], settings["app_password"])
            imap.select("INBOX")

            status, data = imap.search(None, "UNSEEN")
            ids = data[0].split() if data and data[0] else []

            processed = 0
            for eid in ids:
                # BODY.PEEK leaves the message unread: one whose LLM call fails stays UNSEEN and is retried on the
                # next pass. RFC822 would set \Seen on the server at once and the message would never come back.
                status, msg_data = imap.fetch(eid, "(BODY.PEEK[])")
                raw = next((part[1] for part in msg_data or [] if isinstance(part, tuple)), None)
                if status != "OK" or not raw:
                    continue
                msg = message_from_bytes(raw)

                message_id = msg.get("Message-ID") or f"eid-{eid.decode() if isinstance(eid, bytes) else eid}"
                if message_id in seen_ids:
                    # handled on an earlier pass whose \Seen store failed: mark it now so it is not fetched again
                    self._mark_seen(imap, eid)
                    continue

                processed += 1
                if self._handle_message(msg, message_id, settings):
                    self._mark_seen(imap, eid)  # handled for good: now it may be marked as read

            return processed
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    def _handle_message(self, msg, message_id, settings):
        from_name, from_addr = parseaddr(msg.get("From", ""))
        subject = self._decode(msg.get("Subject", "")) or "(konu yok)"
        body = self._get_body(msg).strip()

        if from_addr.lower() == settings["email"].lower():
            self.storage.add_seen_id(message_id)
            return True

        if self._is_ignored(from_addr, msg, settings):
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": "", "status": "skipped",
                "reason": "Otomatik/bülten e-postası olarak algılandı",
            })
            self.storage.add_seen_id(message_id)
            return True

        blocked = "Boş e-posta: cevap yazılmadı" if not body else \
            "Prompt injection tespit edildi: modele verilmedi, kendiniz cevaplayın" \
            if detect_injection(f"{subject}\n{body}") else ""
        if blocked:
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": "", "status": "skipped", "reason": blocked,
            })
            self.storage.add_seen_id(message_id)
            return True

        started = time.perf_counter()
        try:
            decision = generate_reply(settings, from_addr, subject, body[:6000])
        except Exception as e:
            metrics.record("error", channel="mail", ok=False, detail=f"LLM hatası: {type(e).__name__}")
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": "", "status": "error", "reason": f"LLM hatası: {e}",
            })
            return False  # not marked as seen anywhere: the next pass tries again

        model_used = decision.get("model", "")
        ms = (time.perf_counter() - started) * 1000
        if decision.get("should_reply") and (decision.get("reply") or "").strip():
            metrics.record_draft("mail", {"source": "llm", "text": decision["reply"], "model": model_used}, ms, route="auto")
        else:  # "no reply needed" or unparseable model output is not a written draft
            metrics.record("decision", channel="mail", reply=False, model=model_used, ms=int(ms),
                           parse_failed=decision.get("reason") == PARSE_FAILED)

        if not decision.get("should_reply"):
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": "", "status": "skipped", "model": model_used,
                "reason": decision.get("reason") or "Cevap gerektirmiyor",
            })
            self.storage.add_seen_id(message_id)
            return True

        reply_text = (decision.get("reply") or "").strip()
        if not reply_text or PLACEHOLDER.search(reply_text):
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": reply_text, "status": "error", "model": model_used,
                "reason": "Model eksik bir cevap yazdı, gönderilmedi",
            })
            self.storage.add_seen_id(message_id)
            return True

        if settings.get("dry_run"):
            metrics.record_send("mail", "dry_run", True, route="auto")
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": reply_text, "status": "dry_run", "model": model_used,
                "reason": "Deneme modu: e-posta gönderilmedi",
            })
            self.storage.add_seen_id(message_id)
            return True

        try:
            self._send_reply(settings, msg, from_addr, subject, reply_text)
            metrics.record_send("mail", "sent", True, route="auto")
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": reply_text, "status": "sent", "reason": "", "model": model_used,
            })
        except Exception as e:
            metrics.record_send("mail", "failed", False, route="auto")
            self.storage.add_log({
                "from": from_addr, "subject": subject, "snippet": body[:200],
                "reply_text": reply_text, "status": "error", "reason": f"Gönderim hatası: {e}",
            })

        self.storage.add_seen_id(message_id)
        return True

    @staticmethod
    def _mark_seen(imap, eid):
        try:
            imap.store(eid, "+FLAGS", "\\Seen")
        except (imaplib.IMAP4.error, OSError):
            pass

    def _send_reply(self, settings, orig_msg, to_addr, orig_subject, reply_text):
        subject = orig_subject
        if not subject.lower().startswith("re:"):
            subject = "Re: " + subject

        display = settings.get("display_name") or settings["email"]
        m = MIMEText(reply_text, "plain", "utf-8")
        m["Subject"] = subject
        m["From"] = f"{display} <{settings['email']}>"
        m["To"] = to_addr
        orig_mid = orig_msg.get("Message-ID", "")
        if orig_mid:
            m["In-Reply-To"] = orig_mid
            refs = orig_msg.get("References", "")
            m["References"] = (refs + " " + orig_mid).strip()
        m["Message-ID"] = make_msgid()

        with smtplib.SMTP(settings["smtp_host"], int(settings["smtp_port"]), timeout=NET_TIMEOUT) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(settings["email"], settings["app_password"])
            server.sendmail(settings["email"], [to_addr], m.as_string())
