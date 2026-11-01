const $ = (id) => document.getElementById(id);

const STATUS_LABELS = {
  sent: "Gönderildi",
  skipped: "Atlandı",
  dry_run: "Deneme",
  error: "Hata",
};

const REFUND_STATUS_LABELS = {
  pending: "Onay bekliyor",
  processing: "İşleniyor",
  refunded: "İade yapıldı",
  rejected: "Reddedildi",
  failed: "Başarısız",
};

const REFUND_REASON_LABELS = {
  ITEM_NOT_RECEIVED: "Ürün ulaşmadı",
  ITEM_NOT_AS_DESCRIBED: "Hasarlı / açıklamaya uymuyor",
  BUYER_CANCEL: "Alıcı iptal istedi",
  OTHER_ADJUSTMENT: "Diğer",
};

const SECRET_KEYS = [
  "anthropic_api_key", "gemini_api_key", "groq_api_key", "openrouter_api_key",
  "ebay_client_secret", "ebay_refresh_token",
];

const SOURCE_HINTS = {
  ebay: "Bot, eBay'deki okunmamış alıcı mesajlarını okur, ilgili siparişi (kargo takip numarası, tarih, tutar) bulur ve aynı konuşmaya cevap yazar.",
  gmail: "Bot, e-posta kutunuzdaki okunmamış e-postaları okur ve cevap gerekiyorsa yanıtlar.",
};

const PROVIDER_HINTS = {
  gemini: 'Ücretsiz anahtar: <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a> — Google hesabınızla giriş yapıp "Create API key" deyin. Varsayılan model en güçlü ücretsiz model olan <strong>Gemini 3.8 Flash</strong>; günlük kota dolarsa bot otomatik olarak sıradaki ücretsiz modele geçer.<br><strong>Gizlilik:</strong> Google, ücretsiz katmanda gönderilen verileri ürünlerini geliştirmek için kullanabilir — yani gelen mesajlarınızın içeriği de. Hassas yazışmalarınız varsa ücretli katmanı, Claude\'u veya bilgisayarınızda çalışan Ollama\'yı tercih edin.',
  groq: 'Ücretsiz anahtar: <a href="https://console.groq.com/keys" target="_blank" rel="noopener">console.groq.com/keys</a> — çok hızlı, dakikalık istek sınırı var.',
  openrouter: 'Ücretsiz anahtar: <a href="https://openrouter.ai/keys" target="_blank" rel="noopener">openrouter.ai/keys</a> — adı ":free" ile biten modeller ücretsizdir.',
  ollama: '<strong>Tamamen yerel:</strong> mesajlar bilgisayarınızdan hiç çıkmaz, anahtar ve ücret yok. <a href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com</a> adresinden kurup terminalde <code>ollama pull qwen3.5:4b</code> çalıştırın.',
  anthropic: 'Ücretli: <a href="https://console.anthropic.com/" target="_blank" rel="noopener">console.anthropic.com</a> üzerinden anahtar alınır, kullandıkça ödenir.',
};

let providers = {};
let currentSource = "ebay";
let isDemo = false;

function showDemoBanner(message) {
  if (document.getElementById("demoBanner")) return;
  const banner = document.createElement("div");
  banner.id = "demoBanner";
  banner.className = "demo-banner";
  banner.textContent = message;
  document.querySelector(".container").prepend(banner);
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str == null ? "" : String(str);
  return div.innerHTML;
}

function flash(el, text, ok, ms = 5000) {
  el.textContent = text || "";
  el.className = ok === undefined ? "msg" : ok ? "msg ok" : "msg err";
  if (ms) setTimeout(() => (el.textContent = ""), ms);
}

// ---- source (eBay / e-posta) --------------------------------------------
function applySource(source) {
  currentSource = source;
  document.querySelectorAll("#sourcePicker button").forEach((b) => {
    b.classList.toggle("active", b.dataset.value === source);
  });
  document.querySelectorAll("[data-source]").forEach((el) => {
    el.hidden = el.dataset.source !== source;
  });
  $("sourceHint").textContent = SOURCE_HINTS[source] || "";
  const activeTab = document.querySelector(".tab-btn.active");
  if (activeTab && activeTab.hidden) showTab("settings");
}

document.querySelectorAll("#sourcePicker button").forEach((b) => {
  b.addEventListener("click", () => applySource(b.dataset.value));
});

