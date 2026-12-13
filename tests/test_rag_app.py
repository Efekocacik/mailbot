"""RAG wired into the app, offline: drafts with sources, prompts unchanged without retrieval, the unsupported-facts
note, the /api/rag routes (upload checks, path traversal, delete only uploads), history captured only on real or
simulated sends, history clear, metric fields, the eBay automatic path and the page's sources panel.
Retrieval runs in BM25 mode (MAILBOT_RAG_OFFLINE): no Ollama is reached.

Run: .venv/bin/python3 tests/test_rag_app.py
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ["MAILBOT_RAG_OFFLINE"] = "1"  # retrieval uses keyword search only: no Ollama in tests
for name in ("CANKAYA_EMAIL", "CANKAYA_PASSWORD", "MAILBOT_DEMO", "MAILBOT_NO_METRICS"):
    os.environ.pop(name, None)

import storage as storage_mod  # noqa: E402

tmp = tempfile.mkdtemp()
storage_mod.DATA_DIR = tmp
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage_mod, f"{name}_FILE", os.path.join(tmp, f"{name.lower()}.json"))

from fastapi.testclient import TestClient  # noqa: E402

import adapters as adapters_mod  # noqa: E402
import app as app_mod  # noqa: E402
import ebay  # noqa: E402
import metrics  # noqa: E402
import rag  # noqa: E402

client = TestClient(app_mod.app)
CALLS = []
REPLY = {"text": "Merhaba Zeynep Hanım, kupalarımız bulaşık makinesinde yıkanabilir; üst raf önerilir."}
EVENTS = os.path.join(tmp, "events.jsonl")


def fake_draft(settings, system, user, dummy):
    CALLS.append((system, user))
    return json.dumps({"reply": REPLY["text"]}, ensure_ascii=False), "fake-model", False


adapters_mod.local_draft = fake_draft


def settings(**patch):
    app_mod.storage.update_settings(patch)


def reset_rag(kb=None):
    rag._kb = kb
    rag.get_history().clear()


def draft(channel, message_id, **body):
    data = client.post(f"/api/channels/{channel}/messages/{message_id}/draft", json=body).json()
    assert data["ok"], data
    return data


def history_count():
    return client.get("/api/rag/history/stats").json()["entries"]


def b64(data):
    return base64.b64encode(data).decode()


# ---- 1 -----------------------------------------------------------------------------
def draft_with_sources_checks():
    reset_rag()
    settings(rag_enabled=True, history_enabled=True)
    REPLY["text"] = "Merhaba Zeynep Hanım, kupalarımız bulaşık makinesinde yıkanabilir; üst raf önerilir. Fiyatı 389.90 TL."
    d = draft("trendyol", "ty-3")
    system, user = CALLS[-1]
    assert system.endswith(adapters_mod.COMMON_RULES) and rag.source_rule("tr") in system, system
    assert system == adapters_mod.TURKISH_PROMPT + rag.source_rule("tr") + adapters_mod.COMMON_RULES
    assert user.startswith("Order details: No matching order.\nCustomer: Zeynep Şahin\nCustomer message:\n")
    assert "\n\nKAYNAKLAR — yalnızca bilgi için" in user and user.rstrip().endswith("KAYNAKLAR SONU") and "[K1]" in user
    src = d["sources"]
    assert src["searched"] and src["mode"] == "bm25" and src["kb"], src
    first = src["kb"][0]
    assert {"id", "source", "title", "snippet"} <= set(first) and first["id"] == "K1"
    assert first["source"] == "knowledge/urunler.csv" and "Seramik Kupa Seti" in first["title"], first
    assert all(h["source"] != "knowledge/returns_policy.md" for h in src["kb"]), "ebay-only documents never reach trendyol"
    assert d["unsupported_facts"] == [] and "Kaynakta olmayan" not in d["note"], d  # 389.90 is in the product row
    assert d["text"] == REPLY["text"] and d["source"] == "llm"
    # A soft line wrap inside a sentence stays one phrase in the block; list items and rows are separated.
    block = rag.format_sources({"kb": [{"ref": "K1", "title": "SSS", "source": "knowledge/sss.md",
                                        "text": 'Sayfadaki "Gelince\nhaber ver" seçeneği.\n\n- bir\n- iki\nRenk: siyah'}]})
    assert '"Gelince haber ver" seçeneği. · - bir · - iki · Renk: siyah' in block, block
    print("OK  a Trendyol product question gets the product row as [K1]; the prompt gains one rule line and the block")


# ---- 2 -----------------------------------------------------------------------------
def prompt_unchanged_checks():
    ty = app_mod.adapters["trendyol"]
    message, context = ty.get_message("ty-3"), ty.fetch_context("ty-3")
    expected = (adapters_mod.TURKISH_PROMPT + adapters_mod.COMMON_RULES,
                f"Order details: No matching order.\nCustomer: {message.sender_name}\nCustomer message:\n{message.body}")
    reset_rag()
    settings(rag_enabled=False, history_enabled=False)
    d = draft("trendyol", "ty-3")
    assert CALLS[-1] == expected, CALLS[-1]
    assert d["sources"]["searched"] is False and d["sources"]["kb"] == []
    # The same reply without the product row: its price is now a fact from nowhere.
    assert len(d["unsupported_facts"]) == 1 and "389.90" in d["unsupported_facts"][0], d["unsupported_facts"]
    # Retrieval on, but nothing found (an empty knowledge folder, no history): still byte-identical.
    empty = tempfile.mkdtemp()
    reset_rag(rag.KnowledgeBase(dirs=[(empty, "empty")], index_dir=os.path.join(empty, "idx")))
    settings(rag_enabled=True, history_enabled=True)
    d = draft("trendyol", "ty-3")
    assert CALLS[-1] == expected and d["sources"]["searched"] and not d["sources"]["kb"] and not d["sources"]["history"]

    # Çankaya's model path: unchanged without sources, one rule line and the block with them.
    ck = app_mod.adapters["cankaya"]
    msg, ctx = ck.get_message("ck-1"), ck.fetch_context("ck-1")
    ck.draft(msg, ctx, mode="auto", tone="formal", language="tr")
    plain = CALLS[-1]
    assert "KAYNAKLAR" not in plain[0] + plain[1] and plain[0] == adapters_mod.ACADEMIC_PROMPT + ck._style("formal", "tr")
    docs = tempfile.mkdtemp()
    os.makedirs(os.path.join(docs, "cankaya"))
    with open(os.path.join(docs, "cankaya", "ofis.md"), "w", encoding="utf-8") as f:
        f.write("# Ofis saatleri\n\nCENG 407 ofis saati her salı 14:00-16:00, A-312 numaralı odada.\n")
    reset_rag(rag.KnowledgeBase(dirs=[(docs, "test")], index_dir=os.path.join(docs, "idx")))
    REPLY["text"] = "Sayın Ali Yılmaz, CENG 407 ofis saatim her salı 14:00-16:00 arasında, A-312 numaralı odadadır."
    result = ck.draft(msg, ctx, mode="auto", tone="formal", language="tr")
    system, user = CALLS[-1]
    assert system == plain[0] + rag.source_rule("tr") and user.startswith(plain[1] + "\n\nKAYNAKLAR")
    assert "A-312" in user and result["sources"]["kb"][0]["source"] == "test/cankaya/ofis.md"
    assert result["unsupported_facts"] == [], result["unsupported_facts"]
    # The template path keeps its text; only the empty sources keys are added.
    t = ck.draft(msg, ctx, mode="template", template_id=ctx.data.get("suggested_template") or "office_hours")
    assert t["source"] == "template" and t["sources"]["searched"] is False and t["unsupported_facts"] == []

    # eBay's prompt builder: no block, no change.
    s = app_mod.storage.get_settings()
    history = [{"senderUsername": "uk_buyer_22", "messageBody": "Is the mug dishwasher safe?"}]
    assert ebay.build_prompts(s, "uk_buyer_22", history, None) == ebay.build_prompts(s, "uk_buyer_22", history, None, sources="")
    sys_b, user_b = ebay.build_prompts(s, "uk_buyer_22", history, None, sources="KAYNAKLAR x\nKAYNAKLAR SONU")
    base_sys, base_user = ebay.build_prompts(s, "uk_buyer_22", history, None)
    assert user_b == base_user + "\n\nKAYNAKLAR x\nKAYNAKLAR SONU" and sys_b.replace(
        "- " + rag.source_rule("en").lstrip() + "\n", "") == base_sys
    reset_rag()
    print("OK  prompts are byte-identical with retrieval off or nothing found (marketplace, Çankaya, eBay); the "
          "template path only gains empty sources")


# ---- 3 -----------------------------------------------------------------------------
def unsupported_note_checks():
    reset_rag()
    settings(rag_enabled=True, history_enabled=False)
    REPLY["text"] = "Merhaba Zeynep Hanım, kupalar bulaşık makinesinde yıkanabilir ve 137 gün içinde kargolanır."
    d = draft("trendyol", "ty-3")
    assert d["text"] == REPLY["text"], "the text is never changed"
    assert d["unsupported_facts"] == ["137"], d["unsupported_facts"]
    assert d["note"].endswith("Kaynakta olmayan bilgi: 137, göndermeden kontrol edin.") and "Türkçe" in d["note"], d["note"]
    # Offline (the canned text) is not fact-checked.
    adapters_mod.local_draft = lambda s, system, user, dummy: (dummy, "offline-dummy", True)
    try:
        d = draft("trendyol", "ty-3")
        assert d["simulated"] and d["unsupported_facts"] == [] and "Kaynakta olmayan" not in d["note"]
    finally:
        adapters_mod.local_draft = fake_draft
    settings(history_enabled=True)
    print("OK  a number found in no source is listed and named in the note; the reply text is left as written")


# ---- 4 -----------------------------------------------------------------------------
def route_checks():
    reset_rag()
    status = client.get("/api/rag/status").json()
    assert status["ok"] and status["mode"] == "bm25" and status["docs"] >= 8 and status["chunks"] > status["docs"]
    assert status["rag_enabled"] is True and status["history_days"] == 30 and "embed_model" in status
    docs = client.get("/api/rag/documents").json()
    samples = [d for d in docs["documents"] if d["origin"] == "sample"]
    assert len(samples) >= 8 and not any(d["deletable"] for d in samples)
    assert next(d for d in samples if d["name"] == "urunler.csv")["title"] == "urunler.csv"
    assert sorted(docs["extensions"]) == [".csv", ".md", ".pdf", ".txt"]

    upload = os.path.join(tmp, "knowledge")
    ok = client.post("/api/rag/documents", json={
        "name": "kampanya.md", "content_b64": b64("# Kampanya\n\nAralık boyunca kargo ücretsizdir: kod KARGO0.\n".encode())}).json()
    assert ok["ok"] and ok["name"] == "kampanya.md" and os.path.isfile(os.path.join(upload, "kampanya.md")), ok
    listed = {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"] if d["origin"] == "uploaded"}
    assert listed["kampanya.md"]["deletable"] and listed["kampanya.md"]["chunks"] >= 1
    hits = client.post("/api/rag/search", json={"query": "Aralık kargo ücretsiz mi?", "channel": "trendyol"}).json()
    assert hits["ok"] and hits["hits"][0]["source"] == "data/knowledge/kampanya.md", hits

    # A channel folder: the document is only that channel's.
    ok = client.post("/api/rag/documents", json={"name": "ebay-only.txt", "channel": "ebay",
                                                 "content_b64": b64(b"Gift wrapping costs 2 pounds per parcel.")}).json()
    assert ok["ok"] and ok["name"] == "ebay/ebay-only.txt"
    listed = {d["name"]: d for d in client.get("/api/rag/documents").json()["documents"]}
    assert listed["ebay/ebay-only.txt"]["channels"] == ["ebay"]

    # Validation: extension, base64, size, fake PDF, channel, empty.
    bad = [({"name": "x.exe", "content_b64": b64(b"MZ")}, "yüklenebilir"),
           ({"name": "x.md", "content_b64": "%%%not base64%%%"}, "base64"),
           ({"name": "x.md", "content_b64": "A" * (app_mod.MAX_UPLOAD_B64 + 4)}, "5 MB"),
           ({"name": "x.pdf", "content_b64": b64(b"not a pdf at all")}, "PDF"),
           ({"name": "x.md", "channel": "../..", "content_b64": b64(b"a")}, "kanal"),
           ({"name": "x.md", "content_b64": ""}, "eksik"),
           ({"name": "x.md", "content_b64": b64(b"\xff\xfe\x00bad")}, "UTF-8")]
    for body, word in bad:
        res = client.post("/api/rag/documents", json=body).json()
        assert not res["ok"] and word in res["message"], (body.get("name"), res)
    big = b"a" * (rag.MAX_FILE_BYTES + 1)
    res = client.post("/api/rag/documents", json={"name": "big.txt", "content_b64": b64(big)}).json()
    assert not res["ok"] and "5 MB" in res["message"]
    # An unreadable PDF is reported and not kept.
    res = client.post("/api/rag/documents", json={"name": "broken.pdf", "content_b64": b64(b"%PDF-1.4 broken")}).json()
    assert not res["ok"] and "okunamadı" in res["message"] and not os.path.exists(os.path.join(upload, "broken.pdf"))

    # Path traversal: the name is reduced to a plain file name inside data/knowledge/.
    res = client.post("/api/rag/documents", json={"name": "../../../evil.md", "content_b64": b64(b"# Evil\n\ntext")}).json()
    assert res["ok"] and res["name"] == "evil.md" and os.path.isfile(os.path.join(upload, "evil.md"))
    assert not os.path.exists(os.path.join(tmp, "evil.md")) and not os.path.exists(os.path.join(ROOT, "evil.md"))
    res = client.post("/api/rag/documents", json={"name": "..\\..\\win.md", "content_b64": b64(b"text")}).json()
    assert res["ok"] and res["name"] == "win.md"

    # Delete: only uploads; committed sample files and anything outside stay.
    committed = os.path.join(rag.KNOWLEDGE_DIR, "kargo.md")
    for name in ("kargo.md", "..%2Fknowledge%2Fkargo.md", "../../knowledge/kargo.md", "%2e%2e/%2e%2e/rag.py", "ebay/../kargo.md"):
        res = client.delete(f"/api/rag/documents/{name}")
        assert res.status_code in (404, 405) or not res.json()["ok"], (name, res.status_code)
    assert os.path.isfile(committed) and os.path.isfile(os.path.join(ROOT, "rag.py"))
    for name in ("kampanya.md", "ebay/ebay-only.txt", "evil.md", "win.md"):
        res = client.delete("/api/rag/documents/" + name.replace("/", "%2F"))
        assert res.status_code == 200 and res.json()["ok"], (name, res.text)
    assert not os.listdir(upload) or os.listdir(upload) == ["ebay"] and not os.listdir(os.path.join(upload, "ebay"))
    # A cross-site page cannot delete (the same Origin check as POST).
    res = client.delete("/api/rag/documents/x.md", headers={"Origin": "http://evil.example"}).json()
    assert res["ok"] is False and "Başka bir siteden" in res["message"]

    # Search and reindex.
    assert client.post("/api/rag/search", json={"query": " "}).json()["ok"] is False
    assert client.post("/api/rag/search", json={"query": "kargo", "channel": "nope"}).json()["ok"] is False
    unrelated = client.post("/api/rag/search", json={"query": "Yarın hava nasıl olacak?", "channel": "trendyol"}).json()
    assert unrelated["ok"] and unrelated["hits"] == []
    reindex = client.post("/api/rag/reindex").json()
    assert reindex["ok"] and reindex["docs"] == status["docs"] and "Dizinlendi" in reindex["message"]

    # Settings: the numbers are clamped, the switches are booleans.
    s = client.post("/api/settings", json={"history_days": "9999", "rag_top_k": "0", "rag_enabled": 1,
                                           "rag_embed_model": "  "}).json()["settings"]
    assert s["history_days"] == 365 and s["rag_top_k"] == 1 and s["rag_enabled"] is True and s["rag_embed_model"] == "bge-m3"
    s = client.post("/api/settings", json={"history_days": "abc", "rag_top_k": 3}).json()["settings"]
    assert s["history_days"] == 365 and s["rag_top_k"] == 3
    settings(history_days=30)
    print("OK  /api/rag routes: status, documents (sample vs uploaded), upload checks, traversal, delete only uploads, "
          "search, reindex, settings clamps")


# ---- 5 -----------------------------------------------------------------------------
def history_capture_checks():
    reset_rag()
    settings(rag_enabled=True, history_enabled=True, dry_run=True)
    assert history_count() == 0
    client.get("/api/channels/ebay/messages/eb-1")
    assert history_count() == 1, "opening a message stores it once"
    client.get("/api/channels/ebay/messages/eb-1")
    draft("ebay", "eb-1")
    assert history_count() == 1, "the same message is stored once"
    client.post("/api/channels/ebay/messages/eb-1/dry-run", json={"text": "Hi Emma, it is on its way."})
    text = "Hi Emma, your parcel AB123456789GB is with Royal Mail."
    token = client.post("/api/channels/ebay/messages/eb-1/prepare", json={"text": text}).json()["token"]
    sent = client.post("/api/channels/ebay/messages/eb-1/send", json={"text": text, "token": token}).json()
    assert sent["status"] == "dry_run" and history_count() == 1, "a dry run is never stored"
    settings(dry_run=False)
    token = client.post("/api/channels/ebay/messages/eb-1/prepare", json={"text": text}).json()["token"]
    sent = client.post("/api/channels/ebay/messages/eb-1/send", json={"text": text, "token": token}).json()
    assert sent["status"] == "simulated" and history_count() == 2, "a simulated send is stored as our reply"
    with open(os.path.join(tmp, "rag", "history.jsonl"), encoding="utf-8") as f:
        entries = [json.loads(line) for line in f]
    assert {e["direction"] for e in entries} == {"in", "out"} and all("uk_buyer_22" not in e["person"] for e in entries)
    assert next(e for e in entries if e["direction"] == "out")["text"] == text

    # The same buyer's next message sees that history; another buyer on the same channel never does.
    REPLY["text"] = "Hi Emma, I am so sorry the mug arrived cracked."
    d = draft("ebay", "eb-2")
    hist = d["sources"]["history"]
    assert len(hist) == 2 and {h["direction"] for h in hist} == {"in", "out"} and hist[0]["id"] == "G1", hist
    assert "AB123456789GB" in CALLS[-1][1] and "[G1]" in CALLS[-1][1]
    client.get("/api/channels/trendyol/messages/ty-1")
    d = draft("trendyol", "ty-3")
    assert d["sources"]["history"] == [], "Zeynep never sees Ayşe's messages"

    # History off: nothing stored, nothing retrieved.
    settings(history_enabled=False)
    before = history_count()
    client.get("/api/channels/trendyol/messages/ty-2")
    d = draft("ebay", "eb-2")
    assert history_count() == before and d["sources"]["history"] == []
    settings(history_enabled=True, dry_run=True)
    print("OK  history: stored when opened or drafted (once), our reply only on a real or simulated send, never on a "
          "dry run; same person and channel only; off means off")


# ---- 6 -----------------------------------------------------------------------------
def history_clear_checks():
    count = history_count()
    assert count >= 3
    for body in ({}, {"confirm": "true"}, {"confirm": 1}):
        res = client.post("/api/rag/history/clear", json=body).json()
        assert res["ok"] is False and history_count() == count, body
    res = client.post("/api/rag/history/clear", json={"confirm": True, "person": "uk_buyer_22", "channel": "ebay"}).json()
    # eb-1 in, our eb-1 reply, eb-2 in
    assert res["ok"] and res["removed"] == 3 and history_count() == count - 3, res
    res = client.post("/api/rag/history/clear", json={"confirm": True}).json()
    assert res["ok"] and res["removed"] == count - 3 and history_count() == 0
    print("OK  'Geçmişi Sil' needs confirm: true; one person or everything is removed")


# ---- 7 -----------------------------------------------------------------------------
def metrics_checks():
    with open(EVENTS, encoding="utf-8") as f:
        events = [json.loads(line) for line in f]
    drafts = [e for e in events if e["type"] == "draft"]
    searched = [e for e in drafts if "rag_mode" in e]
    assert searched and all(isinstance(e[k], int) for e in searched
                            for k in ("rag_kb", "rag_history", "rag_ms", "rag_dropped", "unsupported_facts"))
    assert all(e["rag_mode"] in metrics.RAG_MODES for e in searched)
    assert any(e["unsupported_facts"] == 1 for e in searched) and any(e["rag_history"] == 2 for e in searched)
    joined = json.dumps(events, ensure_ascii=False)
    for secret_text in ("Seramik Kupa", "urunler.csv", "AB123456789GB", "137 gün", "snippet", "KAYNAKLAR"):
        assert secret_text not in joined, secret_text
    summary = metrics.summarize(30, {})["rag"]
    assert summary["drafts"] == len(searched) and summary["unsupported_drafts"] >= 1
    assert summary["drafts_with_sources"] >= 3 and summary["kb_hits"] >= 3 and summary["history_hits"] >= 2
    assert summary["modes"]["bm25"] == len(searched) and summary["avg_ms"] is not None and summary["p90_ms"] is not None
    print("OK  draft events carry rag counts only (no source names or text); /api/metrics adds the rag summary")


# ---- 8 -----------------------------------------------------------------------------
class FakeClient:
    def __init__(self, latest):
        self.latest, self.sent = latest, []

    def conversation_messages(self, conv_id):
        return [dict(self.latest)]

    def recent_orders(self):
        return []

    def send_message(self, conv_id, text):
        self.sent.append(text)

    def mark_read(self, conv_id):
        pass


def ebay_auto_checks():
    reset_rag()
    latest = {"messageId": "m-77", "senderUsername": "mug_fan", "messageBody": "Is the handmade mug dishwasher safe?",
              # relative, so the message stays inside history_days whenever the suite runs
              "createdDate": (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    conv = {"conversationId": "c-77", "conversationTitle": "Handmade ceramic mug", "latestMessage": latest}
    seen = []
    real = ebay.complete
    ebay.complete = lambda s, system, user: seen.append((system, user)) or (json.dumps({
        "should_reply": True, "template": "", "reply": "Hi, the mug is hand wash only and 350 ml; it costs £12.99 "
        "and ships in 9 days.", "refund": {"recommend": False}, "reason": "soru"}), "fake-model")
    try:
        for provider, dry in (("gemini", True), ("ollama", True), ("ollama", False)):
            settings(llm_provider=provider, dry_run=dry, rag_enabled=True, history_enabled=True)
            fake = FakeClient(latest)
            processor = ebay.EbayProcessor(app_mod.storage, app_mod.storage.get_settings(), client=fake)
            processor._handle(conv, latest, "mug_fan", f"ebay:m-77:{provider}:{dry}")
            system, user = seen[-1]
            if provider == "gemini":  # a cloud provider never gets documents or history
                assert "KAYNAKLAR" not in system + user
                assert (system, user) == ebay.build_prompts(app_mod.storage.get_settings(), "mug_fan", [latest], None)
            else:
                assert "KAYNAKLAR" in user and "Not dishwasher safe" in user and rag.source_rule("en").lstrip() in system
            log = app_mod.storage.get_logs()[0]
            if provider == "ollama":
                assert "Kaynakta olmayan bilgi: 9" in log["reason"], log["reason"]
        with open(os.path.join(tmp, "rag", "history.jsonl"), encoding="utf-8") as f:
            directions = [json.loads(line)["direction"] for line in f]
        assert directions.count("in") == 1 and directions.count("out") == 1, directions  # out only for the real send
    finally:
        ebay.complete = real
        settings(llm_provider="ollama", dry_run=True)
    print("OK  eBay automatic path: sources only for the local model, the unsupported fact goes to the log line, our "
          "reply is stored only when it was really sent")


# ---- 9 -----------------------------------------------------------------------------
SOURCES_JS = r"""
const fs = require("fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const a = html.indexOf("const RAG_MODE_LABELS"), b = html.indexOf("function modelBadge", a);
const els = {};
const $ = (id) => (els[id] = els[id] || { hidden: false, textContent: "", innerHTML: "", open: true });
const escapeHtml = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const num = (v) => (v == null ? "-" : String(v));
eval(html.slice(a, b) + "; global.renderSources = renderSources;");
const evil = '<img src=x onerror=alert(1)>';
renderSources({ sources: { mode: "bm25", ms: 3, note: "", kb: [{ id: "K1", title: evil, source: "knowledge/x.md", section: evil, snippet: evil }],
  history: [{ id: "G1", direction: "in", date: "2026-12-01", subject: evil, snippet: evil }] }, unsupported_facts: ["137"] });
const shown = { wrapHidden: els.dSourcesWrap.hidden, html: els.dSources.innerHTML, warn: els.dUnsupported.textContent, warnHidden: els.dUnsupported.hidden };
renderSources(null);
shown.clearedHidden = els.dSourcesWrap.hidden && els.dUnsupported.hidden && els.dSources.innerHTML === "";
process.stdout.write(JSON.stringify(shown));
"""


def page_checks():
    html = client.get("/").text
    for needle in ('id="ragCard"', "Bilgi Bankası (RAG)", 'id="historyCard"', "Müşteri ve öğrenci geçmişi",
                   'id="rag_enabled" data-s', 'id="history_enabled" data-s', 'id="history_days" data-s',
                   "Yeniden Dizinle", "Geçmişi Sil", 'id="historyConfirmYes"', "Kullanılan kaynaklar",
                   'id="dSourcesWrap"', 'id="dUnsupported"', "function ragCard", "HELP.rag", "Arama testi"):
        assert needle in html, needle
    clear_js = html[html.index('$("historyClearBtn")'):html.index("// ---- metrikler")]
    assert "confirm(" not in clear_js.replace("{ confirm: true }", ""), "the two-step confirm stays in the page"
    draft_js = html[html.index('$("draftBtn").addEventListener'):html.index('$("summaryBtn")')]
    assert draft_js.index("if (stale()) return;") < draft_js.index("renderSources(d)"), "a stale answer never shows sources"
    open_js = html[html.index("async function openMessage"):html.index("const channel = currentChannel;", html.index("async function openMessage"))]
    assert "renderSources(null)" in open_js, "switching messages clears the panel"
    node = shutil.which("node")
    if node:
        path = os.path.join(tmp, "page.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        done = subprocess.run([node, "-e", SOURCES_JS, path], capture_output=True, text=True, timeout=60)
        out = json.loads(done.stdout)
        assert out["wrapHidden"] is False and out["warnHidden"] is False and "137" in out["warn"], out
        assert "<img" not in out["html"] and "&#60;img" in out["html"] and out["clearedHidden"], out
    print("OK  page: Bilgi Bankası and geçmiş cards, in-page two-step delete, sources panel escaped, hidden when "
          "empty, cleared on message switch and stale-safe")


def main():
    try:
        draft_with_sources_checks()
        prompt_unchanged_checks()
        unsupported_note_checks()
        route_checks()
        history_capture_checks()
        history_clear_checks()
        metrics_checks()
        ebay_auto_checks()
        page_checks()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL RAG APP TESTS PASSED")


if __name__ == "__main__":
    main()
