from flask import Flask, jsonify, render_template, request

from bot import EmailBot
from ebay import (
    REFUND_REASONS, EbayProcessor, approve_refund, build_prompts, gather_evidence, missing_ebay_config,
    refund_rule_problems, reject_refund,
)
from ebay import test_connection as ebay_test_connection
from llm import PROVIDERS, complete, generate_reply, missing_config, ollama_models, parse_json
from storage import DEMO_MODE, PROVIDER_PRESETS, Storage
import demo

# Vercel serves /static/* from public/static on its CDN; Flask serves the same folder locally.
app = Flask(__name__, static_folder="public/static", static_url_path="/static")
storage = Storage()
bot = EmailBot(storage)
if DEMO_MODE:
    demo.seed(storage)


@app.before_request
def demo_guard():
    """In the hosted demo nothing is saved, sent or refunded; the AI test shows our recorded local run."""
    if not DEMO_MODE:
        return None
    if request.path == "/api/ollama/models":
        return jsonify({"ok": True, "demo": True, "models": [], "message": demo.DEMO_MESSAGE})
    if request.method != "POST":
        return None
    if request.path == "/api/test-llm":
        return jsonify({"ok": True, **demo.TEST_RESULT})
    return jsonify({"ok": False, "message": demo.DEMO_MESSAGE})


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/settings", methods=["GET"])
def get_settings():
    return jsonify(storage.get_public_settings())


@app.route("/api/settings", methods=["POST"])
def save_settings():
    data = request.get_json(force=True) or {}
    provider = data.get("provider")
    if provider and provider != "custom" and provider in PROVIDER_PRESETS:
        data.update(PROVIDER_PRESETS[provider])
    if "templates" in data:
        data["templates"] = [
            {"name": str(t.get("name", "")).strip(), "when": str(t.get("when", "")), "text": str(t.get("text", ""))}
            for t in data["templates"] or [] if isinstance(t, dict) and str(t.get("name", "")).strip()
        ]
    for field in ("refund_evidence_threshold", "refund_volume_percent", "refund_min_days_after_shipping",
                  "refund_daily_limit"):
        if field in data:
            try:
                data[field] = max(0, float(data[field]))
            except (TypeError, ValueError):
                data.pop(field)
    storage.update_settings(data)
    return jsonify({"ok": True, "settings": storage.get_public_settings()})


@app.route("/api/status")
def status():
    return jsonify({**bot.get_status(), "demo": DEMO_MODE, "demo_message": demo.DEMO_MESSAGE if DEMO_MODE else ""})


@app.route("/api/start", methods=["POST"])
def start():
    ok, message = bot.start()
    return jsonify({"ok": ok, "message": message, "status": bot.get_status()})


@app.route("/api/stop", methods=["POST"])
def stop():
    ok, message = bot.stop()
    return jsonify({"ok": ok, "message": message, "status": bot.get_status()})


@app.route("/api/check-now", methods=["POST"])
def check_now():
    ok, message = bot.check_now()
    return jsonify({"ok": ok, "message": message, "status": bot.get_status()})


@app.route("/api/logs")
def logs():
    return jsonify(storage.get_logs())


@app.route("/api/providers")
def providers():
    return jsonify(PROVIDERS)


@app.route("/api/ollama/models")
def ollama_installed_models():
    try:
        return jsonify({"ok": True, "models": ollama_models(storage.get_settings())})
    except Exception as e:
        return jsonify({"ok": False, "models": [], "message": str(e)})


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
SAMPLE_SALES_30D = 1500.0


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
        problems = refund_rule_problems(settings, storage, SAMPLE_EBAY_ORDER, reason, evidence, SAMPLE_SALES_30D)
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


@app.route("/api/test-llm", methods=["POST"])
def test_llm():
    settings = storage.get_settings()
    error = missing_config(settings)
    if error:
        return jsonify({"ok": False, "message": error})
    try:
        if settings.get("source") == "ebay":
            sample = {"sender": f"{SAMPLE_EBAY_BUYER} (örnek eBay alıcısı, sipariş 14 gün önce kargolandı)",
                      "subject": "eBay mesajı", "body": SAMPLE_EBAY_MESSAGE}
            decision = _test_ebay_llm(settings)
        else:
            sample = SAMPLE_EMAIL
            decision = generate_reply(settings, **SAMPLE_EMAIL)
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)})
    return jsonify({"ok": True, "sample": sample, "decision": decision})


@app.route("/api/ebay/test", methods=["POST"])
def ebay_test():
    settings = storage.get_settings()
    error = missing_ebay_config(settings)
    if error:
        return jsonify({"ok": False, "message": error})
    try:
        return jsonify({"ok": True, "message": ebay_test_connection(settings)})
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)})


@app.route("/api/refunds")
def refunds():
    return jsonify(storage.get_refunds())


@app.route("/api/refunds/<refund_id>/approve", methods=["POST"])
def refund_approve(refund_id):
    ok, message = approve_refund(storage, storage.get_settings(), refund_id)
    return jsonify({"ok": ok, "message": message})


@app.route("/api/refunds/<refund_id>/reject", methods=["POST"])
def refund_reject(refund_id):
    ok, message = reject_refund(storage, refund_id)
    return jsonify({"ok": ok, "message": message})


if __name__ == "__main__":
    app.run(debug=True, port=5050)
