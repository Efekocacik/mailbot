"""Review fixes for RAG, offline: history keyed on a unique customer id (never a masked or shared name), BM25
prefix collisions and the hybrid one-word rule, number/date/currency checks, password masking, retention when
history is off, message-time stamps, upload channel and overwrite, deletable flags, eBay account deletion of
history, the marketplace auto-path warning, and the page's lone source note / refresh after saving.
Retrieval runs in BM25 mode (MAILBOT_RAG_OFFLINE) or with a fake embedding: no Ollama is reached.

Run: .venv/bin/python3 tests/test_rag_fixes.py
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from datetime import datetime, timedelta

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["MAILBOT_RAG_OFFLINE"] = "1"
for name in ("CANKAYA_EMAIL", "CANKAYA_PASSWORD", "MAILBOT_DEMO", "MAILBOT_NO_METRICS"):
    os.environ.pop(name, None)

import storage as storage_mod  # noqa: E402

tmp = tempfile.mkdtemp()
storage_mod.DATA_DIR = tmp
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage_mod, f"{name}_FILE", os.path.join(tmp, f"{name.lower()}.json"))

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.embeddings import Embeddings  # noqa: E402

import adapters as adapters_mod  # noqa: E402
import app as app_mod  # noqa: E402
import llm  # noqa: E402
import rag  # noqa: E402
import tones  # noqa: E402

client = TestClient(app_mod.app)


def no_network(*_a, **_k):
    raise AssertionError("tests must not reach Ollama")


llm.ollama_models = no_network


class RandomEmbedding(Embeddings):
    """Deterministic pseudo-random vectors per text (DeterministicFakeEmbedding needs numpy, which is not installed):
    unrelated texts get a cosine near 0, so only BM25 can admit a hit."""

    def __init__(self, size=256):
        self.size = size

    def _vec(self, text):
        import hashlib
        import random

        rnd = random.Random(hashlib.sha256(text.encode("utf-8")).hexdigest())
        return [rnd.gauss(0, 1) for _ in range(self.size)]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def settings(**patch):
    app_mod.storage.update_settings(patch)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def b64(data):
    return base64.b64encode(data).decode()


# ---- 1 -----------------------------------------------------------------------------
class StubTrendyol:
    """Trendyol's Q&A and claims as the API returns them: userName is masked and the same for many buyers."""

    def __init__(self, questions, claims=()):
        self._q, self._c = questions, list(claims)

    def questions(self):
        return self._q

    def claims(self):
        return self._c