// ---- yapay zeka sağlayıcısı ------------------------------------------------
function updateProviderUI() {
  const p = $("llm_provider").value;
  document.querySelectorAll("[data-provider]").forEach((row) => {
    row.hidden = row.dataset.provider !== p;
  });
  $("providerHint").innerHTML = PROVIDER_HINTS[p] || "";
  $("llm_model").placeholder = providers[p] ? providers[p].default_model : "";
  const models = (providers[p] && providers[p].models) || [];
  $("modelOptions").innerHTML = models.map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
  if (p === "ollama") loadOllamaModels();
}

async function loadOllamaModels() {
  const status = document.createElement("div");
  status.className = "log-reason";
  status.textContent = "Ollama kontrol ediliyor…";
  $("providerHint").appendChild(status);
  try {
    const data = await (await fetch("/api/ollama/models")).json();
    if ($("llm_provider").value !== "ollama") return;
    if (data.demo) {
      status.className = "log-reason";
      status.textContent = "Demo: yerel model (qwen3.5:4b) satıcının bilgisayarında çalışır, bu sunucuda değil.";
      return;
    }
    if (!data.ok) {
      status.className = "log-reason msg err";
      status.textContent = data.message;
      return;
    }
    $("modelOptions").innerHTML = data.models.map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
    status.className = data.models.length ? "log-reason msg ok" : "log-reason warn";
    status.textContent = data.models.length
      ? `Ollama çalışıyor. Kurulu modeller: ${data.models.join(", ")}`
      : "Ollama çalışıyor ama hiç model kurulu değil.";
  } catch (e) {
    status.className = "log-reason msg err";
    status.textContent = "Ollama kontrol edilemedi: " + e.message;
  }
}

$("llm_provider").addEventListener("change", () => {
  $("llm_model").value = "";
  updateProviderUI();
});

// ---- sekmeler ---------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  if (name === "logs") loadLogs();
  if (name === "refunds") loadRefunds();
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => showTab(btn.dataset.tab));
});

$("provider").addEventListener("change", () => {
  $("customHosts").hidden = $("provider").value !== "custom";
});

// ---- hazır mesajlar ---------------------------------------------------------
function templateBlock(t = { name: "", when: "", text: "" }) {
  const wrap = document.createElement("div");
  wrap.className = "template-item";
  wrap.innerHTML = `
    <div class="row">
      <label>Adı
        <input type="text" class="t-name" placeholder="Örn: Siparişim nerede">
      </label>
      <button type="button" class="btn small danger t-remove">Sil</button>
    </div>
    <div class="row">
      <label class="full">Ne zaman kullanılsın? (yapay zeka bu açıklamaya bakarak seçer)
        <input type="text" class="t-when" placeholder="Örn: The buyer asks where their order is or says it hasn't arrived.">
      </label>
    </div>
    <div class="row">
      <label class="full">Mesaj
        <textarea class="t-text" rows="7"></textarea>
      </label>
    </div>`;
  wrap.querySelector(".t-name").value = t.name || "";
  wrap.querySelector(".t-when").value = t.when || "";
  wrap.querySelector(".t-text").value = t.text || "";
  wrap.querySelector(".t-remove").addEventListener("click", () => wrap.remove());
  return wrap;
}

function renderTemplates(templates) {
  const list = $("templatesList");
  list.innerHTML = "";
  (templates || []).forEach((t) => list.appendChild(templateBlock(t)));
}

function collectTemplates() {
  return [...document.querySelectorAll(".template-item")]
    .map((el) => ({
      name: el.querySelector(".t-name").value.trim(),
      when: el.querySelector(".t-when").value.trim(),
      text: el.querySelector(".t-text").value,
    }))
    .filter((t) => t.name && t.text.trim());
}

$("addTemplateBtn").addEventListener("click", () => {
  const block = templateBlock();
  $("templatesList").appendChild(block);
  block.querySelector(".t-name").focus();
});

