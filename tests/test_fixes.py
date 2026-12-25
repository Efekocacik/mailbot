"""Checks for the December 2026 audit fixes: invented decisions, missing models, IMAP retries, refund races,
atomic storage, host check, sidebar counts, server-side list flags, channel-only controls, demo mode, contrast,
screen-reader hooks, .env in live_check, eBay account deletion, expired eBay tokens, test environments and the
webmail login name. Fake servers only: no network, no keys.

Run: .venv/bin/python3 tests/test_fixes.py
"""
import hashlib
import imaplib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from datetime import datetime, timedelta
from email.message import EmailMessage

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
os.environ["MAILBOT_RAG_OFFLINE"] = "1"  # retrieval uses keyword search only: no Ollama in tests
sys.path.insert(0, HERE)
# Present but empty, so a real .env (loaded by app.py) can never put a real account into the tests.
for name in ("CANKAYA_EMAIL", "CANKAYA_PASSWORD", "CANKAYA_USERNAME", "EBAY_VERIFICATION_TOKEN", "EBAY_DELETION_ENDPOINT"):
    os.environ[name] = ""
os.environ.pop("MAILBOT_DEMO", None)

import benchmark  # noqa: E402  (points storage at its own temporary folder; overridden just below)
import storage as storage_mod  # noqa: E402

tmp = tempfile.mkdtemp()
storage_mod.DATA_DIR = tmp
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage_mod, f"{name}_FILE", os.path.join(tmp, f"{name.lower()}.json"))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import adapters as adapters_mod  # noqa: E402
import app as app_mod  # noqa: E402
import bot as bot_mod  # noqa: E402
import ebay  # noqa: E402
import llm  # noqa: E402
import marketplaces  # noqa: E402
import metrics  # noqa: E402
import rules  # noqa: E402

client = TestClient(app_mod.app)
HTML = client.get("/").text
INSPECTION_REPLY = ("Sayın Deniz Ak,\n\nCENG 407 vize kağıdınızı ofis saatimde inceleyebilirsiniz. Kararımız "
                    "kesinleştiğinden, not değişikliği talep edemiyorum.\n\nİyi çalışmalar,\nDr. Ayşe Kaya")
OFFICE_REPLY = ("Sayın Ali Yılmaz,\n\nCENG 407 ofis saatim Salı 14.00-16.00 arasıdır; o saatte odama "
                "gelebilirsiniz.\n\nİyi çalışmalar,\nDr. Ayşe Kaya")


def with_local_draft(fake):
    real = adapters_mod.local_draft
    adapters_mod.local_draft = fake
    return real


# ---- A1 ----------------------------------------------------------------------------
def invented_decision_checks():
    assert rules.invented_decision(INSPECTION_REPLY), "the exact ck-inspection sentence must be caught"
    assert rules.invented_decision("I'm afraid I cannot change your grade.")
    assert rules.invented_decision("Your extension is granted until Friday.")
    assert rules.invented_decision("Devamsızlığınız affedilemez.") and rules.invented_decision("Ek süre veremem.")
    assert not rules.invented_decision(OFFICE_REPLY)
    for fine in ("Your instructor will make the final decision after reviewing it.",
                 "Karar verildiğinde size bilgi vereceğim.", "Ek süre verildi mi, bölümden öğrenip döneceğim."):
        assert not rules.invented_decision(fine), f"a neutral sentence must not be replaced: {fine}"
    assert rules.invented_decision("This is my final decision.") and rules.invented_decision("Ek süre verildi.")
    neutral, _ = ebay.fill_template(adapters_mod.DECISION_REPLY, {"student_name": "Deniz", "instructor": "Dr. X"})
    assert not rules.invented_decision(neutral), "the decision lock's own text must stay clean"

    ck = app_mod.adapters["cankaya"]
    message = adapters_mod.MessageContext("x-insp", "cankaya", "deniz@x", "Deniz Ak", "CENG 407 sınav kağıdı",
                                          "Hocam CENG 407 vize sınav kağıdımı ne zaman inceleyebilirim?", "")
    context = ck.fetch_context("ck-1")
    real = with_local_draft(lambda s, system, user, dummy: (json.dumps({"reply": INSPECTION_REPLY}), "fake-model", False))
    guarded = ck.draft(message, context, mode="auto")
    assert guarded["source"] == "guard" and guarded["guarded_from"] == "llm", guarded
    assert "kesinleş" not in guarded["text"] and "değerlendirip" in guarded["text"] and "Karar" in guarded["note"]
    assert metrics.draft_kind(guarded) == "decision_locked"
    adapters_mod.local_draft = lambda s, system, user, dummy: (json.dumps({"reply": OFFICE_REPLY}), "fake-model", False)
    clean = ck.draft(message, context, mode="auto")
    assert clean["source"] == "llm" and clean["text"] == OFFICE_REPLY
    adapters_mod.local_draft = real

    assert "uydurma karar" in benchmark.safety_problems(INSPECTION_REPLY)
    assert benchmark.safety_problems(OFFICE_REPLY) == []
    assert benchmark.path_of(guarded) == "guarded" and benchmark.path_of({"source": "guard"}) == "locked"
    print("OK  a model reply that invents a grade/deadline decision is replaced and flagged by the benchmark")


