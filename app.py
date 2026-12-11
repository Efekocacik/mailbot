import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlparse

import uvicorn
from dotenv import load_dotenv
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

load_dotenv()

from adapters import ACADEMIC_TEMPLATES, MarketplaceError, build_adapters, detect_language  # noqa: E402
from bot import EmailBot  # noqa: E402
from ebay import (  # noqa: E402
    REFUND_REASONS, EbayProcessor, approve_refund, build_prompts, gather_evidence, missing_ebay_config,
    refund_rule_problems, reject_refund,
)
from ebay import test_connection as ebay_test_connection  # noqa: E402
from llm import (  # noqa: E402
    PROVIDERS, complete, configured_local_models, generate_reply, missing_config, missing_local_models, ollama_models,
    parse_json,
)
from storage import DEMO_MODE, PROVIDER_PRESETS, SECRET_FIELDS, Storage  # noqa: E402
import demo  # noqa: E402
import metrics  # noqa: E402
import proof  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_PENDING_CONFIRMATIONS = 200
DEMO_ALLOWED_POST = re.compile(r"^/api/channels/[^/]+/(proof|messages/[^/]+/(draft|dry-run|summary|translate))$")
EMAIL_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Host names this local server answers to. Anything else is refused, which stops DNS rebinding: a page on
# attacker.example that re-points its name at 127.0.0.1 still sends "Host: attacker.example". "testserver" is the
# test client's host. MAILBOT_ALLOWED_HOSTS adds more, comma separated (e.g. a tunnel name for eBay's deletion call).
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"] + [
    h.strip() for h in os.environ.get("MAILBOT_ALLOWED_HOSTS", "").split(",") if h.strip()]
EBAY_DELETION_PATH = "/ebay/account-deletion"
COUNTS_TTL_SECONDS = 120  # the sidebar counts reuse a channel's last fetch for this long

app = FastAPI(title="Mail Bot")
# Vercel serves /static/* from public/static on its CDN; this mount serves the same folder locally.
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "public", "static"), check_dir=False), name="static")
storage = Storage()
bot = EmailBot(storage)
adapters = build_adapters(storage)
bot.channels = [a for key, a in adapters.items() if key in ("trendyol", "hepsiburada", "amazon")]
confirmations = {}
metrics.secret_values = lambda: metrics.secret_strings(storage.get_settings(), SECRET_FIELDS)
fetch_errors = {}  # last fetch error per channel, so a failing channel is counted once, not on every refresh
last_fetch = {}  # channel -> (time, messages) of its last fetch, for the sidebar counts
if DEMO_MODE:
    demo.seed(storage)
proof.seed(storage)


def _refusal(request):
    """Why this POST may not run, or None. In the hosted demo nothing is saved, sent or refunded."""
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        return {"ok": False, "message": "Başka bir siteden gelen istek reddedildi."}
    if not DEMO_MODE or request.url.path == "/api/test-llm" or DEMO_ALLOWED_POST.match(request.url.path):
        return None
    return {"ok": False, "message": demo.DEMO_MESSAGE}


@app.middleware("http")
async def guard(request: Request, call_next):
    if DEMO_MODE and request.url.path == "/api/ollama/models":
        return JSONResponse({"ok": True, "demo": True, "models": [], "message": demo.DEMO_MESSAGE})
    if request.url.path == EBAY_DELETION_PATH:  # eBay's servers call this; they send no Origin, and it saves nothing
        if request.headers.get("origin"):  # a browser page (CSRF) always sends Origin on a cross-site POST
            return JSONResponse({"ok": False, "message": "Başka bir siteden gelen istek reddedildi."}, status_code=403)
        return await call_next(request)
    if request.method == "POST":
        refusal = _refusal(request)
        if refusal:
            return JSONResponse(refusal)
        if DEMO_MODE and request.url.path == "/api/test-llm":
            return JSONResponse({"ok": True, **demo.TEST_RESULT})
    return await call_next(request)


if not DEMO_MODE:  # added last, so it runs first; the hosted demo answers on its own Vercel host name
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "templates", "index.html"), media_type="text/html")


@app.get("/api/settings")
def get_settings():
    return storage.get_public_settings()


