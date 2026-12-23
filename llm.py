import json
import re
import threading
import urllib.error
import urllib.request

PROVIDERS = {
    "anthropic": {
        "label": "Claude (Anthropic)",
        "default_model": "claude-sonnet-5-6",
        "key_field": "anthropic_api_key",
        "free": False,
    },
    "gemini": {
        "label": "Google Gemini",
        "default_model": "gemini-3.8-flash",
        "key_field": "gemini_api_key",
        "free": True,
        # Free-tier text models, strongest first; used as fallbacks when a model's quota runs out.
        "models": [
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash-lite",
        ],
    },
    "groq": {
        "label": "Groq",
        "default_model": "openai/gpt-oss-120b",
        "key_field": "groq_api_key",
        "free": True,
        "base_url": "https://api.groq.com/openai/v1",
    },
    "openrouter": {
        "label": "OpenRouter",
        "default_model": "google/gemma-4-31b-it:free",
        "key_field": "openrouter_api_key",
        "free": True,
        "base_url": "https://openrouter.ai/api/v1",
    },
    "ollama": {
        "label": "Ollama (yerel)",
        "default_model": "qwen3.5:4b",
        "key_field": None,
        "free": True,
        "local": True,
    },
}

# Quota exhausted, model unknown/retired, or temporarily overloaded: worth trying the next model.
FALLBACK_STATUSES = {404, 429, 500, 503}
MAX_TOKENS = 4096  # models that think first spend part of this before the answer


class LLMHTTPError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def missing_config(settings):
    """Return an error message if the selected provider isn't configured, else None."""
    provider = settings.get("llm_provider", "anthropic")
    info = PROVIDERS.get(provider)
    if not info:
        return f"Bilinmeyen yapay zeka sağlayıcısı: {provider}"
    if info["key_field"] and not settings.get(info["key_field"]):
        return f"Önce {info['label']} API anahtarını kaydedin."
    if provider == "ollama" and not settings.get("ollama_url"):
        return "Önce Ollama adresini kaydedin."
    return None


def _build_prompts(settings, sender, subject, body):
    system_prompt = (
        "Sen bir kullanıcının e-posta kutusuna gelen mesajları inceleyip, gerekiyorsa onun adına "
        "otomatik cevap taslağı hazırlayan bir asistansın.\n\n"
        "Önce bu e-postanın gerçekten kişisel bir cevap gerektirip gerektirmediğine karar ver. "
        "Bülten, reklam, otomatik bildirim, fatura/kargo bilgilendirmesi, spam veya yanıt beklemeyen "
        "e-postalara CEVAP VERME (should_reply=false). Bir kişiden gelen gerçek bir soru, talep, "
        "mesaj veya iş yazışması ise cevap ver (should_reply=true).\n\n"
        "Cevabı, gelen e-postanın diline, tonuna ve içeriğine göre uyarla: resmi bir yazışmaya resmi, "
        "samimi bir mesaja samimi cevap ver; sorulan sorulara tek tek değin; bilmediğin bir bilgiyi "
        "(fiyat, tarih, taahhüt vb.) uydurma, bunun yerine en kısa sürede dönüş yapılacağını söyle.\n\n"
        f"Kullanıcının cevap tarzı hakkındaki talimatları:\n{settings.get('persona_instructions', '')}\n\n"
    )
    if settings.get("signature"):
        system_prompt += f"Cevabın sonuna şu imzayı ekle:\n{settings['signature']}\n\n"

    system_prompt += (
        "SADECE aşağıdaki JSON formatında, başka hiçbir açıklama eklemeden cevap ver:\n"
        '{"should_reply": true veya false, "reason": "kısa gerekçe (Türkçe)", '
        '"reply": "cevap metni, sadece gövde, selamlama ve kapanış dahil (should_reply false ise boş string)"}'
    )
    user_message = f"Gönderen: {sender}\nKonu: {subject}\n\nE-posta içeriği:\n{body}"
    return system_prompt, user_message


def _post_json(url, payload, headers, timeout=90):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "User-Agent": "mailbot/1.0", **headers})  # Groq answers 403 to urllib's own name
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:300]
        raise LLMHTTPError(e.code, f"HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Bağlantı kurulamadı: {e.reason}") from None


def _ollama_base(settings):
    return (settings.get("ollama_url") or "http://localhost:11434").rstrip("/")


_local = threading.local()  # per-thread: the errors of the last local_draft call, for the draft's note