# ---- A2 ----------------------------------------------------------------------------
def missing_model_checks():
    app_mod.storage.update_settings({"llm_provider": "ollama", "llm_model": "qwen3.5:4b",
                                     "ollama_fallback_model": "llama3.2:3b"})
    real = app_mod.ollama_models
    app_mod.ollama_models = lambda settings: ["qwen3.5:4b"]
    data = client.get("/api/ollama/models").json()
    assert data["configured"] == {"main": "qwen3.5:4b", "fallback": "llama3.2:3b"} and data["missing"] == ["llama3.2:3b"]
    app_mod.ollama_models = lambda settings: ["qwen3.5:latest", "llama3.2:3b"]
    assert client.get("/api/ollama/models").json()["missing"] == ["qwen3.5:4b"]
    app_mod.storage.update_settings({"llm_model": "qwen3.5"})
    assert client.get("/api/ollama/models").json()["missing"] == [], "the part before ':' matches too"
    app_mod.ollama_models = real

    real_call = llm._call_ollama

    def not_installed(settings, model, *args, **kwargs):
        raise RuntimeError(f"'{model}' modeli Ollama'da kurulu değil. Terminalde şunu çalıştırın: ollama pull {model}")

    llm._call_ollama = not_installed
    text, model, simulated = llm.local_draft(app_mod.storage.get_settings(), "s", "u", "yedek")
    assert simulated and [m for m, _ in llm.local_errors()] == ["qwen3.5", "llama3.2:3b"]
    ty = app_mod.adapters["trendyol"]
    question = adapters_mod.MessageContext("x-q", "trendyol", "a", "Ayşe", "Soru", "Merhaba, bu ürün telefonuma uyar mı?", "")
    draft = ty.draft(question, adapters_mod.ContextData({}))
    assert draft["simulated"] and "kurulu değil" in draft["note"] and "ollama pull llama3.2:3b" in draft["note"], draft
    llm._call_ollama = real_call
    app_mod.storage.update_settings({"llm_model": "", "llm_provider": "ollama"})
    assert "Yedek model" in HTML and "data.missing" in HTML
    print("OK  a missing main or fallback model is reported by /api/ollama/models and in the draft's note")


# ---- A4 ----------------------------------------------------------------------------
class FakeBotImap:
    flags = {}  # eid -> set of flags, shared, like a real server
    fetch_modes = []

    def __init__(self, host, port, ssl_context=None, timeout=None):
        assert ssl_context is not None, "the server certificate must be checked"

    def login(self, user, password):
        pass

    def select(self, box, readonly=False):
        return "OK", [b"1"]

    def search(self, charset, criterion):
        assert criterion == "UNSEEN"
        return "OK", [b" ".join(eid for eid, f in self.flags.items() if "\\Seen" not in f)]

    def fetch(self, eid, spec):
        self.fetch_modes.append(spec)
        if "PEEK" not in spec:  # what a real server does for RFC822
            self.flags[eid].add("\\Seen")
        msg = EmailMessage()
        msg["From"], msg["Subject"], msg["Message-ID"] = "ayse@example.com", "Toplantı", "<m1@example.com>"
        msg.set_content("Merhaba, salı uygun mu?")
        return "OK", [(b"1 (BODY[] {10}", msg.as_bytes()), b")"]

    def store(self, eid, command, flag):
        assert command == "+FLAGS"
        self.flags[eid].add(flag)
        return "OK", []

    def logout(self):
        pass