// ---- ayarlar ------------------------------------------------------------------
async function loadSettings() {
  const s = await (await fetch("/api/settings")).json();

  applySource(s.source || "ebay");

  $("ebay_env").value = s.ebay_env || "production";
  $("ebay_username").value = s.ebay_username || "";
  $("ebay_client_id").value = s.ebay_client_id || "";
  $("ebay_instructions").value = s.ebay_instructions || "";
  renderTemplates(s.templates);
  $("auto_refund").checked = !!s.auto_refund;
  $("refund_evidence_threshold").value = s.refund_evidence_threshold ?? 20;
  $("refund_volume_percent").value = s.refund_volume_percent ?? 3;
  $("evidence_model").value = s.evidence_model || "";
  $("refund_min_days_after_shipping").value = s.refund_min_days_after_shipping ?? 10;
  $("refund_daily_limit").value = s.refund_daily_limit ?? 3;
  $("refund_message").value = s.refund_message || "";

  $("provider").value = s.provider || "gmail";
  $("customHosts").hidden = $("provider").value !== "custom";
  $("email").value = s.email || "";
  $("display_name").value = s.display_name || "";
  $("app_password").value = "";
  $("app_password").placeholder = s.has_app_password ? "•••• kayıtlı (değiştirmek için yazın)" : "•••• •••• •••• ••••";
  $("imap_combo").value = `${s.imap_host || ""}:${s.imap_port || ""}`;
  $("smtp_combo").value = `${s.smtp_host || ""}:${s.smtp_port || ""}`;
  $("persona_instructions").value = s.persona_instructions || "";
  $("signature").value = s.signature || "";
  $("ignore_keywords").value = (s.ignore_keywords || []).join(", ");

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

  $("poll_interval_seconds").value = s.poll_interval_seconds || 60;
  $("dry_run").checked = !!s.dry_run;
}

function parseHostPort(value, fallbackHost, fallbackPort) {
  if (!value || !value.includes(":")) return { host: fallbackHost, port: fallbackPort };
  const [host, port] = value.split(":");
  return { host: host.trim(), port: parseInt(port, 10) || fallbackPort };
}

async function saveSettings() {
  const payload = {
    source: currentSource,
    ebay_env: $("ebay_env").value,
    ebay_username: $("ebay_username").value.trim(),
    ebay_client_id: $("ebay_client_id").value.trim(),
    ebay_instructions: $("ebay_instructions").value,
    templates: collectTemplates(),
    auto_refund: $("auto_refund").checked,
    refund_evidence_threshold: $("refund_evidence_threshold").value,
    refund_volume_percent: $("refund_volume_percent").value,
    evidence_model: $("evidence_model").value.trim(),
    refund_min_days_after_shipping: $("refund_min_days_after_shipping").value,
    refund_daily_limit: $("refund_daily_limit").value,
    refund_message: $("refund_message").value,
    provider: $("provider").value,
    email: $("email").value.trim(),
    display_name: $("display_name").value.trim(),
    app_password: $("app_password").value,
    persona_instructions: $("persona_instructions").value,
    signature: $("signature").value,
    ignore_keywords: $("ignore_keywords").value.split(",").map((x) => x.trim()).filter(Boolean),
    llm_provider: $("llm_provider").value,
    llm_model: $("llm_model").value.trim(),
    ollama_url: $("ollama_url").value.trim(),
    poll_interval_seconds: parseInt($("poll_interval_seconds").value, 10) || 60,
    dry_run: $("dry_run").checked,
  };
  SECRET_KEYS.forEach((k) => (payload[k] = $(k).value.trim()));

  if (payload.provider === "custom") {
    const imap = parseHostPort($("imap_combo").value, "", 993);
    const smtp = parseHostPort($("smtp_combo").value, "", 587);
    Object.assign(payload, { imap_host: imap.host, imap_port: imap.port, smtp_host: smtp.host, smtp_port: smtp.port });
  }

  const res = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!data.ok) throw new Error(data.message || "Kaydedilemedi");
  await loadSettings();
}

$("saveBtn").addEventListener("click", async () => {
  flash($("saveMsg"), "Kaydediliyor…", undefined, 0);
  try {
    await saveSettings();
    flash($("saveMsg"), "Kaydedildi ✓", true);
  } catch (e) {
    flash($("saveMsg"), "Hata: " + e.message, false);
  }
});

$("ebayTestBtn").addEventListener("click", async () => {
  const btn = $("ebayTestBtn");
  btn.disabled = true;
  flash($("ebayTestMsg"), "Kaydedilip test ediliyor…", undefined, 0);
  try {
    if (!isDemo) await saveSettings();
    const data = await (await fetch("/api/ebay/test", { method: "POST" })).json();
    flash($("ebayTestMsg"), data.message, data.ok, 0);
  } catch (e) {
    flash($("ebayTestMsg"), "Hata: " + e.message, false, 0);
  } finally {
    btn.disabled = false;
  }
});

// ---- durum / başlat-durdur ---------------------------------------------
async function refreshStatus() {
  const s = await (await fetch("/api/status")).json();
  const dot = $("statusDot");
  const text = $("statusText");
  const toggleBtn = $("toggleBtn");

  if (s.demo) {
    isDemo = true;
    showDemoBanner(s.demo_message);
  }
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
  toggleBtn.textContent = s.running ? "Botu Durdur" : "Botu Başlat";
  toggleBtn.classList.toggle("stop", !!s.running);
}

