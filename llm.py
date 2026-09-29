import json
import re
import urllib.error
import urllib.request

PROVIDERS = {
    "anthropic": {
        "label": "Claude (Anthropic)",
        "default_model": "claude-sonnet-5",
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
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-2.5-pro",
        ],
    },
    "groq": {
        "label": "Groq",
        "default_model": "llama-3.3-70b-versatile",
        "key_field": "groq_api_key",
        "free": True,
        "base_url": "https://api.groq.com/openai/v1",
    },
    "openrouter": {
        "label": "OpenRouter",
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
        "key_field": "openrouter_api_key",
        "free": True,
        "base_url": "https://openrouter.ai/api/v1",
    },
    "ollama": {
        "label": "Ollama (yerel)",
        "default_model": "llama3.1",
        "key_field": None,
        "free": True,
    },
}

# Quota exhausted, model unknown/retired, or temporarily overloaded: worth trying the next model.
FALLBACK_STATUSES = {404, 429, 500, 503}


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
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:300]
        raise LLMHTTPError(e.code, f"HTTP {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Bağlantı kurulamadı: {e.reason}") from None


def _call_anthropic(settings, model, system_prompt, user_message):
    from anthropic import Anthropic

    client = Anthropic(api_key=settings["anthropic_api_key"])
    resp = client.messages.create(
        model=model,
        max_tokens=1200,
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
        "max_tokens": 1200,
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


def parse_json(text):
    """Pull the first JSON object out of a model response; None if there isn't a valid one."""
    text = re.sub(r"```(?:json)?", "", text).strip()
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _parse_decision(text):
    data = parse_json(text)
    if data is None:
        return {"should_reply": False, "reason": "Model cevabı ayrıştırılamadı", "reply": ""}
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
        base = settings.get("ollama_url", "http://localhost:11434").rstrip("/") + "/v1"
        text = _call_openai_compatible(base, None, model, system_prompt, user_message)
    else:
        extra = {"X-Title": "Mail Bot"} if provider == "openrouter" else None
        text = _call_openai_compatible(
            info["base_url"], settings[info["key_field"]], model, system_prompt, user_message, extra
        )
    return text, model
