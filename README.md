# Mail Bot

Gelen kutunuzu düzenli aralıklarla kontrol eden, her e-postayı içeriğine göre
değerlendirip (bülten/spam/otomatik bildirim ise atlayan, gerçek bir mesajsa)
yapay zeka ile (Claude, Gemini, Groq, OpenRouter veya Ollama) uygun bir cevap yazan ve
gönderen basit bir web arayüzlü bot.

## Kurulum

```bash
cd mail-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 app.py
```

Tarayıcıda [http://localhost:5050](http://localhost:5050) adresini açın.

## Gerekenler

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
   | Ollama | Tamamen ücretsiz (bilgisayarınızda çalışır) | Anahtar gerekmez, [ollama.com](https://ollama.com/download) | `llama3.1` |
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

## Nasıl çalışır (özet)

1. `bot.py` belirlenen aralıkla IMAP üzerinden gelen kutusundaki okunmamış e-postaları çeker.
2. Bariz otomatik/bülten e-postalar (noreply, List-Unsubscribe header'ı vb.) filtrelenir.
3. Kalanlar `llm.py` aracılığıyla seçilen yapay zeka sağlayıcısına gönderilir; model hem "bu e-postaya cevap
   verilmeli mi?" kararını hem de (gerekiyorsa) cevap metnini üretir.
4. Cevap üretildiyse ve deneme modu kapalıysa, `smtplib` ile orijinal e-postaya yanıt
   olarak (Re: konu, In-Reply-To/References header'larıyla) gönderilir.
5. Her adım `data/logs.json` içine kaydedilir ve arayüzün "Kayıtlar" sekmesinde gösterilir.
