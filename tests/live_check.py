"""Safe live integration check against the REAL services, with the settings saved in the app.

By default it only reads: for each channel it says which API fields are missing (names only, never values),
then tests the connection and counts the unread messages, timing both. Nothing is sent and the settings file is
never written. Only --send-test writes, through the app's own Storage: the answered id and one log line.

Run:
  .venv/bin/python3 tests/live_check.py                       # every channel
  .venv/bin/python3 tests/live_check.py --channel trendyol    # one channel
  .venv/bin/python3 tests/live_check.py --channel cankaya     # asks the webmail password (never stored)
  .venv/bin/python3 tests/live_check.py --webmail-roundtrip --minutes 5 [--subject MB-TEST-1234]
      waits until an e-mail whose subject contains the token reaches the Çankaya inbox (read-only)
  .venv/bin/python3 tests/live_check.py --send-test CHANNEL MESSAGE_ID "text" --i-understand
      sends ONE real reply, only when dry_run is off in the settings; refuses a message already answered and,
      after sending, records it as answered (data/seen_ids), in the logs and in /api/metrics like the dashboard

Writes data/live_check.json (no secrets).
"""
import argparse
import email
import getpass
import imaplib
import json
import os
import secrets
import sys
import time
from datetime import datetime
from email.utils import parsedate_to_datetime

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from dotenv import load_dotenv  # noqa: E402

# Like app.py: CANKAYA_EMAIL / CANKAYA_PASSWORD (and CANKAYA_USERNAME) in .env are read before the adapters start.
# Variables already exported in the shell win. MAILBOT_DOTENV points at another file (the tests use it).
load_dotenv(os.environ.get("MAILBOT_DOTENV") or os.path.join(ROOT, ".env"))

import metrics  # noqa: E402
import storage as storage_mod  # noqa: E402
from adapters import CommerceAdapter, build_adapters  # noqa: E402

OUT_FILE = os.path.join(ROOT, "data", "live_check.json")
CHANNELS = ("ebay", "trendyol", "hepsiburada", "amazon", "cankaya")
_secrets = set()


class ReadOnlyStorage(storage_mod.Storage):
    """The real saved settings, but every write is dropped: this script must never change the app's data."""

    def update_settings(self, patch):
        return self.get_settings()

    def add_log(self, entry):
        pass

    def add_seen_id(self, message_id):
        pass

    def add_refund(self, entry):
        pass

    def update_refund(self, refund_id, **fields):
        pass

    def transition_refund(self, refund_id, from_status, to_status, **fields):
        return None

    def purge_buyer(self, username):
        return 0, 0


def hide(text):
    """Error texts can echo a request; make sure no saved secret ever reaches the screen or the JSON file."""
    text = str(text)
    for value in sorted(_secrets, key=len, reverse=True):
        text = text.replace(value, "***")
    return text[:300]


def timed(call):
    start = time.perf_counter()
    try:
        return True, call(), round(time.perf_counter() - start, 2)
    except Exception as e:  # any failure of the real service is a result to report, not a crash
        return False, str(e) or type(e).__name__, round(time.perf_counter() - start, 2)


# ---- Çankaya webmail: the password lives only in memory ----------------------------
def webmail_login(adapter, settings, args, ask):
    """Gives the adapter a mailbox without connect(), which would write the address to the settings."""
    if adapter.box:
        return "ortam değişkeni (CANKAYA_EMAIL/CANKAYA_PASSWORD)"
    if not ask:
        return ""
    if not sys.stdin.isatty():
        print("Çankaya: şifre sorulamadı (etkileşimli terminal değil). CANKAYA_EMAIL ve CANKAYA_PASSWORD verin.")
        return ""
    address = (args.email or settings.get("webmail_email") or "").strip() or input("Çankaya e-posta adresi: ").strip()
    password = getpass.getpass(f"{address} şifresi (ekrana yazılmaz, diske kaydedilmez): ")
    if not address or not password:
        return ""
    _secrets.add(password)
    adapter.email = address
    adapter.box = adapter._mailbox(address, password)
    return "şifre bu çalıştırma için soruldu"


