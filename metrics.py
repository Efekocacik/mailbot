"""Usage numbers for the progress report, counted only from what really happened.

Every draft, translation, send and connection test appends one line to data/events.jsonl; /api/metrics adds
them up. Nothing here is estimated: a number with no events behind it is 0 or null. Event lines never hold
message text or settings values, and any saved secret that slips into a detail string is masked.
"""
import base64
import json
import os
import re
import threading
from datetime import datetime, timedelta

import storage

MAX_LINES = 20000
TRIM_EVERY = 200  # writes between line-count checks
DETAIL_LIMIT = 200
DRAFT_KINDS = ("model", "template", "fallback", "decision_locked")
_lock = threading.Lock()
_writes = 0
secret_values = None  # app.py sets this to a callable returning secret_strings(saved settings)
# Not secret alone, but half of a Basic-auth credential, so also kept out of event lines.
ID_FIELDS = ("trendyol_api_key", "ebay_client_id", "amazon_lwa_client_id", "hepsiburada_username")
BASIC_PAIRS = (("trendyol_api_key", "trendyol_api_secret"), ("ebay_client_id", "ebay_client_secret"),
               ("hepsiburada_username", "hepsiburada_password"), ("hepsiburada_merchant_id", "hepsiburada_password"))
HTTP_STATUS = re.compile(r"\(HTTP \d+\)")


def _path(name):
    return os.path.join(storage.DATA_DIR, name)


def _now():
    return datetime.now().isoformat(timespec="seconds")


def secret_strings(settings, secret_fields):
    """Every saved secret, the credential-like ids and the Basic-auth forms (base64 of id:secret), longest first."""
    values = [settings.get(f) for f in tuple(secret_fields) + ID_FIELDS]
    for user, password in BASIC_PAIRS:
        if settings.get(user) and settings.get(password):
            values.append(base64.b64encode(f"{settings[user]}:{settings[password]}".encode()).decode())
    return sorted({str(v) for v in values if v and len(str(v)) >= 4}, key=len, reverse=True)


def short_detail(text):
    """An upstream error without the response body: "Trendyol sorular (HTTP 401)" instead of the echoed request."""
    text = str(text or "")
    match = HTTP_STATUS.search(text)
    return text[:match.end()] if match else text


def _mask(value, secrets):
    if not isinstance(value, str):
        return value
    for secret in secrets:
        value = value.replace(secret, "***")
    return value


def record(event_type, **fields):
    """Append one event. Never raises: a metrics problem must not break a reply."""
    global _writes
    if os.environ.get("MAILBOT_NO_METRICS"):  # manual UI testing: nothing is counted
        return
    try:
        secrets = [s for s in (secret_values() if secret_values else []) if isinstance(s, str) and len(s) >= 4]
    except Exception:
        secrets = []
    event = {"ts": _now(), "type": event_type, **{k: _mask(v, secrets) for k, v in fields.items()}}
    if isinstance(event.get("detail"), str):
        event["detail"] = event["detail"][:DETAIL_LIMIT]
    try:
        with _lock:
            os.makedirs(storage.DATA_DIR, exist_ok=True)
            path = _path("events.jsonl")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
            _writes += 1
            if _writes % TRIM_EVERY == 0:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()
                if len(lines) > MAX_LINES:
                    with open(path, "w", encoding="utf-8") as f:
                        f.writelines(lines[-MAX_LINES:])
    except OSError:
        pass


def draft_kind(result):
    """model | template | fallback | decision_locked | blocked | none, from an adapter draft() dict."""
    source = result.get("source")
    if source == "blocked":
        return "blocked"
    if source == "guard":
        return "decision_locked"
    if source == "template" and result.get("text"):
        return "template"
    if source == "llm":
        return "fallback" if result.get("simulated") else "model"
    return "none"  # no reply needed, panel-only, or no template chosen


def record_draft(channel, result, ms, message_language="", route="dashboard"):
    record("draft", channel=channel, kind=draft_kind(result), model=result.get("model") or "", ms=int(ms),
           message_language=message_language or "", reply_language=result.get("language") or "", route=route,
           **({"invented_decision": True} if result.get("guarded_from") else {}))


def record_send(channel, status, ok, route="dashboard"):
    record("send", channel=channel, status=status, ok=bool(ok), route=route)


def _read_events():
    try:
        with _lock, open(_path("events.jsonl"), encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (isinstance(event, dict) and isinstance(event.get("ts"), str) and isinstance(event.get("type"), str)
                and isinstance(event.get("channel", ""), str) and isinstance(event.get("model", ""), str)):
            events.append(event)
    return events


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _seen(fetches):
    """Distinct messages, not the sum of every list refresh. Old events without ids count their largest list."""
    ids, legacy = set(), {}
    for e in fetches:
        if isinstance(e.get("ids"), list):
            ids.update(f"{e.get('channel')}:{i}" for i in e["ids"])
        else:
            legacy[e.get("channel")] = max(legacy.get(e.get("channel"), 0), _int(e.get("count")))
    return len(ids) + sum(legacy.values())


def _read_json(name):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _rate(part, whole):
    return round(part / whole, 4) if whole else None


def _percentile(values, share):
    if not values:
        return None
    ordered = sorted(values)
    return int(ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))])