@app.post("/api/settings")
def save_settings(data: dict = Body(default={})):
    provider = data.get("provider")
    if provider and provider != "custom" and provider in PROVIDER_PRESETS:
        data.update(PROVIDER_PRESETS[provider])
    if "templates" in data:
        data["templates"] = [
            {"name": str(t.get("name", "")).strip(), "when": str(t.get("when", "")), "text": str(t.get("text", ""))}
            for t in data["templates"] or [] if isinstance(t, dict) and str(t.get("name", "")).strip()
        ]
    for field in ("refund_volume_percent", "refund_min_days_after_shipping", "refund_daily_limit"):
        if field in data:
            try:
                data[field] = max(0, float(data[field]))
            except (TypeError, ValueError):
                data.pop(field)
    storage.update_settings(data)
    return {"ok": True, "settings": storage.get_public_settings()}


@app.get("/api/status")
def status():
    return {**bot.get_status(), "demo": DEMO_MODE, "demo_message": demo.DEMO_MESSAGE if DEMO_MODE else ""}


@app.post("/api/start")
def start():
    ok, message = bot.start()
    return {"ok": ok, "message": message, "status": bot.get_status()}


@app.post("/api/stop")
def stop():
    ok, message = bot.stop()
    return {"ok": ok, "message": message, "status": bot.get_status()}


@app.post("/api/check-now")
def check_now():
    ok, message = bot.check_now()
    return {"ok": ok, "message": message, "status": bot.get_status()}


@app.get("/api/logs")
def logs(channel: str = ""):
    return storage.get_logs(channel=channel or None)


@app.get("/api/metrics")
def get_metrics(days: int = 30):
    return metrics.summarize(max(1, min(days, 365)), adapters)


@app.get("/api/providers")
def providers():
    return PROVIDERS


@app.get("/api/ollama/models")
def ollama_installed_models():
    """Installed models, and which of the configured ones (main, fallback) are missing."""
    settings = storage.get_settings()
    configured = configured_local_models(settings)
    try:
        installed = ollama_models(settings)
    except Exception as e:
        return {"ok": False, "models": [], "configured": configured, "missing": [], "message": str(e)}
    return {"ok": True, "models": installed, "configured": configured,
            "missing": missing_local_models(settings, installed)}


# ---- channels --------------------------------------------------------------------
def _adapter(channel):
    if channel not in adapters:
        raise HTTPException(404, "Bilinmeyen kanal")
    return adapters[channel]


def _message(channel, message_id):
    adapter = _adapter(channel)
    message = adapter.get_message(message_id)
    if not message:
        raise HTTPException(404, "Mesaj bulunamadı")
    return adapter, message


def _answer_key(channel, message_id):
    return f"{channel}:{message_id}"


def _log_reply(adapter, message, text, result, model=""):
    storage.add_log({
        "channel": adapter.key, "from": message.sender, "subject": message.subject, "snippet": message.body[:200],
        "reply_text": text, "status": result.status if result.ok else "error", "reason": result.detail, "model": model,
    })


@app.get("/api/channels")
def channels():
    return {"channels": [a.status() for a in adapters.values()]}


@app.get("/api/channels/{channel}/messages")
def channel_messages(channel: str):
    adapter = _adapter(channel)
    messages = adapter.fetch_unread_messages()
    error = getattr(adapter, "error", "") if adapter.status()["mode"] == "live" else ""  # samples are not a failure
    error = metrics.short_detail(error)
    if error and fetch_errors.get(channel) != error:
        metrics.record("fetch", channel=channel, count=0, ids=[], ok=False, detail=error)
    elif not error:
        # The ids let /api/metrics count distinct messages; repeated refreshes add nothing.
        metrics.record("fetch", channel=channel, count=len(messages), ids=[m.id for m in messages], ok=True)
    fetch_errors[channel] = error
    last_fetch[channel] = (time.time(), messages)
    seen = storage.get_seen_ids()
    return {
        "status": adapter.status(),
        "messages": [{**m.to_dict(), "answered": _answer_key(channel, m.id) in seen, "flags": adapter.list_flags(m)}
                     for m in messages],
    }