def configured_local_models(settings):
    """{"main": ..., "fallback": ...}: the models local_draft will try, in that order."""
    main = (settings.get("llm_model") or "").strip() if settings.get("llm_provider") == "ollama" else ""
    return {"main": main or PROVIDERS["ollama"]["default_model"],
            "fallback": (settings.get("ollama_fallback_model") or "").strip()}


def is_installed(model, installed):
    """True when `model` is in Ollama's list, by full name or by the part before ':' (qwen3.5 = qwen3.5:latest)."""
    names = set(installed) | {name.split(":")[0] for name in installed}
    return model in names


def missing_local_models(settings, installed):
    """Configured local models (main, fallback) that Ollama does not have."""
    return [m for m in dict.fromkeys(configured_local_models(settings).values()) if m and not is_installed(m, installed)]


def local_errors():
    """[(model, error)] from the last local_draft call in this thread; empty when a model answered."""
    return list(getattr(_local, "errors", []))


def ollama_models(settings):
    """Names of the models installed in the local Ollama server."""
    try:
        with urllib.request.urlopen(_ollama_base(settings) + "/api/tags", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise RuntimeError(f"Ollama'ya ulaşılamadı ({_ollama_base(settings)}): {e.reason}") from None
    return [m.get("name", "") for m in data.get("models") or [] if m.get("name")]


def _call_ollama(settings, model, system_prompt, user_message, images=None, json_mode=True):
    # "format: json" keeps small models on valid JSON, and "think: false" skips the long reasoning
    # pass that thinking models (qwen3.5, gemma4...) otherwise run first.
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.3},
        "system": system_prompt,
        "prompt": user_message,
    }
    if json_mode:
        payload["format"] = "json"
    if images:
        payload["images"] = images
    url = _ollama_base(settings) + "/api/generate"
    # Some runtimes refuse an option (the MLX engine on Apple Silicon answers 501 to "format");
    # drop the refused option and retry, since the prompt itself already asks for JSON.
    for _ in range(3):
        try:
            data = _post_json(url, payload, {}, timeout=300)
            break
        except LLMHTTPError as e:
            message = str(e).lower()
            if "structured output" in message and "format" in payload:
                payload.pop("format")
            elif e.status == 400 and "think" in message and "think" in payload:
                payload.pop("think")
            elif e.status == 404 and "not found" in message:
                raise RuntimeError(
                    f"'{model}' modeli Ollama'da kurulu değil. Terminalde şunu çalıştırın: ollama pull {model}"
                ) from None
            else:
                raise
        except RuntimeError as e:
            raise RuntimeError(f"{e} — Ollama açık mı? (terminalde: ollama serve)") from None
    return data.get("response", "")


def local_draft(settings, system_prompt, user_message, dummy_text):
    """Draft on this computer only, whatever cloud provider is selected: main model, then the fallback, then a
    canned text clearly marked as offline. Returns (text, model, simulated)."""
    models = configured_local_models(settings).values()
    errors = []
    _local.errors = errors
    for model in dict.fromkeys(m for m in models if m):
        try:
            text = _call_ollama(settings, model, system_prompt, user_message)
        except RuntimeError as e:
            errors.append((model, str(e)))  # kept for the note: "not installed" is said, not hidden
            continue
        # JSON that cannot be read must not reach a draft: callers use the raw text when there is no "reply".
        broken = text.lstrip().startswith("{") and parse_json(text) is None
        if text.strip() and not broken:
            _local.errors = []
            return text, model, False
        errors.append((model, "bozuk JSON cevabı" if broken else "boş cevap"))
    return dummy_text, "offline-dummy", True


def _call_anthropic(settings, model, system_prompt, user_message):
    from anthropic import Anthropic

    client = Anthropic(api_key=settings["anthropic_api_key"])
    resp = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return "".join(block.text for block in resp.content if hasattr(block, "text"))


def _call_gemini(settings, model, system_prompt, user_message):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_message}]}],
        # Newer Gemini models spend output tokens on thinking, so leave generous headroom.
        "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 8192},
    }
    data = _post_json(url, payload, {"x-goog-api-key": settings["gemini_api_key"]})
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError):
        raise RuntimeError(f"Gemini boş cevap döndü: {str(data)[:300]}") from None
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _call_gemini_with_fallback(settings, model, system_prompt, user_message):
    """Try the chosen model, then the other free-tier models, until one answers."""
    chain = [model] + [m for m in PROVIDERS["gemini"]["models"] if m != model]
    errors = []
    for candidate in chain:
        try:
            return _call_gemini(settings, candidate, system_prompt, user_message), candidate
        except LLMHTTPError as e:
            if e.status not in FALLBACK_STATUSES:
                raise
            errors.append(f"{candidate}: HTTP {e.status}")
    raise RuntimeError("Hiçbir Gemini modeli cevap vermedi (kota dolmuş olabilir): " + "; ".join(errors))