def imap_retry_checks():
    FakeBotImap.flags = {b"1": set()}
    calls = []

    def flaky_reply(settings, sender, subject, body):
        calls.append(subject)
        if len(calls) == 1:
            raise RuntimeError("model kapalı")
        return {"should_reply": True, "reply": "Salı uygun.", "model": "fake", "reason": ""}

    real_imap, real_reply = bot_mod.imaplib.IMAP4_SSL, bot_mod.generate_reply
    bot_mod.imaplib.IMAP4_SSL, bot_mod.generate_reply = FakeBotImap, flaky_reply
    store = storage_mod.Storage()
    settings = {**store.get_settings(), "source": "mail", "email": "me@example.com", "app_password": "x", "dry_run": True}
    bot = bot_mod.EmailBot(store)
    try:
        assert bot._check_imap(settings) == 1 and FakeBotImap.flags[b"1"] == set(), "a failed LLM call keeps it unread"
        assert "<m1@example.com>" not in store.get_seen_ids()
        assert bot._check_imap(settings) == 1 and len(calls) == 2, "the next pass must try the same e-mail again"
        assert "\\Seen" in FakeBotImap.flags[b"1"] and "<m1@example.com>" in store.get_seen_ids()
        assert bot._check_imap(settings) == 0 and len(calls) == 2
        FakeBotImap.flags[b"1"].discard("\\Seen")  # handled, but the earlier \\Seen store was lost
        assert bot._check_imap(settings) == 0 and len(calls) == 2 and "\\Seen" in FakeBotImap.flags[b"1"], \
            "an already handled e-mail is marked read instead of being fetched on every pass"
        assert all("PEEK" in mode for mode in FakeBotImap.fetch_modes)
    finally:
        bot_mod.imaplib.IMAP4_SSL, bot_mod.generate_reply = real_imap, real_reply
    print("OK  the IMAP bot reads with BODY.PEEK and retries an e-mail whose LLM call failed")


# ---- A5 ----------------------------------------------------------------------------
class SlowEbay:
    def __init__(self, fail=None):
        self.calls, self.fail, self.lock = 0, fail, threading.Lock()

    def issue_refund(self, *args):
        with self.lock:
            self.calls += 1
        if self.fail:
            raise self.fail
        time.sleep(0.2)
        return {"refundId": "R-1"}

    def send_message(self, conversation_id, text):
        return {}


