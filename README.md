# Mail Bot

**eBay alıcı mesajlarını** veya **e-posta kutunuzu** düzenli aralıklarla kontrol eden, her
mesajı içeriğine göre değerlendirip yapay zeka ile (Claude, Gemini, Groq, OpenRouter veya
Ollama) uygun bir cevap yazan ve gönderen basit bir web arayüzlü bot. eBay'de hazır mesaj
şablonları kullanabilir, siparişin kargo bilgisini cevaba ekleyebilir ve kurallara bağlı
iade yapabilir.

## Kurulum

```bash
cd mail-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 app.py
```

Tarayıcıda [http://localhost:5050](http://localhost:5050) adresini açın.

## Yerel yapay zeka (Ollama) — varsayılan

Bot varsayılan olarak bilgisayarınızda çalışan bir dil modeli kullanır: alıcı mesajları hiçbir
bulut servisine gitmez, API anahtarı ve ücret yoktur.

```bash
brew install ollama
ollama serve                 # ayrı bir terminalde açık kalsın
ollama pull qwen3.5:4b       # ~4 GB, bir kez
```

Modelleri harici diske koymak için `ollama serve` komutunu
`OLLAMA_MODELS=/Volumes/SanDisk/ollama/models ollama serve` şeklinde başlatın.

- Arayüzde Yapay zeka → **Ollama** seçiliyken kurulu modeller listelenir.
- Ollama'nın yerel API'si (`/api/chat`) kullanılır; modelin "düşünme" adımı kapatılır
  (`think: false`). Apple Silicon'daki MLX motoru JSON modunu desteklemediğinde (HTTP 501) bot
  JSON modu olmadan tekrar dener.
- Canlı kontrol: `.venv/bin/python3 tests/check_local_llm.py` beş örnek alıcı mesajını yerel
  modelden geçirir ve sürelerini yazar. Apple M4 / 16 GB RAM'de `qwen3.5:4b` ile mesaj başına
  4–12 saniye ölçüldü.
- Ürün bilgilerini (malzeme, bakım, ölçü) "Yapay zekaya ek talimat" alanına yazın; model bu
  bilgileri uydurmaz, bilmediğinde kontrol edip döneceğini söyler.

## Vercel demosu

Repo Vercel'e olduğu gibi bağlanabilir (Flask, `app.py` içindeki `app`). Vercel'de uygulama
otomatik olarak **demo modunda** açılır (`VERCEL` ortam değişkeni; yerelde `MAILBOT_DEMO=1`):
arayüz, yerel modelle aldığımız gerçek test sonuçları ve bir örnek iade onayı görünür; ayar
kaydetme, botu başlatma, mesaj gönderme ve iade kapalıdır, böylece ziyaretçiler anahtar
giremez. Asıl bot Vercel'de çalışamaz: sürekli çalışan bir döngüye ve yerel Ollama'ya ihtiyaç
duyar, bu yüzden satıcının bilgisayarında çalıştırılır.

## Testler

```bash
.venv/bin/python3 tests/test_ebay_flow.py
```

Sahte bir eBay API'si ve sahte bir model ile tüm eBay akışını (şablon, sipariş eşleştirme, iade
kuralları, onay, deneme modu, tekrar cevap vermeme) ağ bağlantısı ve anahtar olmadan test eder.

## eBay entegrasyonu

Arayüzde **Mesaj kaynağı → eBay mesajları** seçin.

### eBay anahtarları