def _call_openai_compatible(base_url, api_key, model, system_prompt, user_message, extra_headers=None):
    headers = dict(extra_headers or {})
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "max_completion_tokens" if "groq.com" in base_url else "max_tokens": MAX_TOKENS,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    }
    data = _post_json(f"{base_url.rstrip('/')}/chat/completions", payload, headers)
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError):
        raise RuntimeError(f"Beklenmeyen cevap: {str(data)[:300]}") from None


def _first_object(text):
    """The first complete JSON object in text, skipping objects that are a value inside a larger, broken one."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            candidate, end = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        # Followed by , } or ]: this is e.g. the "refund" object of an answer that failed to parse, not the answer.
        if text[end:].lstrip()[:1] in (",", "}", "]"):
            continue
        return candidate
    return None


BARE_KEY = re.compile(r"([{,]\s*)(should_reply|reply|reason|template|refund|recommend|explanation|needs_approval|"
                      r"subject|text|summary|action)\s*:(?=\s*(?:[\x22{\[]|true|false|null))")


def parse_json(text):
    """Pull the first JSON object out of a model response; None if there isn't a valid one."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"```(?:json)?", "", text).strip()
    data = None
    # A stray closing tag with no opening one: everything before it was the model thinking out loud.
    # If nothing parses after it, the tag may sit inside the answer's own text, so the whole text is tried.
    if "</think>" in text:
        data = _first_object(text.rsplit("</think>", 1)[1])
    if data is None:
        data = _first_object(text)
    if data is None:  # seen with qwen3.5:4b, whose engine has no JSON mode: {reply: "..."}
        data = _first_object(BARE_KEY.sub(r'\1"\2":', text))
    if data is None:
        return None
    # Small models sometimes put the whole JSON answer inside the "reply" string
    # ({"reply": "{\"reply\": \"Dear ...\"}"}). Unwrap that once, keeping outer fields.
    inner_text = data.get("reply")
    if isinstance(inner_text, str) and inner_text.lstrip().startswith("{"):
        try:
            inner = json.loads(inner_text.strip())
        except Exception:
            inner = None
        if isinstance(inner, dict) and isinstance(inner.get("reply"), str):
            data = {**inner, **{k: v for k, v in data.items() if k != "reply"}, "reply": inner["reply"]}
    return data


PARSE_FAILED = "Model cevabı ayrıştırılamadı"


def _parse_decision(text):
    data = parse_json(text)
    if data is None:
        return {"should_reply": False, "reason": PARSE_FAILED, "reply": ""}
    return {
        "should_reply": bool(data.get("should_reply")),
        "reason": str(data.get("reason", "")),
        "reply": str(data.get("reply", "")),
    }


def generate_reply(settings, sender, subject, body):
    """Ask the selected LLM whether this email deserves a reply, and if so, draft one.

    Returns a dict: {"should_reply": bool, "reason": str, "reply": str, "model": str}
    """
    system_prompt, user_message = _build_prompts(settings, sender, subject, body)
    text, model = complete(settings, system_prompt, user_message)
    decision = _parse_decision(text)
    decision["model"] = model
    return decision


def look_at_image(settings, system_prompt, user_message, image_b64):
    """Ask a local vision model about one photo. Buyer photos always stay on this computer, whatever the
    reply provider is. Returns (response_text, model_used)."""
    model = (settings.get("evidence_model") or "").strip()
    if not model and settings.get("llm_provider") == "ollama":
        model = (settings.get("llm_model") or "").strip()
    model = model or PROVIDERS["ollama"]["default_model"]
    return _call_ollama(settings, model, system_prompt, user_message, images=[image_b64]), model


def complete(settings, system_prompt, user_message):
    """Send one prompt to the selected provider. Returns (response_text, model_used)."""
    provider = settings.get("llm_provider", "anthropic")
    info = PROVIDERS[provider]
    model = (settings.get("llm_model") or "").strip() or info["default_model"]

    if provider == "anthropic":
        text = _call_anthropic(settings, model, system_prompt, user_message)
    elif provider == "gemini":
        text, model = _call_gemini_with_fallback(settings, model, system_prompt, user_message)
    elif provider == "ollama":
        text = _call_ollama(settings, model, system_prompt, user_message)
    else:
        extra = {"X-Title": "Mail Bot"} if provider == "openrouter" else None
        text = _call_openai_compatible(
            info["base_url"], settings[info["key_field"]], model, system_prompt, user_message, extra
        )
    return text, model