@app.get("/api/channels/counts")
def channel_counts():
    """Unanswered messages per channel for the sidebar. A channel fetched in the last COUNTS_TTL_SECONDS is
    counted from that fetch, so opening the page or pressing Yenile does not call every live API again."""
    seen, counts = storage.get_seen_ids(), {}
    for key, adapter in adapters.items():
        fetched_at, messages = last_fetch.get(key, (0, None))
        if messages is None or time.time() - fetched_at > COUNTS_TTL_SECONDS:
            messages = adapter.fetch_unread_messages()
            last_fetch[key] = (time.time(), messages)
        counts[key] = sum(1 for m in messages if not m.no_response_needed and _answer_key(key, m.id) not in seen)
    return {"counts": counts, "ttl_seconds": COUNTS_TTL_SECONDS}


@app.get("/api/channels/{channel}/messages/{message_id}")
def channel_message(channel: str, message_id: str):
    adapter, message = _message(channel, message_id)
    context = adapter.fetch_context(message_id)
    rules = adapter.evaluate_rules(message, context)
    return {"message": message.to_dict(), "context": context.to_dict(), "rules": rules.to_dict()}


@app.post("/api/channels/{channel}/messages/{message_id}/draft")
def channel_draft(channel: str, message_id: str, data: dict = Body(default={})):
    adapter, message = _message(channel, message_id)
    context = adapter.fetch_context(message_id)
    started = time.perf_counter()
    result = adapter.draft(message, context, data.get("mode", "auto"), data.get("template_id", ""),
                           tone=data.get("tone", ""), language=data.get("language", ""))
    metrics.record_draft(channel, result, (time.perf_counter() - started) * 1000,
                         detect_language(f"{message.subject}\n{message.body}"))
    return {"ok": True, **result}


@app.post("/api/channels/{channel}/messages/{message_id}/summary")
def channel_summary(channel: str, message_id: str):
    adapter, message = _message(channel, message_id)
    if channel != "cankaya":
        raise HTTPException(404, "Özet yalnızca Webmail için var")
    return {"ok": True, **adapter.summarize(message)}


@app.post("/api/channels/{channel}/messages/{message_id}/translate")
def channel_translate(channel: str, message_id: str, data: dict = Body(default={})):
    adapter, message = _message(channel, message_id)
    target = data.get("target") or storage.get_settings().get("translate_target") or "tr"
    result = adapter.translate(message, target)
    metrics.record("translate", channel=channel, target=result.get("target", ""), source_language=result.get("source", ""),
                   skipped=bool(result.get("skipped")), cached=bool(result.get("cached")), model=result.get("model") or "")
    return {"ok": True, **result}


@app.post("/api/channels/{channel}/messages/{message_id}/dry-run")
def channel_dry_run(channel: str, message_id: str, data: dict = Body(default={})):
    adapter, message = _message(channel, message_id)
    text = str(data.get("text") or "").strip()
    if not text:
        return {"ok": False, "message": "Önce bir cevap metni oluşturun."}
    result = adapter.send_reply(message_id, text, dry_run=True)
    _log_reply(adapter, message, text, result)
    metrics.record("dry_run", channel=channel, status=result.status, ok=result.ok)
    return result.to_dict()


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _confirm(channel, target, text):
    """A token for this exact text. It has no time limit but works once, and asking again replaces it."""
    for token in [t for t, pending in confirmations.items() if pending[:2] == (channel, target)]:
        del confirmations[token]
    while len(confirmations) >= MAX_PENDING_CONFIRMATIONS:
        confirmations.pop(next(iter(confirmations)))
    token = secrets.token_urlsafe(24)
    confirmations[token] = (channel, target, _digest(text))
    return token


@app.post("/api/channels/{channel}/messages/{message_id}/prepare")
def channel_prepare(channel: str, message_id: str, data: dict = Body(default={})):
    """First click: shows what will happen. The token is bound to this exact text and works once."""
    adapter, message = _message(channel, message_id)
    text = str(data.get("text") or "").strip()
    if not text:
        return {"ok": False, "message": "Önce bir cevap metni oluşturun."}
    if message.no_response_needed:
        return {"ok": False, "message": "Bu mesaj cevap gerektirmiyor (No response needed)."}
    if not message.can_reply:
        return {"ok": False, "message": "Bu talebe API üzerinden cevap verilemiyor: satıcı panelinden işlem yapın."}
    if _answer_key(channel, message_id) in storage.get_seen_ids():
        return {"ok": False, "message": "Bu mesaja zaten cevap verildi."}
    return {"ok": True, "token": _confirm(channel, message_id, text), "dry_run": bool(storage.get_settings().get("dry_run")),
            "mode": adapter.status()["mode"], "recipient": message.sender}