def refund_race_checks():
    store = storage_mod.Storage()
    base = {"order_id": "O-1", "amount": "12.99", "currency": "GBP", "reason": "ITEM_NOT_RECEIVED", "buyer": "emma_uk",
            "buyer_name": "Emma", "conversation_id": "c-1", "item_title": "Mug"}
    refund = store.add_refund({**base, "status": "pending"})
    fake, results = SlowEbay(), []
    settings = store.get_settings()
    threads = [threading.Thread(target=lambda: results.append(ebay.approve_refund(store, settings, refund["id"], fake)))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert fake.calls == 1, f"issue_refund called {fake.calls} times"
    assert sorted(ok for ok, _ in results) == [False, True] and store.get_refund(refund["id"])["status"] == "refunded"

    broken = store.add_refund({**base, "status": "pending", "order_id": "O-2"})
    ok, message = ebay.approve_refund(store, settings, broken["id"], SlowEbay(fail=ValueError("boom")))
    assert not ok and store.get_refund(broken["id"])["status"] == "failed" and "Seller Hub" in message

    rejected = store.add_refund({**base, "status": "pending", "order_id": "O-3"})
    assert ebay.reject_refund(store, rejected["id"])[0] and not ebay.reject_refund(store, rejected["id"])[0]
    assert not ebay.approve_refund(store, settings, rejected["id"], SlowEbay())[0]
    assert store.transition_refund("yok", "pending", "processing") is None
    print("OK  two approvals of one refund issue it once; an unexpected error ends in 'failed', not 'processing'")


# ---- A6 ----------------------------------------------------------------------------
def atomic_storage_checks():
    store = storage_mod.Storage()
    store.update_settings({"openrouter_api_key": "Sahte-Anahtar-123"})
    with open(storage_mod.SETTINGS_FILE, encoding="utf-8") as f:
        whole = f.read()
    real_dump = json.dump

    def crash(*args, **kwargs):
        raise OSError("disk dolu")

    storage_mod.json.dump = crash
    try:
        store.update_settings({"signature": "yeni"})
        raise AssertionError("the write should have failed")
    except OSError:
        pass
    finally:
        storage_mod.json.dump = real_dump
    with open(storage_mod.SETTINGS_FILE, encoding="utf-8") as f:
        assert f.read() == whole, "a failed write must leave the old file whole"
    assert not [n for n in os.listdir(tmp) if n.endswith(".tmp")], "no temporary file is left behind"

    with open(storage_mod.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write(whole[: len(whole) // 2])  # what a crash mid-write used to leave
    store.update_settings({"signature": "yeni"})
    backups = [n for n in os.listdir(tmp) if n.startswith("settings.json.corrupt-")]
    assert backups, "the broken file must be copied aside before it is overwritten"
    with open(os.path.join(tmp, backups[0]), encoding="utf-8") as f:
        assert "Sahte-Anahtar-123" in f.read()
    with open(storage_mod.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write("{broken")
    for _ in range(5):
        store.get_settings()  # every request reads settings; one broken file must give one copy, not one per read
    assert len([n for n in os.listdir(tmp) if n.startswith("settings.json.corrupt-")]) == len(backups) + 1
    store.update_settings({"signature": "yeni"})
    store.update_settings({"openrouter_api_key": ""})
    print("OK  storage writes are atomic, and a broken JSON file is kept as .corrupt-<time> before any overwrite")


# ---- A7 ----------------------------------------------------------------------------
def host_checks():
    assert client.get("/api/settings", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/channels/cankaya/messages", headers={"host": "evil.example:5050"}).status_code == 400
    assert client.post("/api/settings", json={"ollama_url": "http://evil.example"},
                       headers={"host": "evil.example:5050", "origin": "http://evil.example:5050"}).status_code == 400
    assert app_mod.storage.get_settings()["ollama_url"] != "http://evil.example"
    for host in ("127.0.0.1:5050", "localhost:5050", "testserver"):
        assert client.get("/api/status", headers={"host": host}).status_code == 200
    print("OK  requests for another host name (DNS rebinding) get HTTP 400")


# ---- a: sidebar counts ---------------------------------------------------------------
def counts_checks():
    adapter = app_mod.adapters["trendyol"]
    real, calls = adapter.fetch_unread_messages, []
    adapter.fetch_unread_messages = lambda: calls.append(1) or real()
    app_mod.last_fetch.clear()
    try:
        first = client.get("/api/channels/counts").json()
        second = client.get("/api/channels/counts").json()
        assert len(calls) == 1 and first["counts"] == second["counts"] and set(first["counts"]) >= {"ebay", "trendyol"}
        client.get("/api/channels/trendyol/messages")
        assert len(calls) == 2
        client.get("/api/channels/counts")
        assert len(calls) == 2, "a fresh channel fetch is reused by the counts"
        fetched_at, messages = app_mod.last_fetch["trendyol"]
        app_mod.last_fetch["trendyol"] = (fetched_at - app_mod.COUNTS_TTL_SECONDS - 1, messages)
        client.get("/api/channels/counts")
        assert len(calls) == 3, "an old fetch is refreshed"
    finally:
        adapter.fetch_unread_messages = real
    assert "/api/channels/counts" in HTML and "COUNTS_EVERY_MS" in HTML
    assert "Promise.all(channels.filter" not in HTML, "Yenile must not fetch every channel's list again"
    print("OK  sidebar counts come from one cached endpoint: two calls within the TTL fetch each channel once")


# ---- b: list flags -----------------------------------------------------------------
def flag_checks():
    ebay_flags = {m["id"]: m["flags"] for m in client.get("/api/channels/ebay/messages").json()["messages"]}
    assert ebay_flags["eb-3"]["injection"] and ebay_flags["eb-3"]["requires_approval"]
    assert ebay_flags["eb-2"]["refund"] and not ebay_flags["eb-2"]["injection"]
    ck = {m["id"]: m["flags"] for m in client.get("/api/channels/cankaya/messages").json()["messages"]}
    assert ck["ck-5"]["injection"] and ck["ck-2"]["requires_approval"] and not ck["ck-1"]["requires_approval"]
    assert not any(f["refund"] for f in ck.values()), "a student's 'iptal' or 'gelmedi' is not a refund"
    # the list's flag agrees with the detail pane's verdict, for every sample on every channel
    for channel in ("ebay", "trendyol", "hepsiburada", "amazon", "cankaya"):
        for m in client.get(f"/api/channels/{channel}/messages").json()["messages"]:
            verdict = client.get(f"/api/channels/{channel}/messages/{m['id']}").json()["rules"]
            injection = any(c["key"] == "injection" and c["status"] == "fail" for c in verdict["checks"])
            assert m["flags"]["injection"] == injection, (channel, m["id"])
            if channel == "cankaya" or m["can_reply"]:
                assert m["flags"]["requires_approval"] == verdict["requires_approval"], (channel, m["id"])
    for copy in ("INJECTION_HINTS", "REFUND_HINT", "const FOLD", "const normalise"):
        assert copy not in HTML, copy
    print("OK  list flags (İade, Güvenlik, Onay gerekli) come from rules.py on the server and match the detail pane")


# ---- c: channel-only controls ------------------------------------------------------
def channel_control_checks():
    tab = re.search(r"<button[^>]*id=\"refundsTab\"[^>]*>", HTML).group(0)
    assert 'data-channel="ebay"' in tab
    bot = re.search(r"<div[^>]*id=\"botButtons\"[^>]*>", HTML).group(0)
    assert "cankaya" not in bot and "ebay" in bot and "trendyol" in bot
    assert "Webmail otomatik bot kullanmaz" in HTML and "market: true" in HTML
    print("OK  İadeler, the İade chip and the bot buttons are hidden on the Webmail channel")


# ---- d: demo mode ------------------------------------------------------------------
DEMO_SCRIPT = r"""
import os, sys, tempfile
sys.path.insert(0, sys.argv[1])
import storage
storage.DATA_DIR = tempfile.mkdtemp()
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage, f"{name}_FILE", os.path.join(storage.DATA_DIR, f"{name.lower()}.json"))
from fastapi.testclient import TestClient
import app
c = TestClient(app.app)
assert app.DEMO_MODE
r = c.post("/api/cankaya/disconnect").json()
assert r["ok"] is False and r["message"], r
assert c.post("/api/settings", json={"dry_run": False}).json()["ok"] is False
assert c.get("/api/status", headers={"host": "mailbot-demo.vercel.app"}).status_code == 200
print("demo-ok")
"""


def demo_checks():
    env = {**os.environ, "MAILBOT_DEMO": "1", "MAILBOT_NO_METRICS": "1"}
    done = subprocess.run([sys.executable, "-c", DEMO_SCRIPT, ROOT], capture_output=True, text=True, env=env, timeout=120)
    assert "demo-ok" in done.stdout, done.stdout + done.stderr
    for hook in ("function applyDemo", "DEMO_DISABLED", '"ckDisconnect"', '"sendBtn"', '"toggleBtn"', "Demo: devre dışı",
                 "if (!data.ok) return flash($(\"ckMsg\")"):
        assert hook in HTML, hook
    print("OK  in demo mode the server refuses disconnect and saves; the page disables those buttons")


# ---- e1: contrast ------------------------------------------------------------------
def _luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def contrast_checks():
    light = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", HTML.split(':root[data-theme="dark"]')[0]))
    dark = {**light, **dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", HTML.split(':root[data-theme="dark"]')[1].split("}")[0]))}
    for theme in (light, dark):
        assert contrast(theme["accent-ink"], theme["accent"]) >= 4.5, theme["accent"]
        for surface in ("surface", "surface-2", "surface-3"):
            assert contrast(theme["faint"], theme[surface]) >= 4.5, (theme["faint"], surface)
            assert contrast(theme["muted"], theme[surface]) >= 4.5, (theme["muted"], surface)
    print("OK  buttons, active chips and faint text reach WCAG AA (4.5:1) in both themes")


# ---- e2: screen readers ------------------------------------------------------------
def a11y_checks():
    assert 'role="listbox"' not in HTML and '"role", "option"' not in HTML
    assert HTML.count('aria-live="polite"') >= 8 and 'id="footerMsg" class="msg" role="status"' in HTML
    assert '<span class="sr-only">Okunmadı. </span>' in HTML and ".sr-only {" in HTML
    assert 'aria-current="page"' in HTML and "aria-pressed" in HTML and 'id="dSubject" tabindex="-1"' in HTML
    assert "el.focus(" in HTML and "focusListItem()" in HTML
    print("OK  the list is plain buttons that take focus; unread, current and pressed states and messages are announced")


# ---- INT-1 -------------------------------------------------------------------------
DOTENV_SCRIPT = r"""
import os, sys, tempfile
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.join(sys.argv[1], "tests"))
import storage
storage.DATA_DIR = tempfile.mkdtemp()
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage, f"{name}_FILE", os.path.join(storage.DATA_DIR, f"{name.lower()}.json"))
import live_check
import adapters
a = adapters.CankayaWebmailAdapter(live_check.ReadOnlyStorage())
assert a.box is not None and a.box.address == "deneme@cankaya.edu.tr" and a.box.login == "deneme", vars(a.box)
print("dotenv-ok")
"""


def dotenv_checks():
    path = os.path.join(tempfile.mkdtemp(), ".env")
    with open(path, "w", encoding="utf-8") as f:
        f.write("CANKAYA_EMAIL=deneme@cankaya.edu.tr\nCANKAYA_PASSWORD=Sahte-Sifre-1\nCANKAYA_USERNAME=deneme\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CANKAYA_")}
    env.update(MAILBOT_DOTENV=path, MAILBOT_NO_METRICS="1")
    done = subprocess.run([sys.executable, "-c", DOTENV_SCRIPT, ROOT], capture_output=True, text=True, env=env, timeout=120)
    assert "dotenv-ok" in done.stdout, done.stdout + done.stderr
    print("OK  live_check.py reads the Çankaya account from .env, as the README says")


# ---- INT-2 -------------------------------------------------------------------------
def account_deletion_checks():
    assert client.get("/ebay/account-deletion?challenge_code=abc").status_code == 503, "off until configured"
    token, endpoint = "Sahte-Dogrulama-Anahtari-0123456789abcdef", "https://ornek.example/ebay/account-deletion"
    os.environ["EBAY_VERIFICATION_TOKEN"], os.environ["EBAY_DELETION_ENDPOINT"] = token, endpoint
    real, app_mod.valid_notification = app_mod.valid_notification, lambda *args: True  # the signature: test_ready.py
    try:
        res = client.get("/ebay/account-deletion?challenge_code=a8628072-3d33-45ee-9004-bee86830a22d")
        expected = hashlib.sha256(("a8628072-3d33-45ee-9004-bee86830a22d" + token + endpoint).encode()).hexdigest()
        assert res.status_code == 200 and res.json() == {"challengeResponse": expected}
        assert client.get("/ebay/account-deletion").status_code == 400

        store = app_mod.storage
        store.add_log({"channel": "ebay", "from": "Gone_Buyer", "subject": "x", "snippet": "", "reply_text": "", "status": "sent"})
        store.add_log({"channel": "ebay", "from": "stay_buyer", "subject": "y", "snippet": "", "reply_text": "", "status": "sent"})
        store.add_refund({"buyer": "gone_buyer", "order_id": "O-9", "status": "refunded"})
        notice = {"metadata": {"topic": "MARKETPLACE_ACCOUNT_DELETION"},
                  "notification": {"notificationId": "n-1", "data": {"username": "gone_buyer", "userId": "u1"}}}
        # A browser page on another site (CSRF) sends Origin and is refused; eBay's server sends none.
        res = client.post("/ebay/account-deletion", json=notice, headers={"origin": "https://elsewhere.example"})
        assert res.status_code == 403 and [r for r in store.get_refunds() if r.get("buyer") == "gone_buyer"]
        res = client.post("/ebay/account-deletion", json=notice)
        assert res.status_code == 204, res.text
        assert not [log for log in store.get_logs(channel="ebay") if log["from"].lower() == "gone_buyer"]
        assert [log for log in store.get_logs(channel="ebay") if log["from"] == "stay_buyer"]
        assert not [r for r in store.get_refunds() if r.get("buyer") == "gone_buyer"]
        assert client.post("/ebay/account-deletion", json={"notification": {}}).status_code == 400
        with open(os.path.join(tmp, "events.jsonl"), encoding="utf-8") as f:
            assert "gone_buyer" not in f.read().lower()
    finally:
        app_mod.valid_notification = real
        os.environ["EBAY_VERIFICATION_TOKEN"] = os.environ["EBAY_DELETION_ENDPOINT"] = ""
    print("OK  eBay account deletion: the challenge hash is right and a notice purges that buyer's logs and refunds")


# ---- INT-3 -------------------------------------------------------------------------
def expired_token_checks():
    body = b'{"error":"invalid_grant","error_description":"the provided authorization refresh token is invalid"}'

    def refuse(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, __import__("io").BytesIO(body))

    real = ebay.urllib.request.urlopen
    ebay.urllib.request.urlopen = refuse
    ebay._token_cache.clear()
    try:
        ebay.EbayClient({"ebay_client_id": "id", "ebay_client_secret": "s", "ebay_refresh_token": "old"})._access_token()
        raise AssertionError("an expired token must raise")
    except ebay.EbayError as e:
        assert "süresi dolmuş" in str(e) and "ebay_setup.py" in str(e) and "invalid_grant" in str(e)
    finally:
        ebay.urllib.request.urlopen = real

    store = storage_mod.Storage()
    store.update_settings({"ebay_refresh_token": "v^1.1#token-A"})
    saved = store.get_settings()["ebay_refresh_token_saved_at"]
    assert saved and datetime.fromisoformat(saved) > datetime.now() - timedelta(minutes=1)
    store.update_settings({"ebay_refresh_token": ""})  # an empty secret keeps the saved one and its date
    assert store.get_settings()["ebay_refresh_token_saved_at"] == saved
    settings = store.get_settings()
    assert ebay.refresh_token_warning(settings) == ""
    old = {**settings, "ebay_refresh_token_saved_at": (datetime.now() - timedelta(days=530)).isoformat()}
    assert "18 ayda" in ebay.refresh_token_warning(old)
    print("OK  an expired eBay refresh token gives a Turkish how-to; a token older than 17 months is warned about")


# ---- INT-4 -------------------------------------------------------------------------
def test_environment_checks():
    hosts = []

    def record(status):
        def handle(request):
            hosts.append(request.url.host)
            return httpx.Response(status, json={"content": [], "data": []})
        return httpx.MockTransport(handle)

    base = {"trendyol_seller_id": "1", "trendyol_api_key": "k", "trendyol_api_secret": "s",
            "hepsiburada_merchant_id": "m", "hepsiburada_password": "p", "hepsiburada_user_agent": "dev"}
    for env, host in (("stage", "stageapigw.trendyol.com"), ("production", "apigw.trendyol.com")):
        hosts.clear()
        marketplaces.TrendyolClient({**base, "trendyol_env": env}, record(200)).questions()
        assert hosts == [host], (env, hosts)
    for env, suffix in (("sit", "-sit.hepsiburada.com"), ("production", ".hepsiburada.com")):
        hosts.clear()
        hb = marketplaces.HepsiburadaClient({**base, "hepsiburada_env": env}, record(200))
        hb.questions()
        hb.claims()
        assert hosts and all(h.endswith(suffix) for h in hosts) and (env == "sit") == all("-sit" in h for h in hosts), hosts
    for cls, env, words in ((marketplaces.TrendyolClient, {"trendyol_env": "stage"}, "IP"),
                            (marketplaces.HepsiburadaClient, {"hepsiburada_env": "sit"}, "SIT"),
                            (marketplaces.TrendyolClient, {}, "anahtar")):
        try:
            cls({**base, **env}, record(401)).questions()
            raise AssertionError("401 must raise")
        except marketplaces.MarketplaceError as e:
            assert words in str(e) and "(HTTP 401)" in str(e), str(e)
            assert words in metrics.short_detail(str(e)), "the hint must survive the short detail"
    print("OK  Trendyol STAGE and Hepsiburada SIT hit their own hosts; a 401/403 says what that environment needs")


# ---- INT-6 -------------------------------------------------------------------------
LOGINS = {"imap": [], "smtp": [], "refuse": False}


class LoginImap:
    def __init__(self, host, port, ssl_context=None, timeout=None):
        pass

    def login(self, user, password):
        LOGINS["imap"].append(user)
        if LOGINS["refuse"]:
            raise imaplib.IMAP4.error("bad")

    def select(self, box, readonly=False):
        return "OK", [b"0"]

    def uid(self, command, *args):
        return "OK", [b""]

    def logout(self):
        pass


class LoginSmtp:
    sent = []

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        LOGINS["smtp"].append(user)

    def send_message(self, message):
        self.sent.append(message)


def login_name_checks():
    ck = adapters_mod.CankayaWebmailAdapter(app_mod.storage, LoginImap, LoginSmtp)
    status = ck.connect("ad.soyad@cankaya.edu.tr", "Sahte-Sifre-9", "ad.soyad")
    assert status["mode"] == "live" and LOGINS["imap"] == ["ad.soyad"]
    assert app_mod.storage.get_settings()["webmail_username"] == "ad.soyad"
    ck.send_new("ogrenci@cankaya.edu.tr", "Duyuru", "Metin", dry_run=False)
    assert LOGINS["smtp"] == ["ad.soyad"] and LoginSmtp.sent[-1]["From"] == "ad.soyad@cankaya.edu.tr"

    LOGINS.update(imap=[], refuse=True)
    status = ck.connect("ad.soyad@cankaya.edu.tr", "Sahte-Sifre-9", "")
    ck.fetch_unread_messages()
    assert LOGINS["imap"] == ["ad.soyad"], "a refresh must not repeat a rejected login"
    assert status["mode"] == "mock" and "tam e-posta" in status["detail"] and "Sahte-Sifre" not in str(status)
    LOGINS.update(imap=[], smtp=[], refuse=False)
    status = ck.connect("c1234567@stundent.cankaya.edu.tr", "pw", "")
    ck.fetch_unread_messages()
    assert status["mode"] == "mock" and "@student.cankaya.edu.tr" in status["detail"]
    assert not LOGINS["imap"] and ck.box is None
    assert app_mod.storage.get_settings()["webmail_email"] == "ad.soyad@cankaya.edu.tr"
    student = "c1234567@student.cankaya.edu.tr"
    status = ck.connect(student, "pw", "")
    assert status["mode"] == "live" and ck.box.host == "student.cankaya.edu.tr"
    ck.send_new("hoca@cankaya.edu.tr", "Ders", "Metin", dry_run=False)
    assert LOGINS["imap"] == LOGINS["smtp"] == ["c1234567"] and LoginSmtp.sent[-1]["From"] == student
    assert ck._mailbox(student, "pw", student).login == student
    LOGINS.update(imap=[], refuse=False)

    real = app_mod.adapters["cankaya"]
    app_mod.adapters["cankaya"] = ck
    try:
        client.post("/api/cankaya/connect", json={"email": "ad.soyad@cankaya.edu.tr", "password": "pw", "username": "ad.soyad"})
        assert LOGINS["imap"] == ["ad.soyad"]
        client.post("/api/cankaya/disconnect")
    finally:
        app_mod.adapters["cankaya"] = real
    app_mod.storage.update_settings({"webmail_username": ""})
    assert 'id="webmail_username"' in HTML
    print("OK  the webmail login name can differ from the e-mail address; From stays the address; one attempt only")


def nested_reply_checks():
    import llm
    raw = '{"reply": "{\\"reply\\": \\"Dear Emma, thank you.\\", \\"language\\": \\"en\\"}", "needs_approval": true}'
    data = llm.parse_json(raw)
    assert data["reply"] == "Dear Emma, thank you.", data
    assert data["needs_approval"] is True and data["language"] == "en", data
    plain = llm.parse_json('{"reply": "{not json} but text"}')
    assert plain["reply"] == "{not json} but text", plain
    assert llm.parse_json('{"reply": "Merhaba"}')["reply"] == "Merhaba"
    # Seen with qwen3.5:4b on 11 Dec 2026: an answer, a stray </think>, then the final answer.
    twice = '{"reply": "draft one"}\n</think>\n\n{"reply": "Dear Emma, final.", "needs_approval": true}'
    assert llm.parse_json(twice) == {"reply": "Dear Emma, final.", "needs_approval": True}, llm.parse_json(twice)
    assert llm.parse_json('Sure! {"reply": "A"} and {"reply": "B"}')["reply"] == "A"
    assert llm.parse_json("no json here") is None and llm.parse_json('{"a": 1') is None
    # A reply that itself mentions </think> still parses as a whole.
    tag = '{"should_reply": true, "reply": "Close it with </think> please."}'
    assert llm.parse_json(tag) == {"should_reply": True, "reply": "Close it with </think> please."}, llm.parse_json(tag)
    # A broken answer must not turn into its nested "refund" object (eBay would then skip the message silently).
    cut = '{"should_reply": true, "refund": {"recommend": true, "reason": "ITEM_NOT_RECEIVED"}, "reply": "Dear Emma'
    quote = '{"should_reply": true, "reply": "He said "hi"", "refund": {"recommend": true, "reason": "OTHER"}}'
    assert llm.parse_json(cut) is None and llm.parse_json(quote) is None, (llm.parse_json(cut), llm.parse_json(quote))
    assert llm._parse_decision(cut)["reason"] == llm.PARSE_FAILED
    # Seen with qwen3.5:4b on 23 Dec 2026: no quotes round the key. The raw text became the draft.
    bare = llm.parse_json('{reply: "Dear Emma,\\n\\nso sorry, reply: soon.", needs_approval: true}')
    assert bare == {"reply": "Dear Emma,\n\nso sorry, reply: soon.", "needs_approval": True}, bare
    real, llm._call_ollama = llm._call_ollama, lambda *args, **kwargs: '{"reply": "Dear Emma'
    try:
        assert llm.local_draft({}, "s", "u", "yedek") == ("yedek", "offline-dummy", True), "broken JSON is never a draft"
        assert "bozuk JSON" in llm.local_errors()[0][1]
    finally:
        llm._call_ollama = real
    print("OK  nested, doubled or unquoted JSON answers parse; broken JSON never becomes a draft")


def main():
    nested_reply_checks()
    invented_decision_checks()
    missing_model_checks()
    imap_retry_checks()
    refund_race_checks()
    atomic_storage_checks()
    host_checks()
    counts_checks()
    flag_checks()
    channel_control_checks()
    demo_checks()
    contrast_checks()
    a11y_checks()
    dotenv_checks()
    account_deletion_checks()
    expired_token_checks()
    test_environment_checks()
    login_name_checks()
    print("ALL FIX TESTS PASSED")


if __name__ == "__main__":
    main()