$("toggleBtn").addEventListener("click", async () => {
  const isRunning = $("toggleBtn").textContent.includes("Durdur");
  $("toggleBtn").disabled = true;
  try {
    const data = await (await fetch(isRunning ? "/api/stop" : "/api/start", { method: "POST" })).json();
    flash($("footerMsg"), data.message, data.ok);
  } finally {
    $("toggleBtn").disabled = false;
    await refreshStatus();
  }
});

$("checkNowBtn").addEventListener("click", async () => {
  $("checkNowBtn").disabled = true;
  flash($("footerMsg"), "Kontrol ediliyor…", undefined, 0);
  try {
    const data = await (await fetch("/api/check-now", { method: "POST" })).json();
    flash($("footerMsg"), data.message, data.ok);
    await loadLogs();
    await loadRefunds();
  } finally {
    $("checkNowBtn").disabled = false;
    await refreshStatus();
  }
});

// ---- kayıtlar ---------------------------------------------------------------
async function loadLogs() {
  const logs = await (await fetch("/api/logs")).json();
  const list = $("logsList");
  if (!logs.length) {
    list.innerHTML = '<p class="empty">Henüz kayıt yok.</p>';
    return;
  }
  list.innerHTML = logs
    .map((log) => `
      <div class="log-item">
        <div class="log-top">
          <span class="log-from">${log.channel === "ebay" ? '<span class="chip">eBay</span> ' : ""}${escapeHtml(log.from)}</span>
          <span class="badge ${escapeHtml(log.status)}">${escapeHtml(STATUS_LABELS[log.status] || log.status)}</span>
        </div>
        <div class="log-subject">${escapeHtml(log.subject)}</div>
        ${log.snippet ? `<div class="log-quote">“${escapeHtml(log.snippet)}”</div>` : ""}
        ${log.reply_text ? `<div class="log-reply">${escapeHtml(log.reply_text)}</div>` : ""}
        ${log.reason ? `<div class="log-reason">${escapeHtml(log.reason)}</div>` : ""}
        <div class="log-time">${escapeHtml(log.timestamp)}${log.model ? " · " + escapeHtml(log.model) : ""}</div>
      </div>`)
    .join("");
}

$("refreshLogsBtn").addEventListener("click", loadLogs);

// ---- iadeler ------------------------------------------------------------------
function money(amount, currency) {
  const symbols = { GBP: "£", EUR: "€", USD: "$" };
  const value = Number(amount);
  if (Number.isNaN(value)) return "";
  return symbols[currency] ? symbols[currency] + value.toFixed(2) : `${value.toFixed(2)} ${currency}`;
}

const EVIDENCE_LABELS = {
  verified: "Kanıtlandı",
  rejected: "Alıcı aleyhine",
  unverified: "Doğrulanamadı",
  missing: "Kanıt yok",
};
const RESPONSIBILITY_LABELS = { shipping: "kargo", product: "ürün", buyer: "alıcı", unclear: "belirsiz" };

function evidenceBlock(ev) {
  if (!ev) return "";
  const photos = (ev.photos || []).map((p) => `<li>${escapeHtml(p.name)}: ${
    p.error ? escapeHtml(p.error) : `${escapeHtml(p.description)} (sorumlu: ${escapeHtml(RESPONSIBILITY_LABELS[p.responsibility] || p.responsibility)})`
  }</li>`).join("");
  return `<div class="log-reason ${ev.status === "verified" ? "" : "warn"}">Kanıt — ${escapeHtml(EVIDENCE_LABELS[ev.status] || ev.status)}: ${escapeHtml(ev.summary || "")}</div>
    ${photos ? `<ul class="log-reason">${photos}</ul>` : ""}`;
}