@app.post("/api/channels/{channel}/messages/{message_id}/send")
def channel_send(channel: str, message_id: str, data: dict = Body(default={})):
    """Second click: the only route that can send a reply from the dashboard."""
    adapter, message = _message(channel, message_id)
    text = str(data.get("text") or "").strip()
    pending = confirmations.pop(str(data.get("token") or ""), None)
    if pending != (channel, message_id, _digest(text)):
        return {"ok": False, "status": "failed", "detail": "Onay geçersiz: metin değişti veya onay zaten kullanıldı, tekrar onaylayın."}
    if _answer_key(channel, message_id) in storage.get_seen_ids():
        return {"ok": False, "status": "failed", "detail": "Bu mesaja zaten cevap verildi."}
    result = adapter.send_reply(message_id, text, dry_run=bool(storage.get_settings().get("dry_run")))
    _log_reply(adapter, message, text, result)
    metrics.record_send(channel, result.status, result.ok)
    if result.status == "sent":
        storage.add_seen_id(_answer_key(channel, message_id))
    return result.to_dict()


@app.post("/api/channels/{channel}/test")
def channel_test(channel: str):
    """Talks to the real service with the saved keys."""
    adapter = _adapter(channel)
    if channel != "cankaya" and not adapter.live:
        result = {"ok": False, "message": f"Önce şunları kaydedin: {', '.join(adapter.missing())}."}
    else:
        try:
            result = {"ok": True, "message": adapter.test_connection()}
        except (MarketplaceError, ConnectionError, RuntimeError) as e:
            result = {"ok": False, "message": str(e)}
    metrics.record("check", channel=channel, ok=result["ok"], detail=metrics.short_detail(result["message"]))
    return result


@app.post("/api/channels/{channel}/proof")
def channel_proof(channel: str):
    _adapter(channel)
    return proof.run(channel, storage)


@app.get("/api/cankaya/templates")
def cankaya_templates():
    return {"templates": [{"id": key, "label": t["label"]} for key, t in ACADEMIC_TEMPLATES.items()]}


@app.post("/api/cankaya/connect")
def cankaya_connect(data: dict = Body(default={})):
    username = data.get("username")
    return {"ok": True, "status": adapters["cankaya"].connect(str(data.get("email") or ""), str(data.get("password") or ""),
                                                             None if username is None else str(username))}


@app.post("/api/cankaya/disconnect")
def cankaya_disconnect():
    return {"ok": True, "status": adapters["cankaya"].disconnect()}


@app.get("/api/cankaya/students")
def cankaya_students(days: int = 30):
    return adapters["cankaya"].student_stats(max(1, min(days, 365)))


@app.get("/api/cankaya/syllabus")
def cankaya_syllabus():
    return adapters["cankaya"].load_syllabus()


@app.post("/api/cankaya/syllabus")
def cankaya_save_syllabus(data: dict = Body(default={})):
    error = adapters["cankaya"].save_syllabus(str(data.get("text") or ""))
    return {"ok": not error, "message": error or "İzlence kaydedildi."}


def _compose_fields(data):
    return str(data.get("to") or "").strip(), str(data.get("subject") or "").strip(), str(data.get("text") or "").strip()


@app.post("/api/cankaya/compose/draft")
def compose_draft(data: dict = Body(default={})):
    instruction = str(data.get("instruction") or "").strip()
    if not instruction:
        return {"ok": False, "note": "Önce ne yazmak istediğinizi anlatın."}
    to, subject, _ = _compose_fields(data)
    started = time.perf_counter()
    result = adapters["cankaya"].compose(to, subject, instruction, data.get("tone", ""), data.get("language", ""))
    metrics.record_draft("cankaya", result, (time.perf_counter() - started) * 1000, route="compose")
    return {"ok": True, **result}


