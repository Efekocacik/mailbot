import json
import os
import threading
import uuid
from datetime import datetime

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
LOGS_FILE = os.path.join(DATA_DIR, "logs.json")
SEEN_FILE = os.path.join(DATA_DIR, "seen_ids.json")

DEFAULT_SETTINGS = {
    "email": "",
    "app_password": "",
    "display_name": "",
    "provider": "gmail",
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 587,
    "llm_provider": "gemini",
    "llm_model": "",
    "anthropic_api_key": "",
    "gemini_api_key": "",
    "groq_api_key": "",
    "openrouter_api_key": "",
    "ollama_url": "http://localhost:11434",
    "persona_instructions": "Profesyonel, kısa ve nazik bir dille Türkçe cevap ver.",
    "signature": "",
    "poll_interval_seconds": 60,
    "ignore_keywords": [
        "noreply", "no-reply", "no_reply", "mailer-daemon", "postmaster",
        "notifications@", "bildirim@", "bounce@",
    ],
    "dry_run": True,
}

PROVIDER_PRESETS = {
    "gmail": {"imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 587},
    "outlook": {"imap_host": "outlook.office365.com", "imap_port": 993, "smtp_host": "smtp.office365.com", "smtp_port": 587},
    "yahoo": {"imap_host": "imap.mail.yahoo.com", "imap_port": 993, "smtp_host": "smtp.mail.yahoo.com", "smtp_port": 587},
    "yandex": {"imap_host": "imap.yandex.com", "imap_port": 993, "smtp_host": "smtp.yandex.com", "smtp_port": 587},
}

SECRET_FIELDS = ("app_password", "anthropic_api_key", "gemini_api_key", "groq_api_key", "openrouter_api_key")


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

    def _read(self, path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    def _write(self, path, data):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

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
                current[k] = v
            self._write(SETTINGS_FILE, current)
            return current

    def get_logs(self, limit=200):
        with self._lock:
            logs = self._read(LOGS_FILE, [])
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