function refundCard(r, actions) {
  const problems = (r.problems || []).length
    ? `<div class="log-reason warn">Otomatik yapılmama sebebi: ${escapeHtml(r.problems.join("; "))}</div>`
    : "";
  return `
    <div class="log-item" data-refund="${escapeHtml(r.id)}">
      <div class="log-top">
        <span class="log-from">${escapeHtml(r.buyer)} · <strong>${escapeHtml(money(r.amount, r.currency))}</strong></span>
        <span class="badge ${r.status === "refunded" ? "sent" : r.status === "pending" ? "dry_run" : r.status === "failed" ? "error" : "skipped"}">${escapeHtml(REFUND_STATUS_LABELS[r.status] || r.status)}</span>
      </div>
      <div class="log-subject">${escapeHtml(r.item_title)} · Sipariş ${escapeHtml(r.order_id)}</div>
      <div class="log-reason">Sebep: ${escapeHtml(REFUND_REASON_LABELS[r.reason] || r.reason)}${r.explanation ? " — " + escapeHtml(r.explanation) : ""}</div>
      ${evidenceBlock(r.evidence)}
      ${problems}
      ${r.error ? `<div class="log-reason msg err">${escapeHtml(r.error)}</div>` : ""}
      ${actions ? `
        <div class="actions tight">
          <button class="btn small primary r-approve">İadeyi onayla</button>
          <button class="btn small r-reject">Reddet</button>
          <span class="msg r-msg"></span>
        </div>` : ""}
      <div class="log-time">${escapeHtml(r.created)}${r.auto ? " · otomatik" : ""}</div>
    </div>`;
}

async function loadRefunds() {
  const refunds = await (await fetch("/api/refunds")).json();
  const pending = refunds.filter((r) => r.status === "pending");
  const history = refunds.filter((r) => r.status !== "pending");

  $("pendingCount").hidden = !pending.length;
  $("pendingCount").textContent = pending.length;

  $("pendingList").innerHTML = pending.length
    ? pending.map((r) => refundCard(r, true)).join("")
    : '<p class="empty">Onay bekleyen iade yok.</p>';
  $("refundHistory").innerHTML = history.length
    ? history.map((r) => refundCard(r, false)).join("")
    : '<p class="empty">Henüz iade geçmişi yok.</p>';

  document.querySelectorAll("#pendingList [data-refund]").forEach((card) => {
    const id = card.dataset.refund;
    const refund = pending.find((r) => r.id === id);
    const approveBtn = card.querySelector(".r-approve");
    const msg = card.querySelector(".r-msg");

    // Two-step confirm: real money leaves the account, so the first click only arms the button.
    approveBtn.addEventListener("click", async () => {
      if (!approveBtn.dataset.armed) {
        approveBtn.dataset.armed = "1";
        approveBtn.textContent = `Eminim, ${money(refund.amount, refund.currency)} iade et`;
        flash(msg, "Onaylarsanız eBay üzerinden gerçek iade yapılır.", undefined, 0);
        return;
      }
      approveBtn.disabled = true;
      flash(msg, "İade yapılıyor…", undefined, 0);
      const data = await (await fetch(`/api/refunds/${encodeURIComponent(id)}/approve`, { method: "POST" })).json();
      flash(msg, data.message, data.ok, 0);
      setTimeout(loadRefunds, 1500);
    });

    card.querySelector(".r-reject").addEventListener("click", async () => {
      const data = await (await fetch(`/api/refunds/${encodeURIComponent(id)}/reject`, { method: "POST" })).json();
      flash(msg, data.message, data.ok, 0);
      setTimeout(loadRefunds, 1000);
    });
  });
}

$("refreshRefundsBtn").addEventListener("click", loadRefunds);

// ---- yapay zeka testi -------------------------------------------------------
$("testLlmBtn").addEventListener("click", async () => {
  const box = $("testResult");
  const btn = $("testLlmBtn");
  btn.disabled = true;
  box.hidden = false;
  box.innerHTML = '<p class="empty">Ayarlar kaydediliyor ve yapay zeka örnek bir mesaja cevap yazıyor…</p>';
  try {
    if (!isDemo) await saveSettings();
    const data = await (await fetch("/api/test-llm", { method: "POST" })).json();
    if (!data.ok) {
      box.innerHTML = `<h2>Test başarısız</h2><div class="log-reason msg err">${escapeHtml(data.message)}</div>`;
      return;
    }
    const d = data.decision;
    box.innerHTML = `
      <h2>Test sonucu</h2>
      <div class="log-subject"><strong>Örnek mesaj</strong> — ${escapeHtml(data.sample.sender)}</div>
      <div class="log-quote">“${escapeHtml(data.sample.body)}”</div>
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

// ---- başlangıç ----------------------------------------------------------------
async function init() {
  providers = await (await fetch("/api/providers")).json();
  await loadSettings();
  await refreshStatus();
  await loadLogs();
  await loadRefunds();
  setInterval(refreshStatus, 5000);
  setInterval(() => {
    const confirming = document.querySelector(".r-approve[data-armed]");
    if (currentSource === "ebay" && !confirming) loadRefunds();
  }, 30000);
}

init();