# ---- one channel -------------------------------------------------------------------
def check_channel(adapter, settings, args, ask_webmail):
    row = {"key": adapter.key, "label": adapter.label, "configured": False, "missing": [], "connection": "atlandı",
           "connection_detail": "", "message_count": None, "seconds_connection": None, "seconds_fetch": None, "note": ""}
    if isinstance(adapter, CommerceAdapter):
        row["missing"] = adapter.missing()
        row["configured"] = not row["missing"]
        if adapter.key == "amazon" and row["configured"] and not adapter.has_order_api:
            row["note"] = "SP-API anahtarları yok: yalnızca e-posta test edilir. "
    else:
        source = webmail_login(adapter, settings, args, ask_webmail)
        row["configured"] = bool(adapter.box)
        row["missing"] = [] if adapter.box else ["E-posta", "Şifre (diske kaydedilmez)"]
        row["note"] = f"Giriş: {source}. " if source else ""
    if not row["configured"]:
        row["note"] += f"Eksik alanlar: {', '.join(row['missing'])}."
        if adapter.key == "cankaya":
            row["note"] += " --channel cankaya ile çalıştırıp şifreyi girin."
        return row

    ok, detail, seconds = timed(adapter.test_connection)
    row.update(connection="başarılı" if ok else "HATA", connection_detail=hide(detail), seconds_connection=seconds)
    if not ok:
        row["note"] += "Bağlantı hatası, mesajlar okunmadı."
        return row
    ok, messages, seconds = timed(adapter.fetch_unread_messages)
    row["seconds_fetch"] = seconds
    # the adapters keep going on errors (webmail even falls back to sample mail), so check that the data is live
    live = adapter.is_live if adapter.key == "cankaya" else not adapter.error
    if not ok or not live:
        row["note"] += f"Mesajlar okunamadı: {hide(messages if not ok else adapter.error)}"
        return row
    real = [m for m in messages if not m.sample]
    row["message_count"] = len(real)
    row["message_ids"] = [m.id for m in real][:20]
    row["note"] += "Okundu, hiçbir şey gönderilmedi."
    return row


# ---- webmail round trip ------------------------------------------------------------
def find_subject(box, token):
    """UIDs of e-mails whose subject contains the token, with their server arrival and Date header times.
    Read-only select and BODY.PEEK: nothing is marked as read."""
    found = {}
    with box._inbox() as imap:
        status, data = imap.uid("SEARCH", None, "SUBJECT", f'"{token}"')
        uids = data[0].split() if status == "OK" and data and data[0] else []
        for uid in uids:
            status, parts = imap.uid("FETCH", uid, "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (SUBJECT DATE)])")
            for part in parts if status == "OK" else []:
                if not isinstance(part, tuple):
                    continue
                arrived = imaplib.Internaldate2tuple(part[0])
                header = email.message_from_bytes(part[1])
                try:
                    sent = parsedate_to_datetime(header.get("Date")).timestamp()
                except (TypeError, ValueError, IndexError):
                    sent = None
                found[uid.decode()] = {"arrived": time.mktime(arrived) if arrived else None, "sent": sent,
                                       "subject": str(header.get("Subject") or "")}
    return found


def webmail_roundtrip(adapter, args):
    result = {"token": "", "received": False, "wait_seconds": None, "transit_seconds": None, "note": ""}
    if not adapter.box:
        result["note"] = "Webmail girişi yok: önce şifre girilmeli."
        print("\nGidiş-dönüş testi yapılamadı: Çankaya girişi yok.")
        return result
    token = args.subject or f"MAILBOT-TEST-{secrets.token_hex(3).upper()}"
    result["token"] = token
    try:
        before = set(find_subject(adapter.box, token))
    except ConnectionError as e:
        result["note"] = hide(e)
        print(f"\nGidiş-dönüş testi: gelen kutusu açılamadı: {hide(e)}")
        return result
    print("\n=== Çankaya e-posta gidiş-dönüş testi (yalnızca okuma) ===")
    print(f"1) Başka bir hesaptan (ör. kişisel Gmail) {adapter.email} adresine bir e-posta gönderin.")
    print(f"2) Konu satırına şunu yazın:  {token}")
    print(f"3) Bekliyorum: en fazla {args.minutes} dakika, her {args.interval} saniyede bir bakılıyor (Ctrl+C ile çıkış).")
    start, deadline = time.time(), time.time() + args.minutes * 60
    try:
        while time.time() < deadline:
            try:
                new = {uid: row for uid, row in find_subject(adapter.box, token).items() if uid not in before}
            except ConnectionError as e:
                new = {}
                print(f"   bağlantı hatası, tekrar denenecek: {hide(e)}")
            if new:
                row = new[min(new, key=int)]
                result.update(received=True, wait_seconds=round(time.time() - start, 1))
                if row["arrived"] and row["sent"]:
                    result["transit_seconds"] = round(row["arrived"] - row["sent"], 1)
                print(f"\nE-posta geldi: \"{row['subject']}\"")
                print(f"   Testin başından görülene kadar: {result['wait_seconds']} sn")
                if result["transit_seconds"] is not None:
                    print(f"   Gönderilme (Date) -> sunucuya varış (INTERNALDATE): {result['transit_seconds']} sn")
                return result
            print(f"   ... {int(time.time() - start)} sn, henüz yok")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        result["note"] = "Kullanıcı durdurdu."
        return result
    result["note"] = f"{args.minutes} dakikada e-posta gelmedi."
    print(f"\n{result['note']} Gönderen hesap, spam klasörü veya kampüs dışı erişim kontrol edilmeli.")
    return result


