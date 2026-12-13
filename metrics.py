"""Usage numbers for the progress report, counted only from what really happened.

Every draft, translation, send and connection test appends one line to data/events.jsonl; /api/metrics adds
them up. Nothing here is estimated: a number with no events behind it is 0 or null. Event lines never hold
message text or settings values, and any saved secret that slips into a detail string is masked.
"""
import base64
import json
import math
import os
import re
import threading
from datetime import datetime, timedelta

import storage

MAX_LINES = 20000
TRIM_EVERY = 200  # writes between line-count checks
DETAIL_LIMIT = 200
DRAFT_KINDS = ("model", "template", "fallback", "decision_locked")
ROUTES = ("dashboard", "auto", "compose", "live_check")
SEND_STATUSES = ("sent", "dry_run", "simulated", "failed", "skipped")
ERROR_TYPES = ("fetch", "check", "send", "error", "rewrite")
REWRITE_SOURCES = ("llm", "rule", "unchanged")
GUARD_REASONS = ("none", "guard", "offline", "injection", "parse")
RAG_MODES = ("hybrid", "bm25", "vector", "off")
# The reply's own language is only judged on a text long enough to tell, and only when the lexicon is sure.
REPLY_LANGUAGE_MIN_CHARS = 40
REPLY_LANGUAGE_MIN_CONFIDENCE = 0.6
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
                with open(path, encoding="utf-8", errors="replace") as f:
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


def text_language(text):
    """'tr' | 'en' | '' for the reply text itself: '' when it is short or the lexicon is not sure."""
    text = str(text or "")
    if len(text.strip()) < REPLY_LANGUAGE_MIN_CHARS:
        return ""
    try:
        import lexicon  # lazy: metrics must load even if the lexicon cannot
        language, confidence = lexicon.detect_language(text)
    except Exception:
        return ""
    return language if confidence >= REPLY_LANGUAGE_MIN_CONFIDENCE else ""


def rag_fields(result):
    """Retrieval counts of a draft (rag.py): mode, hits, time, dropped chunks, unsupported facts. Counts only:
    no source names, snippets or facts. {} when the draft did not search (templates, blocked, decision lock)."""
    sources = result.get("sources")
    if not isinstance(sources, dict) or not sources.get("searched"):
        return {}
    mode = sources.get("mode") if sources.get("mode") in RAG_MODES else "off"
    return {"rag_mode": mode, "rag_kb": len(sources.get("kb") or []), "rag_history": len(sources.get("history") or []),
            "rag_ms": _int(sources.get("ms")), "rag_dropped": _int(sources.get("dropped")),
            "unsupported_facts": len(result.get("unsupported_facts") or [])}


def record_draft(channel, result, ms, message_language="", route="dashboard"):
    # text_language is only the detected code; the reply text itself is never written.
    record("draft", channel=channel, kind=draft_kind(result), model=result.get("model") or "", ms=int(ms),
           message_language=message_language or "", reply_language=result.get("language") or "", route=route,
           text_language=text_language(result.get("text")),
           **({"invented_decision": True} if result.get("guarded_from") else {}), **rag_fields(result))


def record_send(channel, status, ok, route="dashboard"):
    record("send", channel=channel, status=status, ok=bool(ok), route=route)


def _read_events():
    return _load()[0]