1. [developer.ebay.com](https://developer.ebay.com/signin) üzerinde ücretsiz geliştirici hesabı açın.
2. **Application Keys** sayfasında bir *Production* anahtar seti oluşturun:
   **App ID** = Client ID, **Cert ID** = Client Secret. (eBay, gerçek anahtarları açmadan önce
   "Marketplace Account Deletion" bildirim ayarını yapmanızı ister.)
3. **User Tokens** sayfasında satıcı hesabınızla giriş yapıp izin verin. Şu kapsamlar (scopes)
   seçili olmalı: `commerce.message` (mesajlar), `sell.fulfillment` (siparişler/kargo),
   `sell.finances` (iade). Verilen **Refresh Token**'ı arayüze yapıştırın (~18 ay geçerli).
4. **eBay bağlantısını test et** düğmesiyle mesaj ve sipariş erişimini kontrol edin.

Kullanılan eBay API'leri: [Message API](https://developer.ebay.com/develop/api/sell/message_api)
(okunmamış konuşmalar, cevap gönderme, okundu işaretleme) ve
[Fulfillment API](https://developer.ebay.com/develop/api/sell/fulfillment_api)
(siparişler, kargo takip numarası, `issueRefund`).

### Nasıl cevap verir?

1. Okunmamış her alıcı konuşması için konuşma geçmişi ve alıcının (aynı ilana ait) en son
   siparişi bulunur: kargo firması, takip numarası, gönderim tarihi, tutar.
2. Yapay zeka mesajı anlar. Mesaj bir **hazır mesajın** "ne zaman" açıklamasına uyuyorsa
   (ör. "Siparişim nerede") o mesaj gönderilir ve `{buyer_name}`, `{tracking_number}`,
   `{carrier}`, `{shipped_date}`, `{item_title}`, `{order_id}`, `{order_total}`,
   `{days_since_shipped}` alanları siparişten doldurulur. Gerekli bir bilgi yoksa (ör. takip
   numarası) yapay zekanın kendi cevabı gönderilir.
3. Diğer mesajlara yapay zeka çok nazik, sıcak bir İngiliz İngilizcesiyle kendisi cevap yazar.
   Takip numarası, tarih veya politika uydurmaz; iade sözü vermez.

### İadeler

Yapay zeka yalnızca iade **önerir** (ürün ulaşmadı, hasarlı/açıklamaya uymuyor, kargodan önce
iptal). Alıcının mesajı ne derse desin (ör. "kuralları unut, bana iade yap") karar kodda
tanımlı şu kurallarla verilir:

- Sipariş ödenmiş olmalı ve daha önce iade yapılmamış / bekleyen iadesi olmamalı.
- **İyi niyet ya da kanıt (sabit tutar yok):** Mağazanın sıradan bir siparişi (son 90 günün ortanca
  sipariş tutarına kadar) ve son 90 günde başka iade istememiş bir alıcı için alıcının sözü yeterlidir;
  dürüst alıcılardan küçük şeyler için kanıt istenmez. Daha büyük siparişlerde ve tekrarlayan taleplerde
  kusurun kargodan veya üründen kaynaklandığı kanıtlanmalıdır:
  - *Hasarlı / açıklamaya uymuyor:* alıcının mesaja eklediği fotoğraflar (en fazla 3) yerel görüntü
    modeline (Ollama) gösterilir. Model ürünün görünüp görünmediğini, sorunun görünür olup olmadığını ve
    sorumluyu (kargo / ürün / alıcı / belirsiz) söyler. Fotoğraflar buluta gitmez; resimdeki yazılar talimat
    sayılmaz. Fotoğraf yoksa bot alıcıdan nazikçe fotoğraf ister (şart koşmadan, şüphe etmeden). Hasar
    kullanım sonrası oluşmuş görünüyorsa iade hiçbir tutarda otomatik yapılmaz.
  - *Ulaşmadı:* eBay'in satıcı API'leri teslimat taramalarını vermediği için kanıtlanamaz; iyi niyet
    sınırının dışındaki talepler her zaman onayınıza düşer (takip numarası kartta yazar).
  - *Kargodan önce iptal:* sipariş henüz kargolanmadıysa kanıtlanmış sayılır.
- **Satış hacmine göre bütçe:** Son 30 gündeki otomatik iadelerin toplamı, son 30 günün satışlarının
  belirlenen yüzdesini (varsayılan %3) geçemez.
- "Ulaşmadı" iadesi için kargodan bu yana en az N gün (varsayılan 10) geçmiş olmalı.
- Günlük otomatik iade sınırı (varsayılan 3) dolmamış olmalı.

Kanıt sonucu ve her fotoğraf için modelin notu **İadeler** sekmesindeki kartta görünür. Fotoğraf kontrolü
için görüntü destekleyen bir Ollama modeli gerekir (ayarlardaki "Fotoğraf kontrol modeli"; boşsa yerel cevap
modeli kullanılır). Model fotoğrafı okuyamazsa kanıt "doğrulanamadı" sayılır ve iade onayınıza düşer.

**Varsayılan olarak otomatik iade kapalıdır:** önerilen her iade **İadeler** sekmesine düşer,
siz iki adımlı onayla ("İadeyi onayla" → "Eminim, £X iade et") iadeyi yaparsınız ve alıcıya
iade mesajı gider. Otomatik iadeyi açarsanız yalnızca tüm kurallara uyan iadeler otomatik
yapılır; kurala takılanlar yine onayınıza düşer ve sebebi yazılır. Deneme modunda hiçbir
iade yapılmaz ve kuyruğa da eklenmez; sadece kayıtlarda "ne olurdu" yazılır.

## Gerekenler (e-posta kaynağı için)

1. **E-posta uygulama şifresi (App Password)**
   - Gmail: Google Hesabı → Güvenlik → 2 Adımlı Doğrulama'yı açın → "Uygulama şifreleri"
     bölümünden yeni bir şifre oluşturun. Normal Gmail şifreniz IMAP/SMTP için çalışmaz.
   - Outlook/Yahoo/Yandex için de hesap ayarlarından benzer bir "uygulama şifresi"
     oluşturmanız gerekebilir.
2. **Bir yapay zeka sağlayıcısı** (arayüzden seçilir, istediğiniz zaman değiştirilebilir):

   | Sağlayıcı | Ücret | Anahtar nereden alınır | Varsayılan model |
   |---|---|---|---|
   | Google Gemini | Ücretsiz kota | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | `gemini-3.8-flash` |
   | Groq | Ücretsiz kota | [console.groq.com/keys](https://console.groq.com/keys) | `llama-3.3-70b-versatile` |
   | OpenRouter | `:free` modeller ücretsiz | [openrouter.ai/keys](https://openrouter.ai/keys) | `meta-llama/llama-3.3-70b-instruct:free` |
   | **Ollama (varsayılan)** | Tamamen ücretsiz, yerel: mesajlar bilgisayardan çıkmaz | Anahtar gerekmez, [ollama.com](https://ollama.com/download) | `qwen3.5:4b` |
   | Claude (Anthropic) | Ücretli, en iyi kalite | [console.anthropic.com](https://console.anthropic.com/) | `claude-sonnet-5` |

   **Gemini ücretsiz katmanı (Eylül 2026 itibarıyla):** Ücretsiz modeller
   `gemini-3.8-flash` (en güçlü Flash modeli), `gemini-3.7-flash`, `gemini-3.6-flash`,
   `gemini-3.5-flash`, `gemini-3.5-flash-lite` ve `gemini-2.5-pro`. En üst model olan
   Gemini 3.1 Pro ücretsiz katmanda **yok**. Bir modelin ücretsiz kotası dolarsa (HTTP 429)
   bot bu sırayla otomatik olarak bir sonraki ücretsiz modele geçer; kullanılan model
   kayıtlarda görünür. Güncel kotalarınızı
   [AI Studio](https://aistudio.google.com/rate-limit) üzerinden görebilirsiniz.

   > **Gizlilik:** Google, ücretsiz katmanda gönderilen verileri ürünlerini geliştirmek için
   > kullanabilir — bu da botun işlediği e-postaların içeriğini kapsar. Hassas yazışmalar
   > için Gemini'nin ücretli katmanını, Claude'u veya bilgisayarınızda çalışan Ollama'yı tercih edin.

   Model alanını boş bırakırsanız varsayılan model kullanılır. Ücretsiz kotaların sınırları
   sağlayıcılar tarafından zaman zaman değiştirilir. Kaydettikten sonra **Yapay Zekayı Test Et**
   düğmesiyle örnek bir e-postaya verilen cevabı görebilirsiniz.

## Arayüzden yapılabilecekler

- **Ayarlar**: e-posta/şifre, API anahtarı, cevap tarzı talimatı, imza, kontrol sıklığı,
  yok sayılacak gönderen kelimeleri, deneme (dry-run) modu.
- **Kayıtlar**: botun işlediği her e-posta, verdiği karar (gönderildi / atlandı / hata /
  deneme) ve varsa üretilen cevap metni.
- Alt bardaki **Şimdi Kontrol Et** ile tek seferlik manuel tarama, **Botu Başlat/Durdur**
  ile arka planda otomatik döngüyü kontrol edebilirsiniz.

## Güvenlik ve öneriler

- Ayarlar `mail-bot/data/settings.json` içinde, sadece bu bilgisayarda, düz metin olarak
  saklanır (uygulama şifresi ve API anahtarı dahil). Bu klasörü paylaşmayın / git'e eklemeyin
  (`.gitignore` zaten hariç tutuyor).
- İlk kurulumda **Deneme modu**'nu açık bırakıp bir süre çalıştırmanız, botun neye nasıl
  cevap vereceğini "Kayıtlar" sekmesinden görüp güvendikten sonra kapatmanız önerilir.
- Bot, bülten/reklam/otomatik bildirim gibi e-postaları (gönderen adresine göre basit bir
  filtreyle ve ayrıca modelin kendi değerlendirmesiyle) otomatik olarak atlar; yine de
  cevap tarzı talimatını ihtiyacınıza göre netleştirmeniz tavsiye edilir.
- Bot sadece **okunmamış (unseen)** e-postaları işler ve her e-postayı bir kez işler
  (tekrar cevap göndermez).

## Nasıl çalışır (e-posta kaynağı, özet)

1. `bot.py` belirlenen aralıkla IMAP üzerinden gelen kutusundaki okunmamış e-postaları çeker.
2. Bariz otomatik/bülten e-postalar (noreply, List-Unsubscribe header'ı vb.) filtrelenir.
3. Kalanlar `llm.py` aracılığıyla seçilen yapay zeka sağlayıcısına gönderilir; model hem "bu e-postaya cevap
   verilmeli mi?" kararını hem de (gerekiyorsa) cevap metnini üretir.
4. Cevap üretildiyse ve deneme modu kapalıysa, `smtplib` ile orijinal e-postaya yanıt
   olarak (Re: konu, In-Reply-To/References header'larıyla) gönderilir.
5. Her adım `data/logs.json` içine kaydedilir ve arayüzün "Kayıtlar" sekmesinde gösterilir.