def person_isolation_checks():
    rag.get_history().clear()
    settings(history_enabled=True, rag_enabled=True)
    now_ms = int(time.time() * 1000)
    ty = adapters_mod.TrendyolAdapter(app_mod.storage)
    stub = StubTrendyol([
        {"id": 1, "customerId": 111, "userName": "A*** K***", "productName": "Kupa", "creationDate": now_ms - 7200_000,
         "text": "Siparişim 10984 adresim Çankaya Sk. No 5 Ankara, telefonum 0555 111 22 33, kupa ne zaman gelir?"},
        {"id": 2, "customerId": 222, "userName": "A*** K***", "productName": "Kupa", "creationDate": now_ms - 3600_000,
         "text": "Kupa ne zaman kargoya verilir?"},
        {"id": 3, "customerId": 111, "userName": "A*** K***", "productName": "Kupa", "creationDate": now_ms,
         "text": "Kupa siparişim hâlâ gelmedi"},
        {"id": 4, "userName": "B*** C***", "productName": "Kupa", "creationDate": now_ms, "text": "Kupa rengi?"}],
        [{"claimId": "c1", "orderNumber": "10984", "customerFirstName": "", "customerLastName": "",
          "claimDate": now_ms, "items": []}])
    ty.client = lambda: stub
    first, second, again, anonymous, claim = ty.live_messages()
    assert first.sender == second.sender == "A*** K***", "the display sender is unchanged"
    assert first.meta["person_id"] == "111" and second.meta["person_id"] == "222" and anonymous.meta["person_id"] == ""
    assert ty.remember(first, "in") and ty.remember(first, "out", "Kupanız 2 gün içinde kargoda.")
    ctx = ty.rag_context(second, adapters_mod.ContextData({}))
    assert ctx["history"] == [], "customer 222 never sees customer 111's order, address or phone"
    assert "10984" not in rag.format_sources(ctx) and "0555" not in rag.format_sources(ctx)
    ctx = ty.rag_context(again, adapters_mod.ContextData({}))
    assert {h["message_id"] for h in ctx["history"]} == {"q-1"}, "the same customer id still sees its own history"
    # No unique id (a question without customerId, a claim with no customer id): nothing stored or searched.
    assert not ty.remember(anonymous, "in") and not ty.remember(claim, "in")
    assert ty.rag_context(anonymous, adapters_mod.ContextData({}))["history"] == []
    # Masked names and channel placeholders are never a person key, wherever they come from.
    for shared in ("A*** K***", "Trendyol müşterisi", "Hepsiburada müşterisi", "eBay alıcısı"):
        assert rag.person_key(shared) == "" and rag.person_hash(shared) == ""
        assert not rag.get_history().record("trendyol", shared, "in", "x", "s", "metin")
    assert rag.person_key("Ayşe <AYSE@example.com>") == "ayse@example.com" and rag.person_key("111") == "111"
    # Hepsiburada: questions keyed on customerId (as before), claims only with a customer id.
    hb = adapters_mod.HepsiburadaAdapter(app_mod.storage)
    hb.client = lambda: types.SimpleNamespace(
        questions=lambda: [{"issueNumber": 5, "customerId": "guid-1", "lastContent": "Kargom nerede?",
                            "createdAt": datetime.now().isoformat()}],
        claims=lambda: [{"number": "CLM-1", "customerName": "Elif Arslan", "explanation": "Bozuk"}])
    question, hb_claim = hb.live_messages()
    assert hb.history_message(question)["sender"] == "guid-1" and hb.history_message(hb_claim)["sender"] == ""
    # Samples and e-mail channels keep their unique sender as the key.
    sample = app_mod.adapters["trendyol"].get_message("ty-1")
    assert app_mod.adapters["trendyol"].history_message(sample)["sender"] == "ayse_k"
    rag.get_history().clear()
    print("OK  history person: Trendyol/Hepsiburada keyed on customerId; a masked 'A*** K***' or 'müşterisi' "
          "placeholder is never stored or searched, so one buyer's order/address never reaches another")


# ---- 2 -----------------------------------------------------------------------------
PREFIX_CORPUS = {
    "siparis.md": "---\ntitle: Sipariş\nchannels: trendyol\n---\n# Sipariş\n\nSipariş bilgilendirme e-postası "
                  "kargoya verilince gönderilir.\n",
    "kargo.md": "---\ntitle: Kargo\nchannels: trendyol\n---\n# Kargo\n\nKargo bilgilendirmesi SMS ile yapılır.\n",
    "iade.md": "---\ntitle: İade\nchannels: trendyol\n---\n# İade edilemeyen ürünler\n\nAmbalajı açılmış kulaklık "
               "ve hijyen ürünleri iade edilemez.\n",
}


def prefix_checks():
    base = tempfile.mkdtemp(dir=tmp)
    for name, text in PREFIX_CORPUS.items():
        write(os.path.join(base, name), text)
    bm25_kb = rag.KnowledgeBase(dirs=[(base, "kb")], index_dir=os.path.join(base, "i1"), settings={})
    bm25_kb.refresh(force=True)
    bm = bm25_kb._bm25
    groups = rag.query_groups("Bilgisayarım açılmıyor")
    computer = next(g for g in groups if ("s:bilgisayar", 1.0) in g)
    assert "p:bilgi" in bm.df and "s:bilgisayar" not in bm.df
    assert bm._group_weight(computer) == bm.idf("\0unseen"), "a prefix match never lowers an unseen word's weight"
    for question in ("Bilgisayarım açılmıyor", "Bilgisayarım açılmıyor, ne yapmalıyım?"):
        assert bm25_kb.search(question, "trendyol")["hits"] == [], question
    assert bm25_kb.search("Kulaklığım açılmıyor", "trendyol")["hits"][0]["title"] == "İade", "two real words still match"
    # Hybrid: random fake vectors (cosine ~0), so only BM25 can admit a hit; one shared word is not enough.
    hybrid = rag.KnowledgeBase(dirs=[(base, "kb")], index_dir=os.path.join(base, "i2"),
                               embeddings=RandomEmbedding(), settings={})
    assert hybrid.search("açılmış", "trendyol", mode="bm25")["hits"], "BM25 alone admits a one-word full match"
    single = hybrid.search("açılmış", "trendyol")
    assert single["mode"] == "hybrid" and single["hits"] == [], "hybrid: one word and an unrelated meaning is no hit"
    pair = hybrid.search("Kulaklığım açılmıyor", "trendyol")
    assert pair["mode"] == "hybrid" and pair["hits"] and pair["hits"][0]["title"] == "İade", pair
    assert hybrid.search("Bilgisayarım açılmıyor", "trendyol")["hits"] == []
    rows = bm.score_detail(rag.query_groups("Kulaklığım açılmıyor"))
    assert rows and rows[0][3] == 2 and bm.score(rag.query_groups("Kulaklığım açılmıyor"))[0] == rows[0][:3]
    print("OK  relevance: 'Bilgisayarım açılmıyor' no longer borrows 'bilgilendirme''s weight via p:bilgi; in hybrid "
          "a BM25-only hit needs two words or a cosine of 0.45")


