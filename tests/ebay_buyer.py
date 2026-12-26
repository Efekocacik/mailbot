"""Sandbox buyer for the live demo: writes to the test seller as a second eBay test user and shows the seller's replies.

The buyer's token stays in memory. Refuses to run unless the app is set to the eBay Sandbox.
Run:  .venv/bin/python3 tests/ebay_buyer.py RUNAME
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from ebay import EbayClient, EbayError  # noqa: E402
from ebay_setup import consent_url, has_code, refresh_token  # noqa: E402
from storage import Storage  # noqa: E402


def send_first(client, seller, text):
    return client._call("POST", "api", "/commerce/message/v1/send_message",
                        body={"otherPartyUsername": seller, "messageText": text})


def replies(client, seller, seen):
    """The seller's messages not shown yet; `seen` collects their ids."""
    new = []
    for conv in client.unread_conversations():
        for m in client.conversation_messages(conv["conversationId"]):
            if m.get("senderUsername", "").lower() == seller.lower() and m.get("messageId") not in seen:
                seen.add(m.get("messageId"))
                new.append(m.get("messageBody", ""))
    return new


def main():
    settings = Storage().get_settings()
    seller = settings.get("ebay_username", "").strip().lower()  # eBay finds no recipient for "TESTUSER_..." in capitals
    if settings.get("ebay_env") != "sandbox" or not seller or len(sys.argv) != 2:
        raise SystemExit("Ayarlar'da ortam Sandbox ve satıcı adı dolu olmalı. Kullanım: tests/ebay_buyer.py RUNAME")
    print("Bu adresi GİZLİ pencerede açın, ALICI test kullanıcısıyla girip izin verin:\n\n"
          + consent_url(settings, sys.argv[1]) + "&prompt=login")
    answer = ""
    while not has_code(answer):
        answer = input("\nAçılan sayfanın 'code=' geçen adresini 5 dakika içinde buraya yapıştırın:\n").strip()
    try:
        client = EbayClient(settings)
        client = EbayClient({**settings, "ebay_refresh_token": refresh_token(client, sys.argv[1], answer)})
    except EbayError as e:
        raise SystemExit(f"Olmadı: {e}")
    print(f"\nAlıcı bağlandı. Mesaj yazıp Enter: {seller} hesabına gider. Boş Enter: gelen cevaplara bakar. Ctrl-C: çıkış.")
    seen = set()
    while True:
        try:
            text = input("\nalıcı> ").strip()
            if text:
                send_first(client, seller, text)
                print("Gönderildi.")
            else:
                print("\n".join("SATICI: " + r for r in replies(client, seller, seen)) or "Yeni cevap yok.")
        except EbayError as e:
            print(f"Olmadı: {e}")
        except (KeyboardInterrupt, EOFError):
            return print()


if __name__ == "__main__":
    main()