# ---- one real reply, only on purpose ---------------------------------------------
def send_test(adapters, settings, args):
    channel, message_id, text = args.send_test
    result = {"channel": channel, "message_id": message_id, "text_length": len(text), "status": "refused", "detail": ""}
    if channel not in adapters:
        result["detail"] = f"Bilinmeyen kanal: {channel}"
    elif settings.get("dry_run", True):
        result["detail"] = "Ayarlarda deneme modu (dry_run) açık: gönderilmedi. Önce panelden deneme modunu kapatın."
    elif not args.i_understand:
        result["detail"] = "Gerçek bir müşteriye/kişiye yazılacak: onay için --i-understand ekleyin. Gönderilmedi."
    else:
        adapter = adapters[channel]
        messages = {m.id: m for m in adapter.fetch_unread_messages()}
        message = messages.get(message_id)
        # Same key as the dashboard (app._answer_key), so neither side can answer one message twice.
        answer_key = f"{channel}:{message_id}"
        real_store = storage_mod.Storage()  # the one place this script writes: the app's own answered list and log
        if not message or message.sample:
            result["detail"] = "Mesaj gerçek okunmamış mesajlar arasında yok (örnek kayıtlara gönderilmez)."
        elif answer_key in real_store.get_seen_ids():
            result["detail"] = "Bu mesaja zaten cevap verildi (panelden veya önceki bir testten). Gönderilmedi."
        else:
            status = adapter.send_reply(message_id, text, dry_run=False)
            result.update(status=status.status if status.ok else "failed", detail=hide(status.detail))
            metrics.record_send(channel, result["status"], status.ok, route="live_check")
            real_store.add_log({
                "channel": channel, "from": message.sender, "subject": message.subject, "snippet": message.body[:200],
                "reply_text": text, "status": result["status"] if status.ok else "error",
                "reason": "live_check --send-test: " + result["detail"], "model": "",
            })
            if result["status"] == "sent":
                real_store.add_seen_id(answer_key)
    print(f"\nTest gönderimi: {result['status']} — {result['detail']}")
    return result


def show(rows):
    head = f"{'kanal':<17}{'yapılandırıldı':<16}{'bağlantı':<11}{'mesaj sayısı':>13}{'süre':>9}  not"
    print("\n" + head)
    print("-" * (len(head) + 40))
    for r in rows:
        total = sum(v for v in (r["seconds_connection"], r["seconds_fetch"]) if v is not None)
        count = "-" if r["message_count"] is None else str(r["message_count"])
        took = "-" if r["seconds_connection"] is None else f"{total:.2f}s"
        print(f"{r['label']:<17}{'evet' if r['configured'] else 'hayır':<16}{r['connection']:<11}{count:>13}{took:>9}  {r['note']}")
        if r["connection_detail"]:
            print(f"{'':<17}↳ {r['connection_detail']}")


def main():
    parser = argparse.ArgumentParser(description="Mail Bot canlı entegrasyon kontrolü (varsayılan: yalnızca okuma)")
    parser.add_argument("--channel", choices=CHANNELS, help="yalnızca bu kanal")
    parser.add_argument("--email", help="Çankaya e-posta adresi (şifre her zaman gizli sorulur)")
    parser.add_argument("--webmail-roundtrip", action="store_true", help="Çankaya'ya test e-postasının gelişini bekle")
    parser.add_argument("--subject", help="gidiş-dönüş testinde aranacak konu jetonu")
    parser.add_argument("--minutes", type=float, default=5, help="gidiş-dönüş için en fazla bekleme (dakika)")
    parser.add_argument("--interval", type=int, default=10, help="gidiş-dönüş yoklama aralığı (saniye)")
    parser.add_argument("--send-test", nargs=3, metavar=("KANAL", "MESAJ_ID", "METİN"), help="TEK bir gerçek cevap gönder")
    parser.add_argument("--i-understand", action="store_true", help="--send-test için açık onay")
    args = parser.parse_args()

    store = ReadOnlyStorage()
    settings = store.get_settings()
    _secrets.update(metrics.secret_strings(settings, storage_mod.SECRET_FIELDS))  # ids and base64 id:secret too
    metrics.secret_values = lambda: sorted(_secrets, key=len, reverse=True)
    _secrets.update(v for v in (os.environ.get("CANKAYA_PASSWORD", ""),) if v)
    _secrets.discard("")
    adapters = build_adapters(store)
    wanted = [args.channel] if args.channel else list(CHANNELS)
    ask_webmail = args.channel == "cankaya" or args.webmail_roundtrip or bool(args.send_test and args.send_test[0] == "cankaya")

    print(f"Mail Bot canlı kontrol — {datetime.now():%Y-%m-%d %H:%M}  |  deneme modu (dry_run): "
          f"{'açık' if settings.get('dry_run', True) else 'KAPALI'}  |  varsayılan olarak hiçbir şey gönderilmez")
    rows = [check_channel(adapters[key], settings, args, ask_webmail) for key in wanted]
    show(rows)
    report = {"generated_at": datetime.now().isoformat(timespec="seconds"), "dry_run": bool(settings.get("dry_run", True)),
              "sent_anything": False, "channels": rows}
    if args.webmail_roundtrip:
        report["webmail_roundtrip"] = webmail_roundtrip(adapters["cankaya"], args)
    if args.send_test:
        report["send_test"] = send_test(adapters, settings, args)
        report["sent_anything"] = report["send_test"]["status"] == "sent"
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\nÖzet yazıldı: {os.path.relpath(OUT_FILE, ROOT)} (şifre/anahtar içermez)")


if __name__ == "__main__":
    main()