# ---- 3 -----------------------------------------------------------------------------
def fact_checks():
    kargo = open(os.path.join(rag.KNOWLEDGE_DIR, "kargo.md"), encoding="utf-8").read()
    shipping = open(os.path.join(rag.KNOWLEDGE_DIR, "shipping.md"), encoding="utf-8").read()
    products = open(os.path.join(rag.KNOWLEDGE_DIR, "urunler.csv"), encoding="utf-8").read()
    # Ranges: each end is allowed on its own.
    assert rag.unsupported_facts("Kargonuz 2 ila 4 iş günü içinde teslim edilir.", ["Teslimat 2-4 iş günü sürer."]) == []
    assert rag.unsupported_facts("Kargonuz 2 ila 4 iş günü içinde teslim edilir.", [kargo]) == []
    assert rag.unsupported_facts("International delivery takes 7 to 14 working days.", ["7-14 working days"]) == []
    assert rag.unsupported_facts("International delivery takes 7 to 14 working days.", [shipping]) == []
    assert rag.unsupported_facts("Teslimat 2 ila 5 gün.", ["Teslimat 2-4 iş günü sürer."]) == ["5"]
    # Prices: Turkish and plain forms of the same amount.
    for reply in ("Cam saklama kabı setinin fiyatı 1.250,00 TL.", "Fiyatı 1250 TL.", "Fiyatı 1.250 TL.", "1250,00 TL"):
        assert rag.unsupported_facts(reply, [products]) == [], reply
    assert rag.unsupported_facts("Fiyatı 1.251,00 TL.", [products]) == ["1.251,00 TL"]
    assert rag.unsupported_facts("Fiyatı 389,90 TL", ["Fiyat: 389.90 TL"]) == []
    assert rag.unsupported_facts("Bizi 0800 numarasından arayın.", ["800 TL"]) == ["0800"], "a leading zero is a code"
    # Wrong year, wrong currency.
    assert rag.unsupported_facts("Your order will arrive on 29 November 2027.", ["order shipped 2026-11-29"]) == \
        ["29 November 2027"]
    assert rag.unsupported_facts("It left on 29 November 2026.", ["order shipped 2026-11-29"]) == []
    assert rag.unsupported_facts("It left on 29 November.", ["order shipped 2026-11-29"]) == []
    assert rag.unsupported_facts("Fiyatı 389.90 GBP", ["Fiyat: 389.90 TL"]) == ["389.90 GBP"]
    assert rag.unsupported_facts("£12.99", [{"total": "12.99", "currency": "GBP"}]) == [], "a bare amount covers it"
    assert rag._num_value("1.250,00".replace(",", ".")) == "1250" and rag._num_value("10:30") is None
    print("OK  unsupported_facts: '2 ila 4' / '7 to 14' within a 2-4 range, 1.250,00 TL == 1250 TL == 1250.00 TL; "
          "a wrong year or currency is flagged")