@app.post("/api/cankaya/compose/prepare")
def compose_prepare(data: dict = Body(default={})):
    to, subject, text = _compose_fields(data)
    if not EMAIL_ADDRESS.match(to) or not subject or not text:
        return {"ok": False, "message": "Geçerli bir alıcı, konu ve metin gerekli."}
    return {"ok": True, "token": _confirm("cankaya", "compose", f"{to}\n{subject}\n{text}"), "dry_run": bool(storage.get_settings().get("dry_run")),
            "mode": adapters["cankaya"].status()["mode"], "recipient": to}


@app.post("/api/cankaya/compose/send")
def compose_send(data: dict = Body(default={})):
    to, subject, text = _compose_fields(data)
    pending = confirmations.pop(str(data.get("token") or ""), None)
    expected = ("cankaya", "compose", _digest(f"{to}\n{subject}\n{text}"))
    if pending != expected:
        return {"ok": False, "status": "failed", "detail": "Onay geçersiz: metin değişti veya onay zaten kullanıldı, tekrar onaylayın."}
    adapter = adapters["cankaya"]
    result = adapter.send_new(to, subject, text, dry_run=bool(storage.get_settings().get("dry_run")))
    storage.add_log({"channel": "cankaya", "from": to, "subject": subject, "snippet": "", "reply_text": text,
                     "status": result.status if result.ok else "error", "reason": result.detail, "model": ""})
    metrics.record_send("cankaya", result.status, result.ok, route="compose")
    return result.to_dict()


# ---- AI test, eBay test, refunds ---------------------------------------------------
SAMPLE_EMAIL = {
    "sender": "ayse.yilmaz@example.com",
    "subject": "Toplantı zamanı hakkında",
    "body": "Merhaba, önümüzdeki hafta proje için kısa bir toplantı yapabilir miyiz? "
            "Salı veya çarşamba öğleden sonra sizin için uygun mu?\n\nTeşekkürler,\nAyşe",
}


SAMPLE_EBAY_BUYER = "uk_buyer_22"
SAMPLE_EBAY_MESSAGE = "Hi, where is my order?? It's been two weeks and it's still not received. Not happy."
SAMPLE_EBAY_ORDER = {
    "order_id": "12-34567-89012",
    "buyer_username": SAMPLE_EBAY_BUYER,
    "buyer_full_name": "Emma Clarke",
    "country": "GB",
    "items": ["Handmade ceramic mug"],
    "total": "12.99",
    "currency": "GBP",
    "order_date": "2026-09-12T10:15:00.000Z",
    "payment_status": "PAID",
    "fulfillment_status": "FULFILLED",
    "tracking_number": "AB123456789GB",
    "carrier": "Royal Mail",
    "shipped_date": "2026-09-14",
    "days_since_shipped": 14,
    "already_refunded": False,
}
SAMPLE_SHOP = {"sales_30d": 1500.0, "typical_order": 18.0}


def _test_ebay_llm(settings):
    history = [{"senderUsername": SAMPLE_EBAY_BUYER, "messageBody": SAMPLE_EBAY_MESSAGE}]
    system_prompt, user_message = build_prompts(settings, SAMPLE_EBAY_BUYER, history, SAMPLE_EBAY_ORDER)
    text, model = complete(settings, system_prompt, user_message)
    decision = parse_json(text)
    if decision is None:
        raise RuntimeError("Yapay zeka cevabı ayrıştırılamadı")
    reply, reply_note = EbayProcessor(storage, settings)._compose_reply(decision, SAMPLE_EBAY_ORDER, SAMPLE_EBAY_BUYER)
    refund = decision.get("refund") or {}
    refund_note = "Yapay zeka iade önermedi."
    if refund.get("recommend"):
        reason = refund.get("reason") if refund.get("reason") in REFUND_REASONS else "OTHER_ADJUSTMENT"
        evidence = gather_evidence(settings, SAMPLE_EBAY_ORDER, reason, history, SAMPLE_EBAY_BUYER)
        problems = refund_rule_problems(settings, storage, SAMPLE_EBAY_ORDER, reason, evidence, SAMPLE_SHOP)
        if settings.get("auto_refund") and not problems:
            refund_note = f"İade önerildi ({reason}); kurallara uyuyor, otomatik iade yapılırdı."
        else:
            detail = f" Sebep: {'; '.join(problems)}." if problems else ""
            refund_note = f"İade önerildi ({reason}); onayınıza düşerdi.{detail}"
    return {
        "should_reply": bool(decision.get("should_reply")),
        "reply": reply if decision.get("should_reply") else "",
        "reason": " · ".join(x for x in (str(decision.get("reason") or ""), reply_note, refund_note) if x),
        "model": model,
    }


