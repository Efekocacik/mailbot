import json
import os
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timedelta

# On Vercel (or with MAILBOT_DEMO=1) the app is a read-only showcase: only /tmp is writable there,
# and visitors must never be able to store credentials.
DEMO_MODE = bool(os.environ.get("VERCEL")) or os.environ.get("MAILBOT_DEMO") == "1"
DATA_DIR = "/tmp/mailbot-demo" if DEMO_MODE else os.path.join(os.path.dirname(__file__), "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
LOGS_FILE = os.path.join(DATA_DIR, "logs.json")
SEEN_FILE = os.path.join(DATA_DIR, "seen_ids.json")
REFUNDS_FILE = os.path.join(DATA_DIR, "refunds.json")

DEFAULT_WISMO_TEMPLATE = (
    "Hi {buyer_name},\n\n"
    "Thank you so much for getting in touch, and I'm really sorry your order hasn't reached you yet. "
    "Your parcel was sent on {shipped_date} with {carrier}, and the tracking number is {tracking_number}.\n\n"
    "Deliveries can sometimes take a few extra days, so please allow a little more time. "
    "If it still hasn't arrived in the next few days, just let me know and I'll sort it out for you straight away.\n\n"
    "Kind regards"
)

DEFAULT_REFUND_MESSAGE = (
    "Hi {buyer_name},\n\n"
    "I'm so sorry for the trouble with your order. I've issued a full refund of {refund_amount} - "
    "it should appear on your original payment method within a few working days.\n\n"
    "Thank you for your patience, and apologies again.\n\n"
    "Kind regards"
)

DEFAULT_ORDER_TEMPLATE = (
    "Merhaba {buyer_name},\n\nİlginiz için çok teşekkür ederim. Siparişiniz {shipped_date} tarihinde {carrier} ile "
    "gönderildi, takip numaranız: {tracking_number}.\n\nBir sorun olursa bana yazmanız yeterli, hemen ilgilenirim.\n\n"
    "Sevgiler"
)

DEFAULT_SETTINGS = {
    "source": "ebay",
    "email": "",
    "app_password": "",
    "display_name": "",
    "provider": "gmail",
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 587,
    "llm_provider": "ollama",
    "llm_model": "",
    "anthropic_api_key": "",
    "gemini_api_key": "",
    "groq_api_key": "",
    "openrouter_api_key": "",
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_fallback_model": "llama3.2:3b",
    "persona_instructions": "Profesyonel, kısa ve nazik bir dille Türkçe cevap ver.",
    "signature": "",
    "poll_interval_seconds": 60,
    "ignore_keywords": [
        "noreply", "no-reply", "no_reply", "mailer-daemon", "postmaster",
        "notifications@", "bildirim@", "bounce@",
    ],
    "dry_run": True,
    "ebay_env": "production",
    "ebay_username": "",
    "ebay_client_id": "",
    "ebay_client_secret": "",
    "ebay_refresh_token": "",
    "ebay_refresh_token_saved_at": "",  # set when a new refresh token is saved; eBay's lasts about 18 months
    "ebay_signing_jwe": "",  # with the private key: signs refunds, required from UK/EU sellers (ebay_setup.py)
    "ebay_signing_private_key": "",
    "ebay_instructions": "",
    "templates": [
        {
            "name": "Siparişim nerede",
            "when": "The buyer asks where their order is, says it has not arrived / not been received, "
                    "or asks for tracking information.",
            "text": DEFAULT_WISMO_TEMPLATE,
        }
    ],
    "refund_message": DEFAULT_REFUND_MESSAGE,
    "auto_refund": False,
    # Automatic refunds in the last 30 days may not exceed this share of the last 30 days' sales.
    "refund_volume_percent": 3,
    "evidence_model": "",
    "refund_min_days_after_shipping": 10,
    "refund_daily_limit": 3,
    "trendyol_env": "production",
    "trendyol_seller_id": "",
    "trendyol_api_key": "",
    "trendyol_api_secret": "",
    "trendyol_storefront": "TR",
    "trendyol_instructions": "",
    "trendyol_order_template": DEFAULT_ORDER_TEMPLATE,
    "trendyol_auto_reply": False,
    "hepsiburada_env": "production",
    "hepsiburada_merchant_id": "",
    "hepsiburada_username": "",
    "hepsiburada_password": "",
    "hepsiburada_user_agent": "",
    "hepsiburada_instructions": "",
    "hepsiburada_order_template": DEFAULT_ORDER_TEMPLATE,
    "hepsiburada_auto_reply": False,
    "amazon_region": "eu",
    "amazon_marketplace_id": "A33AVAJ2PDY3EV",
    "amazon_lwa_client_id": "",
    "amazon_lwa_client_secret": "",
    "amazon_refresh_token": "",
    "amazon_mail_address": "",
    "amazon_mail_password": "",
    "amazon_imap_host": "imap.gmail.com",
    "amazon_smtp_host": "smtp.gmail.com",
    "amazon_instructions": "",
    "amazon_order_template": DEFAULT_ORDER_TEMPLATE,
    "amazon_auto_reply": False,
    "marketplace_tone": "warm",  # default tone of marketplace drafts (a key from tones.json)
    "marketplace_language": "auto",  # auto = the customer's language, or "tr" / "en"
    "shop_signature": "",  # sign-off name for marketplace tone rewrites; empty = no name under the closing
    "webmail_email": "",
    "webmail_username": "",  # IMAP/SMTP login when the server wants something other than the e-mail address
    "webmail_host": "",
    "webmail_instructor": "",
    "webmail_tone": "formal",
    "webmail_language": "auto",
    "auto_translate": True,
    "translate_target": "tr",
    # Retrieval (rag.py): shop knowledge base and per-person history, both local only.
    "rag_enabled": True,
    "rag_embed_model": "bge-m3",  # Ollama embedding model; without it retrieval falls back to keyword search
    "rag_top_k": 3,
    "history_enabled": True,
    "history_days": 30,  # per-person message history is deleted after this many days
}

PROVIDER_PRESETS = {
    "gmail": {"imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 587},
    "outlook": {"imap_host": "outlook.office365.com", "imap_port": 993, "smtp_host": "smtp.office365.com", "smtp_port": 587},
    "yahoo": {"imap_host": "imap.mail.yahoo.com", "imap_port": 993, "smtp_host": "smtp.mail.yahoo.com", "smtp_port": 587},
    "yandex": {"imap_host": "imap.yandex.com", "imap_port": 993, "smtp_host": "smtp.yandex.com", "smtp_port": 587},
}

SECRET_FIELDS = (
    "app_password", "anthropic_api_key", "gemini_api_key", "groq_api_key", "openrouter_api_key",
    "ebay_client_secret", "ebay_refresh_token", "ebay_signing_private_key", "trendyol_api_secret", "hepsiburada_password",
    "amazon_lwa_client_secret", "amazon_refresh_token", "amazon_mail_password",
)


class Storage:
    def __init__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        self._lock = threading.Lock()
        if not os.path.exists(SETTINGS_FILE):
            self._write(SETTINGS_FILE, DEFAULT_SETTINGS)
        if not os.path.exists(LOGS_FILE):
            self._write(LOGS_FILE, [])
        if not os.path.exists(SEEN_FILE):
            self._write(SEEN_FILE, [])
        if not os.path.exists(REFUNDS_FILE):
            self._write(REFUNDS_FILE, [])

    def _read(self, path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (ValueError, OSError):
            # A broken file is copied aside before anything overwrites it, so saved keys, answered ids and
            # refund records can still be recovered by hand.
            self._keep_corrupt(path)
            return default

    @staticmethod
    def _keep_corrupt(path):
        try:
            st = os.stat(path)
            # Named after the broken file's own mtime, so repeated reads of the same broken file make one copy.
            backup = f"{path}.corrupt-{datetime.fromtimestamp(st.st_mtime).strftime('%Y%m%d-%H%M%S-%f')}"
            if st.st_size > 0 and not os.path.exists(backup):
                shutil.copy2(path, backup)
        except OSError:
            pass

    def _write(self, path, data):
        """Atomic: the data goes to a temporary file in the same folder, then replaces the target in one step,
        so a crash mid-write leaves the old file whole instead of a half-written one."""
        folder = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def get_settings(self):
        with self._lock:
            s = dict(DEFAULT_SETTINGS)
            s.update(self._read(SETTINGS_FILE, {}))
            return s

    def get_public_settings(self):
        """Settings safe to send to the browser (secrets masked, presence flag only)."""
        s = self.get_settings()
        out = dict(s)
        for field in SECRET_FIELDS:
            out["has_" + field] = bool(s.get(field))
            out[field] = ""
        return out

    def update_settings(self, patch):
        with self._lock:
            current = dict(DEFAULT_SETTINGS)
            current.update(self._read(SETTINGS_FILE, {}))
            for k, v in patch.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                if k in SECRET_FIELDS and (v is None or v == ""):
                    continue
                if k == "ebay_refresh_token" and v != current.get(k):
                    current["ebay_refresh_token_saved_at"] = datetime.now().isoformat(timespec="seconds")
                current[k] = v
            self._write(SETTINGS_FILE, current)
            return current

    def get_logs(self, limit=200, channel=None):
        with self._lock:
            logs = self._read(LOGS_FILE, [])
        if channel:
            # Logs written before channels existed all came from the eBay bot.
            logs = [log for log in logs if (log.get("channel") or "ebay") == channel]
        return logs[-limit:][::-1]

    def add_log(self, entry):
        with self._lock:
            logs = self._read(LOGS_FILE, [])
            entry = dict(entry)
            entry["id"] = str(uuid.uuid4())
            entry["timestamp"] = datetime.now().isoformat(timespec="seconds")
            logs.append(entry)
            logs = logs[-1000:]
            self._write(LOGS_FILE, logs)

    def get_seen_ids(self):
        with self._lock:
            return set(self._read(SEEN_FILE, []))

    def add_seen_id(self, message_id):
        with self._lock:
            seen = self._read(SEEN_FILE, [])
            seen.append(message_id)
            seen = seen[-5000:]
            self._write(SEEN_FILE, seen)

    # ---- refunds (eBay) --------------------------------------------------
    def get_refunds(self):
        with self._lock:
            return self._read(REFUNDS_FILE, [])[::-1]

    def get_refund(self, refund_id):
        with self._lock:
            for r in self._read(REFUNDS_FILE, []):
                if r["id"] == refund_id:
                    return r
            return None

    def add_refund(self, entry):
        with self._lock:
            refunds = self._read(REFUNDS_FILE, [])
            entry = dict(entry)
            entry["id"] = str(uuid.uuid4())
            entry["created"] = datetime.now().isoformat(timespec="seconds")
            refunds.append(entry)
            self._write(REFUNDS_FILE, refunds[-1000:])
            return entry

    def transition_refund(self, refund_id, from_status, to_status, **fields):
        """Moves a refund from one status to another only if it is still in `from_status`, all under one lock, so
        two approvals of the same refund cannot both pass the check. Returns the updated refund or None."""
        with self._lock:
            refunds = self._read(REFUNDS_FILE, [])
            refund = next((r for r in refunds if r["id"] == refund_id), None)
            if not refund or refund.get("status") != from_status:
                return None
            refund.update(fields, status=to_status, updated=datetime.now().isoformat(timespec="seconds"))
            self._write(REFUNDS_FILE, refunds)
            return dict(refund)

    def purge_buyer(self, username):
        """Deletes the log and refund entries of one eBay buyer (Marketplace Account Deletion).
        Returns (logs removed, refunds removed)."""
        name = (username or "").strip().lower()
        if not name:
            return 0, 0
        with self._lock:
            logs = self._read(LOGS_FILE, [])
            kept_logs = [log for log in logs if not ((log.get("channel") or "ebay") == "ebay"
                                                     and str(log.get("from") or "").strip().lower() == name)]
            refunds = self._read(REFUNDS_FILE, [])
            kept_refunds = [r for r in refunds if str(r.get("buyer") or "").strip().lower() != name]
            if len(kept_logs) != len(logs):
                self._write(LOGS_FILE, kept_logs)
            if len(kept_refunds) != len(refunds):
                self._write(REFUNDS_FILE, kept_refunds)
            return len(logs) - len(kept_logs), len(refunds) - len(kept_refunds)

    def update_refund(self, refund_id, **fields):
        with self._lock:
            refunds = self._read(REFUNDS_FILE, [])
            for r in refunds:
                if r["id"] == refund_id:
                    r.update(fields)
                    r["updated"] = datetime.now().isoformat(timespec="seconds")
            self._write(REFUNDS_FILE, refunds)

    def count_auto_refunds_today(self):
        today = datetime.now().date().isoformat()
        with self._lock:
            return sum(
                1 for r in self._read(REFUNDS_FILE, [])
                if r.get("auto") and r.get("status") == "refunded"
                and (r.get("updated") or r["created"]).startswith(today)
            )

    def auto_refunded_amount_since(self, days):
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        total = 0.0
        with self._lock:
            for r in self._read(REFUNDS_FILE, []):
                if r.get("auto") and r.get("status") == "refunded" and (r.get("updated") or r["created"]) >= since:
                    try:
                        total += float(r.get("amount") or 0)
                    except (TypeError, ValueError):
                        pass
        return total

    def buyer_refund_count(self, buyer, days, exclude_order=None):
        """Refund requests (pending or paid) from this buyer on other orders in the last `days` days."""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        with self._lock:
            return sum(
                1 for r in self._read(REFUNDS_FILE, [])
                if (r.get("buyer") or "").lower() == (buyer or "").lower() and r.get("order_id") != exclude_order
                and r.get("status") in ("pending", "refunded") and r["created"] >= since
            )

    def order_has_refund_entry(self, order_id):
        """True if this order already has a pending or completed refund, so we never double-refund."""
        with self._lock:
            return any(
                r.get("order_id") == order_id and r.get("status") in ("pending", "refunded")
                for r in self._read(REFUNDS_FILE, [])
            )