def ordinal_checks():
    # Seen with the real model: the product card says "üst raf", the draft said "üçüncü raf".
    card = "Seramik Kupa Seti: Bulaşık makinesinde yıkanabilir (üst raf önerilir)."
    assert rag.unsupported_facts("Kupalar bulaşık makinesinde yıkanabilir (üçüncü raf önerilir).", [card]) == ["üçüncü"]
    assert rag.unsupported_facts("Kupalar bulaşık makinesinde yıkanabilir (üst raf önerilir).", [card]) == []
    assert rag.unsupported_facts("This is the third reminder.", ["third reminder"]) == []
    assert rag.unsupported_facts("Please use the top rack, as the fifth rule says.", ["Use the top rack."]) == ["fifth"]
    # A tone rewrite may not change an ordinal either; everyday "first"/"second" are not facts.
    assert tones.guard_problems("Kargonuz üçüncü gün çıkar.", "Kargonuz beşinci gün çıkar.")
    assert tones.guard_problems("First, thank you.", "Thank you.") == []
    print("OK  ordinals: 'üçüncü raf' against a card saying 'üst raf' is flagged; ordinals are kept by the tone guard")


# ---- 4 -----------------------------------------------------------------------------
def secret_checks():
    cases = {
        "Şifrem 482913, giriş yapamıyorum": "Şifrem ***, giriş yapamıyorum",
        "password is: hunter2": "password is: ***",
        "şifremi değiştirdim yeni şifre Kedi.2024 oldu": "şifremi değiştirdim yeni şifre *** oldu",
        "Pin kodu 4321": "Pin kodu ***",
        "pass: hunter2": "pass: ***",
        "pwd: hunter2": "pwd: ***",
        "PIN: 1234": "PIN: ***",
        "doğrulama kodu 556677 geldi": "doğrulama kodu *** geldi",
        "şifre olarak abc kullandım": "şifre olarak *** kullandım",
        "my password is hunter22.": "my password is ***",
    }
    for text, expected in cases.items():
        assert rag.mask_secrets(text) == expected, (text, rag.mask_secrets(text))
    for kept in ("şifremi unuttum", "şifremi değiştirdim.", "Şifre sıfırlama linki gelmedi", "passport: X123",
                 "Takip AB123456789GB, tutar 12.99", "Siparişim 10984 nerede?"):
        assert rag.mask_secrets(kept) == kept, kept
    path = os.path.join(tmp, "hist-secret", "history.jsonl")
    store = rag.HistoryStore(path=path, secrets_fn=lambda: [])
    store.record("cankaya", "ogrenci@example.com", "in", "m1", "Giriş", "Hocam Şifrem 482913, giriş yapamıyorum")
    assert "482913" not in open(path, encoding="utf-8").read()
    print("OK  secrets: 'Şifrem 482913', 'password is: x', 'yeni şifre Kedi.2024', 'Pin kodu 4321', 'pass:/pwd:' are "
          "masked before history.jsonl; plain sentences are left alone")


# ---- 5 -----------------------------------------------------------------------------
def retention_checks():
    now = [datetime(2026, 12, 1, 12, 0, 0)]
    path = os.path.join(tmp, "hist-ret", "history.jsonl")
    store = rag.HistoryStore(path=path, clock=lambda: now[0], secrets_fn=lambda: [])
    assert store.record("trendyol", "ayse_k", "in", "q1", "Kupa", "Kupa nerede?")
    now[0] = datetime(2027, 2, 1, 12, 0, 0)
    message = {"id": "q2", "sender": "ayse_k", "subject": "Kupa", "body": "Kupa nerede?"}
    real = rag.get_history
    rag.get_history = lambda: store
    try:
        assert not rag.remember({"history_enabled": False, "history_days": 30}, "trendyol", message)
    finally:
        rag.get_history = real
    assert open(path, encoding="utf-8").read() == "", "history off: old entries are still deleted on time"
    now[0] = datetime(2026, 12, 1, 12, 0, 0)
    store.record("trendyol", "ayse_k", "in", "q1", "Kupa", "Kupa nerede?")
    now[0] = datetime(2027, 2, 1, 12, 0, 0)
    off = rag.build_context("trendyol", message, None, {"history_enabled": False, "rag_enabled": False}, None, store)
    assert off["history"] == [] and open(path, encoding="utf-8").read() == ""
    now[0] = datetime(2026, 12, 1, 12, 0, 0)
    store.record("trendyol", "ayse_k", "in", "q1", "Kupa", "Kupa nerede?")
    now[0] = datetime(2027, 2, 1, 12, 0, 0)
    assert rag.prune_history({"history_days": 30}, store) == 1 and rag.prune_history({}, store) == 0
    # The app prunes at start-up and the bot on every pass.
    app_src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    bot_src = open(os.path.join(ROOT, "bot.py"), encoding="utf-8").read()
    assert "rag.prune_history(storage.get_settings())" in app_src and "rag.prune_history(settings)" in bot_src
    print("OK  retention: history_days is applied with history off too (remember, build_context, start-up, bot loop)")