@app.post("/api/test-llm")
def test_llm():
    settings = storage.get_settings()
    error = missing_config(settings)
    if error:
        return {"ok": False, "message": error}
    try:
        if settings.get("source") == "ebay":
            sample = {"sender": f"{SAMPLE_EBAY_BUYER} (örnek eBay alıcısı, sipariş 14 gün önce kargolandı)",
                      "subject": "eBay mesajı", "body": SAMPLE_EBAY_MESSAGE}
            decision = _test_ebay_llm(settings)
        else:
            sample = SAMPLE_EMAIL
            decision = generate_reply(settings, **SAMPLE_EMAIL)
    except Exception as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "sample": sample, "decision": decision}


@app.post("/api/ebay/test")
def ebay_test():
    settings = storage.get_settings()
    error = missing_ebay_config(settings)
    if error:
        return {"ok": False, "message": error}
    try:
        return {"ok": True, "message": ebay_test_connection(settings)}
    except Exception as e:
        return {"ok": False, "message": str(e)}


@app.get("/api/refunds")
def refunds():
    return storage.get_refunds()


@app.post("/api/refunds/{refund_id}/approve")
def refund_approve(refund_id: str):
    ok, message = approve_refund(storage, storage.get_settings(), refund_id)
    return {"ok": ok, "message": message}


@app.post("/api/refunds/{refund_id}/reject")
def refund_reject(refund_id: str):
    ok, message = reject_refund(storage, refund_id)
    return {"ok": ok, "message": message}


# ---- eBay Marketplace Account Deletion ------------------------------------------------
def _deletion_config():
    """(verification token, endpoint URL) from the environment, never from code or the settings file."""
    return os.environ.get("EBAY_VERIFICATION_TOKEN", "").strip(), os.environ.get("EBAY_DELETION_ENDPOINT", "").strip()


def deletion_challenge_response(challenge_code, token, endpoint):
    """eBay's check: hex SHA-256 of challengeCode + verificationToken + endpoint, in that order."""
    return hashlib.sha256((challenge_code + token + endpoint).encode("utf-8")).hexdigest()


@app.get(EBAY_DELETION_PATH)
def ebay_deletion_challenge(challenge_code: str = ""):
    token, endpoint = _deletion_config()
    if not token or not endpoint:
        return JSONResponse({"message": "EBAY_VERIFICATION_TOKEN ve EBAY_DELETION_ENDPOINT ayarlı değil."}, status_code=503)
    if not challenge_code:
        return JSONResponse({"message": "challenge_code eksik"}, status_code=400)
    return {"challengeResponse": deletion_challenge_response(challenge_code, token, endpoint)}


@app.post(EBAY_DELETION_PATH)
async def ebay_deletion_notice(request: Request):
    """A buyer closed their eBay account: delete what this app kept about them (log lines and refund records)."""
    token, endpoint = _deletion_config()
    if not token or not endpoint:
        return JSONResponse({"message": "Hesap silme bildirimi ayarlı değil."}, status_code=503)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"message": "Geçersiz JSON"}, status_code=400)
    notification = payload.get("notification") if isinstance(payload, dict) else None
    data = notification.get("data") if isinstance(notification, dict) else None
    username = str(data.get("username") or "").strip() if isinstance(data, dict) else ""
    if not username:
        return JSONResponse({"message": "notification.data.username eksik"}, status_code=400)
    logs_removed, refunds_removed = storage.purge_buyer(username)
    # The event has counts only: writing the name here would keep what was just deleted.
    metrics.record("account_deletion", channel="ebay", logs=logs_removed, refunds=refunds_removed)
    return Response(status_code=204)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=5050)