def _is_error(event):
    return event.get("ok") is False


def summarize(days, adapters):
    now = datetime.now()
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    everything = _read_events()
    events = [e for e in everything if e["ts"] >= start.isoformat(timespec="seconds")]
    drafts = [e for e in events if e["type"] == "draft"]
    sends = [e for e in events if e["type"] == "send"]
    kinds = {kind: sum(e.get("kind") == kind for e in drafts) for kind in DRAFT_KINDS + ("blocked",)}
    produced = [e for e in drafts if e.get("kind") in DRAFT_KINDS]
    sent = sum(e.get("status") == "sent" for e in sends)
    failed = sum(e.get("ok") is False for e in sends)
    model_path = [e for e in drafts if e.get("kind") in ("model", "fallback") and isinstance(e.get("ms"), int)]
    fetches = [e for e in events if e["type"] == "fetch"]
    latencies = [e["ms"] for e in model_path]
    both = [e for e in drafts if e.get("message_language") and e.get("reply_language")]

    totals = {
        "messages_seen": _seen(fetches),
        "drafts": len(produced),
        "drafts_model": kinds["model"],
        "drafts_template": kinds["template"],
        "drafts_fallback": kinds["fallback"],
        "drafts_decision_locked": kinds["decision_locked"],
        "blocked_injection": kinds["blocked"],
        "translations": sum(e["type"] == "translate" and not e.get("skipped") and not e.get("cached") for e in events),
        "dry_runs": sum(e["type"] == "dry_run" for e in events) + sum(e.get("status") == "dry_run" for e in sends),
        "sent": sent,
        "send_failed": failed,
        "errors": sum(_is_error(e) for e in events),
    }
    rates = {
        "model_success_rate": _rate(kinds["model"], kinds["model"] + kinds["fallback"]),
        "fallback_rate": _rate(kinds["fallback"], len(produced)),
        "language_match_rate": _rate(sum(e["message_language"] == e["reply_language"] for e in both), len(both)),
        "send_success_rate": _rate(sent, sent + failed),
    }
    latency = {"count": len(latencies), "avg": int(sum(latencies) / len(latencies)) if latencies else None,
               "p50": _percentile(latencies, 0.5), "p90": _percentile(latencies, 0.9),
               "max": max(latencies) if latencies else None}

    checks = {}
    for e in everything:
        if e["type"] == "check":
            checks[e.get("channel")] = {"ok": bool(e.get("ok")), "at": e["ts"], "detail": e.get("detail") or ""}
    rows, keys = [], list(adapters)
    keys += sorted({e.get("channel") for e in events if e.get("channel") and e.get("channel") not in adapters})
    for key in keys:
        adapter = adapters.get(key)
        status = adapter.status() if adapter else {"label": key, "mode": "bot"}
        mine = [e for e in events if e.get("channel") == key]
        rows.append({
            "key": key, "name": status.get("label") or key, "live": status.get("mode") == "live", "mode": status.get("mode") or "",
            "messages": _seen([e for e in fetches if e.get("channel") == key]),
            "drafts": sum(e["type"] == "draft" and e.get("kind") in DRAFT_KINDS for e in mine),
            "sent": sum(e["type"] == "send" and e.get("status") == "sent" for e in mine),
            "errors": sum(_is_error(e) for e in mine),
            "last_check": checks.get(key),
        })

    models = {}
    for e in produced:
        if e.get("model"):
            models.setdefault(e["model"], []).append(e.get("ms"))
    model_rows = []
    for name, ms in sorted(models.items()):
        timed = [v for v in ms if isinstance(v, int)]
        model_rows.append({"model": name, "drafts": len(ms), "avg_ms": int(sum(timed) / len(timed)) if timed else None})

    daily = []
    for offset in range(days):
        date = (start + timedelta(days=offset)).date().isoformat()
        today = [e for e in events if e["ts"][:10] == date]
        daily.append({"date": date, "drafts": sum(e["type"] == "draft" and e.get("kind") in DRAFT_KINDS for e in today),
                      "sent": sum(e["type"] == "send" and e.get("status") == "sent" for e in today),
                      "errors": sum(_is_error(e) for e in today)})

    return {
        "generated_at": now.isoformat(timespec="seconds"), "window_days": days,
        "totals": totals, "rates": rates, "latency_ms": latency, "channels": rows, "models": model_rows,
        "daily": daily, "benchmark": _read_json("benchmark.json"), "tests": _read_json("test_report.json"),
    }