def timestamp_checks():
    now = [datetime(2026, 12, 13, 12, 0, 0)]
    path = os.path.join(tmp, "hist-ts", "history.jsonl")
    store = rag.HistoryStore(path=path, clock=lambda: now[0], secrets_fn=lambda: [])
    # Stamped with when the person wrote it, in any of the formats the channels send.
    assert store.record("trendyol", "zeynep_s", "in", "a", "s", "metin", ts="2026-12-10T08:30:00")
    assert store.record("ebay", "mug_fan", "in", "b", "s", "text", ts="2026-12-11T10:00:00.000Z")
    assert store.record("cankaya", "x@example.com", "in", "c", "s", "metin", ts="Wed, 09 Dec 2026 09:15:00 +0000")
    assert store.record("amazon", "y@example.com", "in", "d", "s", "text", ts="not a date")
    assert store.record("trendyol", "zeynep_s", "in", "e", "s", "metin", ts="2027-05-01T00:00:00")
    entries = {e["message_id"]: e["ts"] for e in store._read()}
    assert entries["a"] == "2026-12-10T08:30:00" and entries["b"].startswith("2026-12-11")
    assert entries["c"].startswith("2026-12-09") and entries["d"] == "2026-12-13T12:00:00"
    assert entries["e"] == "2026-12-13T12:00:00", "a time in the future is clamped to now"
    # Reopening keeps the first stamp, so retention never restarts; a message older than the window is not kept.
    now[0] = datetime(2026, 12, 20, 12, 0, 0)
    assert store.record("trendyol", "zeynep_s", "in", "a", "s", "metin (yeniden açıldı)")
    assert next(e for e in store._read() if e["message_id"] == "a")["ts"] == "2026-12-10T08:30:00"
    assert not store.record("cankaya", "x@example.com", "in", "old", "s", "eski", ts="2026-09-01T10:00:00")
    assert not any(e["message_id"] == "old" for e in store._read())
    # Through the app: opening a sample message stores its received_at, not the time it was opened.
    rag.get_history().clear()
    settings(history_enabled=True)
    ty = app_mod.adapters["trendyol"]
    received = ty.get_message("ty-1").received_at
    client.get("/api/channels/trendyol/messages/ty-1")
    client.get("/api/channels/trendyol/messages/ty-1")
    stored = [e for e in rag.get_history()._read() if e["message_id"] == "ty-1"]
    assert len(stored) == 1 and stored[0]["ts"] == received, (stored, received)
    rag.get_history().clear()
    print("OK  history time: the message's own received_at (ISO, Z, e-mail Date), clamped to now; a reopen keeps the "
          "first stamp; a message older than history_days is not stored")