def _load():
    """(valid events, line count). A torn multibyte character at the end must not break the page."""
    try:
        with _lock, open(_path("events.jsonl"), encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return [], 0
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (isinstance(event, dict) and isinstance(event.get("ts"), str) and isinstance(event.get("type"), str)
                and isinstance(event.get("channel", ""), str) and isinstance(event.get("model", ""), str)):
            events.append(event)
    return events, len(lines)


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


def percentile(values, q):
    """Nearest-rank percentile: the smallest value with at least q of the values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(round(q * len(ordered), 9))  # round: 0.7 * 10 is 7.000000000000001 in floats
    return ordered[min(len(ordered) - 1, max(0, rank - 1))]


_percentile = percentile


def _spread(values):
    return {"count": len(values), "avg": int(sum(values) / len(values)) if values else None,
            "p50": percentile(values, 0.5), "p90": percentile(values, 0.9), "max": max(values) if values else None}


def _is_error(event):
    return event.get("ok") is False


def summarize(days, adapters):
    now = datetime.now()
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    everything, total_lines = _load()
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
    # Real language check: the language read from the reply text against the one asked for (or the message's).
    judged = [e for e in drafts if e.get("text_language") and (e.get("reply_language") or e.get("message_language"))]
    rewrites = [e for e in events if e["type"] == "rewrite" and e.get("ok") is not False]
    errors = [e for e in events if _is_error(e)]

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
        "errors": len(errors),
        "rewrites": len(rewrites),
        "system_errors": sum(e["type"] != "check" for e in errors),  # connection tests the user ran are not faults
    }
    rates = {
        "model_success_rate": _rate(kinds["model"], kinds["model"] + kinds["fallback"]),
        "fallback_rate": _rate(kinds["fallback"], len(produced)),
        "language_match_rate": _rate(sum(e["message_language"] == e["reply_language"] for e in both), len(both)),
        "send_success_rate": _rate(sent, sent + failed),
        "reply_language_ok_rate": _rate(sum(e["text_language"] == (e.get("reply_language") or e["message_language"])
                                            for e in judged), len(judged)),
    }
    rates_n = {"model_success_rate": kinds["model"] + kinds["fallback"], "fallback_rate": len(produced),
               "language_match_rate": len(both), "send_success_rate": sent + failed,
               "reply_language_ok_rate": len(judged)}
    latency = _spread(latencies)
    timed = lambda pick: [e["ms"] for e in drafts if pick(e) and isinstance(e.get("ms"), int)]  # noqa: E731
    latency["by_kind"] = {
        "model": _spread(timed(lambda e: e.get("kind") == "model")),
        # the model ran, then its invented decision was replaced by the neutral reply
        "guarded": _spread(timed(lambda e: e.get("kind") == "decision_locked" and e.get("invented_decision") is True)),
        "fallback": _spread(timed(lambda e: e.get("kind") == "fallback")),  # time until the model was found offline
    }

    checks = {}
    for e in everything:  # the newest by time, not by line order
        if e["type"] == "check" and e["ts"] >= (checks.get(e.get("channel")) or {}).get("at", ""):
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

    by_tone = {}
    for e in rewrites:
        tone = e.get("tone") if isinstance(e.get("tone"), str) and e.get("tone") else "?"
        row = by_tone.setdefault(tone, {"count": 0, "llm": 0, "rule": 0, "unchanged": 0, "guarded": 0})
        row["count"] += 1
        if e.get("source") in REWRITE_SOURCES:
            row[e["source"]] += 1
        row["guarded"] += e.get("guard_reason") == "guard"
    reasons = {r: sum(e.get("guard_reason") == r for e in rewrites) for r in GUARD_REASONS}
    reasons["unknown"] = sum(e.get("guard_reason") not in GUARD_REASONS for e in rewrites)  # events before the field

    route_of = lambda e: e.get("route") or "dashboard"  # noqa: E731  (old events had no route)
    searched = [e for e in drafts if isinstance(e.get("rag_mode"), str)]  # drafts that ran retrieval
    rag_ms = [e["rag_ms"] for e in searched if isinstance(e.get("rag_ms"), int)]
    rag = {"drafts": len(searched),
           "drafts_with_sources": sum(_int(e.get("rag_kb")) + _int(e.get("rag_history")) > 0 for e in searched),
           "kb_hits": sum(_int(e.get("rag_kb")) for e in searched),
           "history_hits": sum(_int(e.get("rag_history")) for e in searched),
           "dropped_injection": sum(_int(e.get("rag_dropped")) for e in searched),
           "avg_ms": int(sum(rag_ms) / len(rag_ms)) if rag_ms else None, "p90_ms": percentile(rag_ms, 0.9),
           "unsupported_drafts": sum(_int(e.get("unsupported_facts")) > 0 for e in searched),
           "modes": {m: sum(e.get("rag_mode") == m for e in searched) for m in RAG_MODES}}
    decisions = [e for e in events if e["type"] == "decision"]
    oldest = min((e["ts"] for e in everything), default=None)

    return {
        "generated_at": now.isoformat(timespec="seconds"), "window_days": days,
        "totals": totals, "rates": rates, "latency_ms": latency, "channels": rows, "models": model_rows,
        "daily": daily, "benchmark": _read_json("benchmark.json"), "tests": _read_json("test_report.json"),
        "rates_n": rates_n,
        "rewrites": {"by_tone": by_tone, "source": {s: sum(e.get("source") == s for e in rewrites) for s in REWRITE_SOURCES},
                     "guarded": reasons["guard"], "guard_reasons": reasons},
        "errors_by_type": {**{t: sum(e["type"] == t for e in errors) for t in ERROR_TYPES},
                           "other": sum(e["type"] not in ERROR_TYPES for e in errors)},
        "routes": {r: {"drafts": sum(route_of(e) == r for e in produced), "sends": sum(route_of(e) == r for e in sends)}
                   for r in ROUTES},
        "sends_by_status": {**{s: sum(e.get("status") == s for e in sends) for s in SEND_STATUSES},
                            "other": sum(e.get("status") not in SEND_STATUSES for e in sends)},
        "decisions": {"no_reply": sum(not e.get("parse_failed") for e in decisions),
                      "parse_failed": sum(bool(e.get("parse_failed")) for e in decisions)},
        "coverage": {"events_in_window": len(events), "oldest_ts": oldest, "total_lines": total_lines,
                     "truncated": total_lines >= MAX_LINES},
        "rag": rag,
    }
