const $ = (id) => document.getElementById(id);

const STATUS_LABELS = {
  sent: "Gönderildi",
  skipped: "Atlandı",
  dry_run: "Deneme",
  error: "Hata",
};

const SECRET_KEYS = ["anthropic_api_key", "gemini_api_key", "groq_api_key", "openrouter_api_key"];

const PROVIDER_HINTS = {
  gemini: 'Ücretsiz anahtar: <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a> — Google hesabınızla giriş yapıp "Create API key" deyin. Varsayılan model en güçlü ücretsiz model olan <strong>Gemini 3.8 Flash</strong>; günlük kota dolarsa bot otomatik olarak sıradaki ücretsiz modele geçer.<br><strong>Gizlilik:</strong> Google, ücretsiz katmanda gönderilen verileri ürünlerini geliştirmek için kullanabilir — yani gelen e-postalarınızın içeriği de. Hassas yazışmalarınız varsa ücretli katmanı, Claude\'u veya bilgisayarınızda çalışan Ollama\'yı tercih edin.',
  groq: 'Ücretsiz anahtar: <a href="https://console.groq.com/keys" target="_blank" rel="noopener">console.groq.com/keys</a> — çok hızlı, dakikalık istek sınırı var.',
  openrouter: 'Ücretsiz anahtar: <a href="https://openrouter.ai/keys" target="_blank" rel="noopener">openrouter.ai/keys</a> — adı ":free" ile biten modeller ücretsizdir.',
  ollama: 'Anahtar gerekmez. <a href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com</a> adresinden kurup terminalde <code>ollama pull llama3.1</code> çalıştırın.',
  anthropic: 'Ücretli: <a href="https://console.anthropic.com/" target="_blank" rel="noopener">console.anthropic.com</a> üzerinden anahtar alınır, kullandıkça ödenir.',
};

let currentSettings = {};
let providers = {};
let pollTimer = null;

function updateProviderUI() {
  const p = $("llm_provider").value;
  document.querySelectorAll("[data-provider]").forEach((row) => {
    row.hidden = row.dataset.provider !== p;
  });
  $("providerHint").innerHTML = PROVIDER_HINTS[p] || "";
  $("llm_model").placeholder = providers[p] ? providers[p].default_model : "";
  const models = (providers[p] && providers[p].models) || [];
  $("modelOptions").innerHTML = models.map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
}

$("llm_provider").addEventListener("change", () => {
  $("llm_model").value = "";
  updateProviderUI();
});

// ---- tabs -----------------------------------------------------------
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $("tab-" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "logs") loadLogs();
  });
});

$("provider").addEventListener("change", () => {
  $("customHosts").hidden = $("provider").value !== "custom";
});

// ---- settings ---------------------------------------------------------
async function loadSettings() {
  const res = await fetch("/api/settings");
  const s = await res.json();
  currentSettings = s;

  $("provider").value = s.provider || "gmail";
  $("customHosts").hidden = $("provider").value !== "custom";
  $("email").value = s.email || "";
  $("display_name").value = s.display_name || "";
  $("app_password").placeholder = s.has_app_password ? "•••• kayıtlı (değiştirmek için yazın)" : "•••• •••• •••• ••••";
  $("llm_provider").value = s.llm_provider || "gemini";
  $("llm_model").value = s.llm_model || "";
  $("ollama_url").value = s.ollama_url || "";
  SECRET_KEYS.forEach((k) => {
    const input = $(k);
    if (!input.dataset.origPlaceholder) input.dataset.origPlaceholder = input.placeholder;
    input.value = "";
    input.placeholder = s["has_" + k] ? "•••• kayıtlı (değiştirmek için yazın)" : input.dataset.origPlaceholder;
  });
  updateProviderUI();
  $("persona_instructions").value = s.persona_instructions || "";
  $("signature").value = s.signature || "";
  $("poll_interval_seconds").value = s.poll_interval_seconds || 60;
  $("dry_run").checked = !!s.dry_run;
  $("ignore_keywords").value = (s.ignore_keywords || []).join(", ");
  $("imap_combo").value = `${s.imap_host || ""}:${s.imap_port || ""}`;
  $("smtp_combo").value = `${s.smtp_host || ""}:${s.smtp_port || ""}`;
}

function parseHostPort(value, fallbackHost, fallbackPort) {
  if (!value || !value.includes(":")) return { host: fallbackHost, port: fallbackPort };
  const [host, port] = value.split(":");
  return { host: host.trim(), port: parseInt(port, 10) || fallbackPort };
}

$("saveBtn").addEventListener("click", async () => {
  const payload = {
    provider: $("provider").value,
    email: $("email").value.trim(),
    display_name: $("display_name").value.trim(),
    app_password: $("app_password").value,
    llm_provider: $("llm_provider").value,
    llm_model: $("llm_model").value.trim(),
    ollama_url: $("ollama_url").value.trim(),
    persona_instructions: $("persona_instructions").value,
    signature: $("signature").value,
    poll_interval_seconds: parseInt($("poll_interval_seconds").value, 10) || 60,
    dry_run: $("dry_run").checked,
    ignore_keywords: $("ignore_keywords").value.split(",").map((s) => s.trim()).filter(Boolean),
  };

  SECRET_KEYS.forEach((k) => (payload[k] = $(k).value.trim()));
  $("app_password").value = "";

  if (payload.provider === "custom") {
    const imap = parseHostPort($("imap_combo").value, "", 993);
    const smtp = parseHostPort($("smtp_combo").value, "", 587);
    payload.imap_host = imap.host;
    payload.imap_port = imap.port;
    payload.smtp_host = smtp.host;
    payload.smtp_port = smtp.port;
  }

  const saveMsg = $("saveMsg");
  saveMsg.textContent = "Kaydediliyor…";
  saveMsg.className = "msg";
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (data.ok) {
      saveMsg.textContent = "Kaydedildi ✓";
      saveMsg.className = "msg ok";
      await loadSettings();
    } else {
      throw new Error("Kaydedilemedi");
    }
  } catch (e) {
    saveMsg.textContent = "Hata: " + e.message;
    saveMsg.className = "msg err";
  }
  setTimeout(() => (saveMsg.textContent = ""), 4000);
});

