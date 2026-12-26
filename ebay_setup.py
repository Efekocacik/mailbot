"""One-time eBay setup in the terminal: gets the refresh token and, for UK/EU sellers, the key that signs refunds.

eBay hands out a refresh token only through its consent page, so this prints the page's address, takes the address
eBay sends the browser back to, and saves the result to data/settings.json. Nothing secret is printed.

Run, after saving Client ID and Client Secret in Ayarlar:  .venv/bin/python3 ebay_setup.py
"""
import sys
import urllib.parse

from ebay import SCOPES, EbayClient, EbayError
from storage import Storage

CONSENT = {"production": "https://auth.ebay.com/oauth2/authorize", "sandbox": "https://auth.sandbox.ebay.com/oauth2/authorize"}


def consent_url(settings, runame):
    env = settings.get("ebay_env") if settings.get("ebay_env") in CONSENT else "production"
    return CONSENT[env] + "?" + urllib.parse.urlencode({
        "client_id": settings["ebay_client_id"].strip(), "redirect_uri": runame, "response_type": "code",
        "scope": " ".join(SCOPES)})


def has_code(answer):
    """False for a page address without eBay's code, such as the sign-in page's own."""
    return bool(answer) and ("code=" in answer or not answer.lower().startswith("http"))


def refresh_token(client, runame, answer):
    """`answer` is the whole address eBay returned to, or just its code."""
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(answer).query).get("code", [""])[0] or urllib.parse.unquote(answer)
    token = client.request_token({"grant_type": "authorization_code", "code": code, "redirect_uri": runame}).get("refresh_token")
    if not token:
        raise EbayError("eBay refresh token göndermedi")
    return token


def signing_key(client):
    client.hosts = {**client.hosts, "keys": client.hosts["api"].replace("//api.", "//apiz.")}
    data = client._call("POST", "keys", "/developer/key_management/v1/signing_key", body={"signingKeyCipher": "ED25519"}, app=True)
    if not (data.get("privateKey") and data.get("jwe")):
        raise EbayError("eBay imza anahtarı göndermedi")
    return {"ebay_signing_private_key": data["privateKey"], "ebay_signing_jwe": data["jwe"]}


def main():
    storage = Storage()
    settings = storage.get_settings()
    if not (settings.get("ebay_client_id") and settings.get("ebay_client_secret")):
        raise SystemExit("Önce arayüzde Ayarlar → eBay bölümüne Client ID ve Client Secret girip kaydedin.")
    client = EbayClient(settings)
    try:
        runame = (sys.argv[1] if len(sys.argv) > 1 else input("RuName (developer.ebay.com → User Tokens): ")).strip()
        print("\nBu adresi tarayıcıda açın, satıcı hesabınızla giriş yapıp izin verin:\n\n" + consent_url(settings, runame))
        answer = input("\nİzinden sonra açılan sayfanın adresini 5 dakika içinde buraya yapıştırın:\n").strip()
        while not has_code(answer):
            answer = input("\nBu adreste izin kodu yok (giriş sayfası olabilir). Giriş yapıp izin verin, sonra açılan "
                           "ve içinde 'code=' geçen adresi yapıştırın:\n").strip()
        storage.update_settings({"ebay_refresh_token": refresh_token(client, runame, answer)})
        print("Refresh Token kaydedildi (yaklaşık 18 ay geçerli).")
        if input("Satıcı hesabı Birleşik Krallık veya AB'de mi kayıtlı? (e/h): ").strip().lower().startswith("e"):
            storage.update_settings(signing_key(client))
            print("İade imza anahtarı kaydedildi (3 yıl geçerli).")
    except EbayError as e:
        raise SystemExit(f"Olmadı: {e}")
    print("Bitti. Arayüzde Ayarlar → Bağlantıyı test et ile deneyin.")


if __name__ == "__main__":
    main()
