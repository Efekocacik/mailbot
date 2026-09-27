from flask import Flask, jsonify, render_template, request

from bot import EmailBot
from llm import PROVIDERS, generate_reply, missing_config
from storage import PROVIDER_PRESETS, Storage

app = Flask(__name__)
storage = Storage()
bot = EmailBot(storage)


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
    storage.update_settings(data)
    return jsonify({"ok": True, "settings": storage.get_public_settings()})


@app.route("/api/status")
def status():
    return jsonify(bot.get_status())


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


SAMPLE_EMAIL = {
    "sender": "ayse.yilmaz@example.com",
    "subject": "Toplantı zamanı hakkında",
    "body": "Merhaba, önümüzdeki hafta proje için kısa bir toplantı yapabilir miyiz? "
            "Salı veya çarşamba öğleden sonra sizin için uygun mu?\n\nTeşekkürler,\nAyşe",
}


@app.route("/api/test-llm", methods=["POST"])
def test_llm():
    settings = storage.get_settings()
    error = missing_config(settings)
    if error:
        return jsonify({"ok": False, "message": error})
    try:
        decision = generate_reply(settings, **SAMPLE_EMAIL)
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)})
    return jsonify({"ok": True, "sample": SAMPLE_EMAIL, "decision": decision})


if __name__ == "__main__":
    app.run(debug=True, port=5050)