// ---- status / start-stop ---------------------------------------------
async function refreshStatus() {
  const res = await fetch("/api/status");
  const s = await res.json();
  const dot = $("statusDot");
  const text = $("statusText");
  const toggleBtn = $("toggleBtn");

  if (s.last_error) {
    dot.className = "dot error";
    text.textContent = "Hata: " + s.last_error;
  } else if (s.running) {
    dot.className = "dot on";
    text.textContent = "Çalışıyor" + (s.last_check ? " · son kontrol: " + s.last_check : "");
  } else {
    dot.className = "dot off";
    text.textContent = "Durduruldu";
  }

  if (s.running) {
    toggleBtn.textContent = "Botu Durdur";
    toggleBtn.classList.add("stop");
  } else {
    toggleBtn.textContent = "Botu Başlat";
    toggleBtn.classList.remove("stop");
  }
}

$("toggleBtn").addEventListener("click", async () => {
  const footerMsg = $("footerMsg");
  const isRunning = $("toggleBtn").textContent.includes("Durdur");
  $("toggleBtn").disabled = true;
  try {
    const res = await fetch(isRunning ? "/api/stop" : "/api/start", { method: "POST" });
    const data = await res.json();
    footerMsg.textContent = data.message || "";
    footerMsg.className = data.ok ? "msg ok" : "msg err";
  } finally {
    $("toggleBtn").disabled = false;
    await refreshStatus();
  }
  setTimeout(() => (footerMsg.textContent = ""), 5000);
});

$("checkNowBtn").addEventListener("click", async () => {
  const footerMsg = $("footerMsg");
  $("checkNowBtn").disabled = true;
  footerMsg.textContent = "Kontrol ediliyor…";
  footerMsg.className = "msg";
  try {
    const res = await fetch("/api/check-now", { method: "POST" });
    const data = await res.json();
    footerMsg.textContent = data.message || "";
    footerMsg.className = data.ok ? "msg ok" : "msg err";
    await loadLogs();
  } finally {
    $("checkNowBtn").disabled = false;
    await refreshStatus();
  }
  setTimeout(() => (footerMsg.textContent = ""), 5000);
});

// ---- logs ---------------------------------------------------------------
function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str || "";
  return div.innerHTML;
}

async function loadLogs() {
  const res = await fetch("/api/logs");
  const logs = await res.json();
  const list = $("logsList");
  if (!logs.length) {
    list.innerHTML = '<p class="empty">Henüz kayıt yok.</p>';
    return;
  }
  list.innerHTML = logs
    .map((log) => {
      const badge = STATUS_LABELS[log.status] || log.status;
      const reply = log.reply_text
        ? `<div class="log-reply">${escapeHtml(log.reply_text)}</div>`
        : "";
      const reason = log.reason
        ? `<div class="log-reason">${escapeHtml(log.reason)}</div>`
        : "";
      return `
        <div class="log-item">
          <div class="log-top">
            <span class="log-from">${escapeHtml(log.from)}</span>
            <span class="badge ${log.status}">${badge}</span>
          </div>
          <div class="log-subject">${escapeHtml(log.subject)}</div>
          ${reply}
          ${reason}
          <div class="log-time">${escapeHtml(log.timestamp)}${log.model ? " · " + escapeHtml(log.model) : ""}</div>
        </div>`;
    })
    .join("");
}

$("refreshLogsBtn").addEventListener("click", loadLogs);

$("testLlmBtn").addEventListener("click", async () => {
  const box = $("testResult");
  const btn = $("testLlmBtn");
  btn.disabled = true;
  box.hidden = false;
  box.innerHTML = '<p class="empty">Yapay zeka örnek bir e-postaya cevap yazıyor… (kaydedilmiş ayarlar kullanılır)</p>';
  try {
    const res = await fetch("/api/test-llm", { method: "POST" });
    const data = await res.json();
    if (!data.ok) {
      box.innerHTML = `<h2>Test başarısız</h2><div class="log-reason msg err">${escapeHtml(data.message)}</div>`;
      return;
    }
    const d = data.decision;
    box.innerHTML = `
      <h2>Test sonucu</h2>
      <div class="log-subject"><strong>Örnek e-posta</strong> — ${escapeHtml(data.sample.sender)} · ${escapeHtml(data.sample.subject)}</div>
      <div class="log-reply">${escapeHtml(data.sample.body)}</div>
      <div class="log-subject" style="margin-top:12px"><strong>Botun cevabı</strong>
        <span class="badge ${d.should_reply ? "sent" : "skipped"}">${d.should_reply ? "Cevap verir" : "Atlar"}</span></div>
      ${d.reply ? `<div class="log-reply">${escapeHtml(d.reply)}</div>` : ""}
      <div class="log-reason">${escapeHtml(d.reason)}</div>
      <div class="log-reason">Kullanılan model: ${escapeHtml(d.model)}</div>`;
  } catch (e) {
    box.innerHTML = `<h2>Test başarısız</h2><div class="log-reason msg err">${escapeHtml(e.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});

// ---- init ---------------------------------------------------------------
async function init() {
  providers = await (await fetch("/api/providers")).json();
  await loadSettings();
  await refreshStatus();
  await loadLogs();
  pollTimer = setInterval(refreshStatus, 5000);
}

init();