# ---- 6 -----------------------------------------------------------------------------
def upload_checks():
    rag._kb = None
    upload = os.path.join(tmp, "knowledge")
    kargo = open(os.path.join(rag.KNOWLEDGE_DIR, "kargo.md"), "rb").read()
    res = client.post("/api/rag/documents", json={"name": "kargo.md", "channel": "ebay", "content_b64": b64(kargo)}).json()
    assert res["ok"] and res["name"] == "ebay/kargo.md" and res["overwritten"] is False, res
    listed = {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"]}
    assert listed["ebay/kargo.md"]["channels"] == ["ebay"], "the channel picked at upload wins over channels: in the file"
    hits = client.post("/api/rag/search", json={"query": "Kargo kaç günde çıkar?", "channel": "ebay"}).json()["hits"]
    assert any(h["source"] == "data/knowledge/ebay/kargo.md" for h in hits), hits
    # CSV: the folder wins over a row's channel column too.
    csv_text = "sku,name,channel,price\nX-1,Deneme,trendyol,10 TL\n".encode()
    res = client.post("/api/rag/documents", json={"name": "liste.csv", "channel": "amazon", "content_b64": b64(csv_text)}).json()
    assert res["ok"] and {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"]}["amazon/liste.csv"][
        "channels"] == ["amazon"]
    # Without a channel folder the file's own channels: line still decides.
    res = client.post("/api/rag/documents", json={"name": "kargo2.md", "content_b64": b64(kargo)}).json()
    listed = {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"]}
    assert listed["kargo2.md"]["channels"] == ["trendyol", "hepsiburada", "amazon"]
    # Same name again: replaced, and the answer says so.
    first = client.post("/api/rag/documents", json={"name": "iade.md", "content_b64": b64(b"# Iade\n\nfirst")}).json()
    second = client.post("/api/rag/documents", json={"name": "iade.MD", "content_b64": b64(b"# Iade\n\nsecond")}).json()
    assert first["overwritten"] is False and second["ok"] and second["overwritten"] is True
    assert "mevcut belge değiştirildi" in second["message"] and "değiştirildi" not in first["message"]
    assert open(os.path.join(upload, "iade.md"), encoding="utf-8").read().endswith("second")
    info = {}
    assert rag.save_upload("iade.md", b"third", "", info)[0] == "iade.md" and info == {"overwritten": True}
    # Files placed by hand that the delete route cannot remove do not offer 'Sil'.
    for name in ("Fiyat (yeni).md", "Rehber.markdown", os.path.join("docs", "a.md")):
        write(os.path.join(upload, name), "# Not\n\nmetin")
    listed = {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"] if d["origin"] == "uploaded"}
    for name in ("Fiyat (yeni).md", "Rehber.markdown", "docs/a.md"):
        assert listed[name]["deletable"] is False, name
    for name in ("ebay/kargo.md", "iade.md", "kargo2.md", "amazon/liste.csv"):
        assert listed[name]["deletable"] is True, name
        assert client.delete("/api/rag/documents/" + name.replace("/", "%2F")).json()["ok"], name
    shutil.rmtree(upload, ignore_errors=True)
    rag._kb = None
    print("OK  uploads: the picked channel wins over channels:/CSV column, a same-name upload reports "
          "overwritten, 'Sil' only where the delete route can act")


# ---- 7 -----------------------------------------------------------------------------
def account_deletion_checks():
    rag.get_history().clear()
    settings(history_enabled=True)
    hist = rag.get_history()
    hist.record("ebay", "Gone_Buyer", "in", "m1", "Mug", "My address is 5 High St, where is my mug?")
    hist.record("ebay", "gone_buyer", "out", "m1", "Mug", "It ships tomorrow.")
    hist.record("ebay", "stay_buyer", "in", "m2", "Mug", "Is it dishwasher safe?")
    hist.record("trendyol", "gone_buyer", "in", "t1", "Kupa", "Başka kanal")
    os.environ["EBAY_VERIFICATION_TOKEN"], os.environ["EBAY_DELETION_ENDPOINT"] = "tok-0123456789", "https://x.example/d"
    real, app_mod.valid_notification = app_mod.valid_notification, lambda *args: True  # the signature: test_ready.py
    try:
        notice = {"notification": {"notificationId": "n-1", "data": {"username": "gone_buyer", "userId": "u1"}}}
        assert client.post("/ebay/account-deletion", json=notice).status_code == 204
    finally:
        app_mod.valid_notification = real
        os.environ["EBAY_VERIFICATION_TOKEN"] = os.environ["EBAY_DELETION_ENDPOINT"] = ""
    left = hist._read()
    assert not [e for e in left if e["channel"] == "ebay" and e["person"] == rag.person_hash("gone_buyer")]
    assert [e for e in left if e["person"] == rag.person_hash("stay_buyer")]
    assert [e for e in left if e["channel"] == "trendyol"], "only eBay's history goes with the eBay account"
    with open(os.path.join(tmp, "events.jsonl"), encoding="utf-8") as f:
        event = [json.loads(line) for line in f if '"account_deletion"' in line][-1]
    assert event["history"] == 2 and event["logs"] == 0 and "gone_buyer" not in json.dumps(event).lower()
    hist.clear()
    print("OK  eBay account deletion also removes that buyer's eBay history (count only in the event)")


# ---- 8 -----------------------------------------------------------------------------
class AutoTrendyol(adapters_mod.TrendyolAdapter):
    live = True

    def __init__(self, storage, message, draft):
        super().__init__(storage)
        self._message, self._draft = message, draft

    def fetch_unread_messages(self):
        return [self._message]

    def fetch_context(self, message_id):
        return adapters_mod.ContextData({})

    def evaluate_rules(self, message, context):
        return types.SimpleNamespace(requires_approval=False)

    def draft(self, message, context, mode="auto", template_id="", **options):
        return dict(self._draft)

    def send_reply(self, message_id, reply_text, dry_run=True):
        return adapters_mod.SendStatus(True, "simulated", "örnek gönderim")


def auto_note_checks():
    settings(trendyol_auto_reply=True, history_enabled=False)
    message = adapters_mod.MessageContext(id="q-900", channel="trendyol", sender="A*** K***", sender_name="A*** K***",
                                          subject="Soru-Cevap: Kupa", body="Kupa kaç günde gelir?",
                                          received_at=datetime.now().isoformat(timespec="seconds"), kind="question",
                                          meta={"question_id": 900, "person_id": "900"})
    draft = {"text": "Kupanız 9 gün içinde gelir.", "model": "fake", "simulated": False, "source": "llm",
             "note": "", "unsupported_facts": ["9"], **{"sources": rag.no_sources()["sources"]}}
    assert AutoTrendyol(app_mod.storage, message, draft).process_new() == 1
    log = app_mod.storage.get_logs(channel="trendyol")[0]
    assert log["reason"].startswith("örnek gönderim") and "Kaynakta olmayan bilgi: 9" in log["reason"], log
    clean = dict(draft, unsupported_facts=[])
    message.id = "q-901"
    AutoTrendyol(app_mod.storage, message, clean).process_new()
    assert app_mod.storage.get_logs(channel="trendyol")[0]["reason"] == "örnek gönderim"
    settings(trendyol_auto_reply=False, history_enabled=True)
    print("OK  marketplace automatic reply: an unsupported fact is written to the log line, as on the eBay path")


# ---- 9 -----------------------------------------------------------------------------
LONE_NOTE_JS = r"""
const fs = require("fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const a = html.indexOf("const RAG_MODE_LABELS"), b = html.indexOf("function modelBadge", a);
const els = {};
const $ = (id) => (els[id] = els[id] || { hidden: false, textContent: "", innerHTML: "", open: true });
const escapeHtml = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const num = (v) => (v == null ? "-" : String(v));
eval(html.slice(a, b) + "; global.renderSources = renderSources;");
const out = {};
renderSources({ sources: { mode: "bm25", ms: 2, note: "1 kaynak parçası talimat benzeri <b>ifade</b> içerdiği için kullanılmadı.",
  kb: [], history: [], dropped: 1 }, unsupported_facts: [] });
out.lone = { wrapHidden: els.dSourcesWrap.hidden, hidden: els.dUnsupported.hidden, text: els.dUnsupported.textContent,
  html: els.dUnsupported.innerHTML };
renderSources({ sources: { mode: "bm25", ms: 2, note: "", kb: [], history: [] }, unsupported_facts: ["9"] });
out.facts = { hidden: els.dUnsupported.hidden, text: els.dUnsupported.textContent };
renderSources({ sources: { mode: "bm25", ms: 2, note: "", kb: [], history: [] }, unsupported_facts: [] });
out.empty = els.dUnsupported.hidden;
process.stdout.write(JSON.stringify(out));
"""


def page_checks():
    html = client.get("/").text
    save_js = html[html.index("async function saveSettings"):html.index('$("saveBtn").addEventListener')]
    assert 'if (currentView === "settings") loadRag();' in save_js, "saving settings refreshes the RAG and history lines"
    node = shutil.which("node")
    if node:
        path = os.path.join(tmp, "page.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        done = subprocess.run([node, "-e", LONE_NOTE_JS, path], capture_output=True, text=True, timeout=60)
        out = json.loads(done.stdout)
        assert out["lone"]["wrapHidden"] is True and out["lone"]["hidden"] is False, out
        assert "talimat benzeri" in out["lone"]["text"] and out["lone"]["html"] == "", "shown as text, never as markup"
        assert out["facts"]["hidden"] is False and "9" in out["facts"]["text"] and out["empty"] is True, out
    print("OK  page: a source note with no hits is shown under the draft (as text); saving settings reloads the "
          "Bilgi Bankası and geçmiş lines")


def main():
    try:
        person_isolation_checks()
        prefix_checks()
        fact_checks()
        ordinal_checks()
        secret_checks()
        retention_checks()
        timestamp_checks()
        upload_checks()
        account_deletion_checks()
        auto_note_checks()
        page_checks()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL RAG FIX TESTS PASSED")


if __name__ == "__main__":
    main()
