"""Shows each channel working without touching the outside world.

The channel's real adapter and API client run end to end, but their network layer is a fake server built here
from the marketplaces' published request and response formats. The fake checks every request it receives, so a
wrong path or a missing header fails the proof. It says the code path works; it cannot say a real account does:
only a saved key and the "connection test" button can show that.
"""
import base64
import json
from datetime import datetime, timedelta, timezone
from email.utils import formatdate
from urllib.parse import urlsplit

import httpx

from adapters import AmazonAdapter, CankayaWebmailAdapter, EbayAdapter, HepsiburadaAdapter, TrendyolAdapter
from ebay import EbayClient

NOTICE = "Örnek akış: gerçek kod, sahte sunucuya karşı çalıştı. Gerçek bir mağazaya veya kişiye hiçbir şey gitmedi."
FALLBACK_REPLY = "Merhaba, sorunuz için teşekkür ederim. Kontrol edip size en kısa sürede dönüş yapacağım."
TRENDYOL = {"trendyol_seller_id": "1234", "trendyol_api_key": "ornek-key", "trendyol_api_secret": "ornek-secret",
            "trendyol_env": "production", "trendyol_storefront": "TR"}
HEPSIBURADA = {"hepsiburada_merchant_id": "m-1", "hepsiburada_username": "", "hepsiburada_password": "ornek-anahtar",
               "hepsiburada_user_agent": "ornek_gelistirici", "hepsiburada_env": "production"}
AMAZON = {"amazon_mail_address": "satici@example.com", "amazon_mail_password": "ornek", "amazon_imap_host": "imap.example.com",
          "amazon_smtp_host": "smtp.example.com", "amazon_lwa_client_id": "ornek-id", "amazon_lwa_client_secret": "ornek-secret",
          "amazon_refresh_token": "ornek-token", "amazon_marketplace_id": "A33AVAJ2PDY3EV", "amazon_region": "eu"}
EBAY = {"ebay_client_id": "ornek-id", "ebay_client_secret": "ornek-secret", "ebay_refresh_token": "ornek-token",
        "ebay_username": "", "ebay_env": "production"}


class ContractError(AssertionError):
    """A request did not match what the real API requires."""


class ProofStorage:
    """The real storage for reads, with sample credentials, sending on, and nothing saved."""
    record_metrics = False  # sends to the fake server are not counted in /api/metrics

    def __init__(self, storage, overrides):
        self.real = storage
        self.overrides = overrides

    def get_settings(self):
        return {**self.real.get_settings(), **self.overrides, "dry_run": False}

    def update_settings(self, patch):
        pass

    def __getattr__(self, name):
        return getattr(self.real, name)


def _require(condition, problem):
    if not condition:
        raise ContractError(problem)


def _days_ago(days):
    return datetime.now(timezone.utc) - timedelta(days=days)


def _basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def _server(routes, steps):
    """routes: callable(request) -> (status, payload); every call becomes a step on the proof screen."""
    def handle(request):
        status, payload = routes(request)
        steps.append({"what": f"{request.method} {request.url.copy_with(query=None)}", "result": f"HTTP {status}"})
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handle)


def _fake_imap(raw, steps):
    class FakeImap:
        def __init__(self, host, port, ssl_context=None, timeout=None):
            _require(port == 993 and ssl_context is not None, "IMAP TLS ile 993 portundan açılmalı")
            self.host = host

        def login(self, user, password):
            steps.append({"what": f"IMAP {self.host}:993 LOGIN {user}", "result": "OK"})

        def select(self, box, readonly=False):
            _require(readonly, "Gelen kutusu salt okunur açılmalı")
            steps.append({"what": f"IMAP SELECT {box} (salt okunur)", "result": "OK"})
            return "OK", [b"1"]

        def uid(self, command, *args):
            if command == "SEARCH":
                steps.append({"what": "IMAP SEARCH UNSEEN", "result": "1 e-posta"})
                return "OK", [b"41"]
            _require("BODY.PEEK" in args[1], "E-posta okundu işaretlenmemeli")
            steps.append({"what": "IMAP FETCH BODY.PEEK[]", "result": "OK"})
            return "OK", [(b"x", raw)]

        def logout(self):
            pass
    return FakeImap


def _fake_smtp(outbox, steps):
    class FakeSmtp:
        def __init__(self, host, port, timeout=None):
            self.host, self.port = host, port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            _require(context is not None, "SMTP TLS kullanmalı")

        def login(self, user, password):
            pass

        def send_message(self, message):
            outbox.append(message)
            steps.append({"what": f"SMTP {self.host}:{self.port} STARTTLS → {message['To']}", "result": "250 OK"})
    return FakeSmtp


def _walk(adapter):
    """Reads every message the way the dashboard does, then answers the first one that accepts a reply."""
    messages = adapter.fetch_unread_messages()
    _require(not getattr(adapter, "error", ""), getattr(adapter, "error", ""))
    _require(messages, "Mesaj okunamadı")
    checked = [(m, adapter.fetch_context(m.id)) for m in messages]
    for message, context in checked:
        _require("error" not in context.data, context.data.get("error"))
        adapter.evaluate_rules(message, context)
    message, context = next((pair for pair in checked if pair[0].can_reply and not pair[0].no_response_needed))
    text = adapter.order_template(message, context.data.get("order")) or FALLBACK_REPLY
    result = adapter.send_reply(message.id, text, dry_run=False)
    _require(result.status == "sent", result.detail)
    return messages, message, context, text


# ---- channels ------------------------------------------------------------------------
def _trendyol(storage, steps):
    received = {}

    def routes(request):
        _require(request.headers.get("authorization") == _basic("ornek-key", "ornek-secret"), "Basic auth eksik")
        _require(request.headers.get("user-agent") == "1234 - SelfIntegration", "User-Agent yanlış")
        path = request.url.path
        if path == "/integration/qna/sellers/1234/questions/filter":
            _require(request.url.params.get("status") == "WAITING_FOR_ANSWER", "Soru durumu yanlış")
            return 200, {"content": [{"id": 7001, "text": "Bu kupalar bulaşık makinesine girer mi?", "userName": "A*** K***",
                                      "productName": "Seramik Kupa Seti", "creationDate": int(_days_ago(0).timestamp() * 1000)}]}
        if path == "/integration/order/sellers/1234/claims":
            return 200, {"content": [{"claimId": "c9f1", "orderNumber": "10984", "customerFirstName": "Mehmet",
                                      "customerLastName": "Demir", "claimDate": int(_days_ago(1).timestamp() * 1000),
                                      "items": [{"orderLine": {"productName": "Cam Saklama Kabı"}, "claimItems": [
                                          {"customerClaimItemReason": {"name": "Ürün hasarlı geldi"}}]}]}]}
        if path == "/integration/order/sellers/1234/v2/orders":  # v1 /orders was shut down on 15 October 2026
            params = request.url.params
            if "orderNumber" not in params:
                start, end = int(params.get("startDate") or 0), int(params.get("endDate") or 0)
                _require(start and end, "Sipariş listesi startDate ve endDate ile çekilmeli")
                _require(0 < end - start <= 14 * 86400000, "Tarih aralığı en fazla 2 hafta olmalı")
                _require(start >= _days_ago(31).timestamp() * 1000, "En fazla 1 ay geriye gidilebilir")
                _require(int(params.get("size") or 0) <= 200, "Sayfa boyutu en fazla 200")
                received.setdefault("windows", []).append((start, end))
            return 200, {"content": [{"orderNumber": "10984", "customerFirstName": "Mehmet", "customerLastName": "Demir",
                                      "packageTotalPrice": 1250.0, "packageGrossAmount": 1400.0, "currencyCode": "TRY",
                                      "status": "Delivered",
                                      "cargoTrackingNumber": "7330001", "cargoProviderName": "Aras Kargo",
                                      "originShipmentDate": int(_days_ago(6).timestamp() * 1000),  # package created
                                      "packageHistories": [
                                          {"status": "Created", "createdDate": int(_days_ago(6).timestamp() * 1000)},
                                          {"status": "Shipped", "createdDate": int(_days_ago(4).timestamp() * 1000)}],
                                      "lines": [{"productName": "Cam Saklama Kabı"}]}]}
        if path == "/integration/qna/sellers/1234/questions/7001/answers" and request.method == "POST":
            received["text"] = json.loads(request.content)["text"]
            return 200, {"message": "Your answer has been successfully saved."}
        raise ContractError(f"Tanımsız uç: {request.method} {path}")

    adapter = TrendyolAdapter(ProofStorage(storage, TRENDYOL), transport=_server(routes, steps))
    messages, message, context, text = _walk(adapter)
    claim = adapter.fetch_context("c-c9f1").data
    _require((claim.get("order") or {}).get("total") == 1250.0, "Sipariş tutarı packageTotalPrice alanından okunmalı")
    _require((claim.get("order") or {}).get("days_since_shipped") == 4, "Kargo tarihi packageHistories içindeki Shipped kaydı olmalı")
    windows = sorted(received.get("windows") or [])
    _require(len(windows) >= 2 and windows[0][0] <= _days_ago(29).timestamp() * 1000,
             "Son 30 gün 2 haftalık pencerelerle çekilmeli")
    _require(all(a[1] + 1 == b[0] for a, b in zip(windows, windows[1:])), "Tarih pencereleri arasında boşluk olmamalı")
    return messages, message, context, text, received.get("text")


def _hepsiburada(storage, steps):
    received = {}

    def routes(request):
        _require(request.headers.get("authorization") == _basic("m-1", "ornek-anahtar"), "Basic auth eksik")
        _require(request.headers.get("user-agent") == "ornek_gelistirici", "User-Agent eksik")
        _require(request.headers.get("merchantid") == "m-1", "merchantId başlığı eksik")
        host, path = request.url.host, request.url.path
        if host == "api-asktoseller-merchant.hepsiburada.com" and path == "/api/v1.0/issues":
            _require(request.url.params.get("status") == "1", "Cevap bekleyenler status=1 ile çekilmeli")
            return 200, {"data": [{"issueNumber": 551, "customerId": "guid-1", "orderNumber": "2041",
                                   "status": "WaitingForAnswer", "subject": {"description": "Kargo"},
                                   "lastContent": "Kargom nerede?", "product": {"name": "Bluetooth Kulaklık"},
                                   "createdAt": _days_ago(0).isoformat(),
                                   "expireDate": (_days_ago(0) + timedelta(hours=20)).isoformat()}],
                         "currentPage": 1, "totalPageCount": 1, "totalItemCount": 1}
        if host == "oms-external.hepsiburada.com" and path == "/claims/merchantId/m-1/status/AwaitingAction":
            _require(request.url.params.get("limit") and request.url.params.get("endDate"), "limit ve endDate zorunlu")
            return 200, [{"number": "CLM-7781", "claimType": "Iade", "claimDate": _days_ago(1).isoformat(),
                          "orderNumber": "2041", "customerName": "Elif Arslan", "explanation": "Ürün çalışmıyor"}]
        if host == "oms-external.hepsiburada.com" and path == "/orders/merchantid/m-1/ordernumber/2041":
            # OrderRepresentation: item name is 'name', totalPrice is Money; the tracking number is on the package.
            return 200, {"customer": {"customerId": "guid-1", "name": "Elif Arslan"}, "items": [
                {"name": "Bluetooth Kulaklık", "totalPrice": {"amount": 749.0, "currency": "TRY"}, "status": "Shipped",
                 "cargoCompany": "HepsiJET", "packageNumber": "P-9921"},
                {"name": "Taşıma Kılıfı", "totalPrice": {"amount": 101.0, "currency": "TRY"}, "status": "Shipped",
                 "cargoCompany": "HepsiJET", "packageNumber": "P-9921"}]}
        if host == "oms-external.hepsiburada.com" and path == "/packages/merchantid/m-1/packagenumber/P-9921":
            return 200, [{"packageNumber": "P-9921", "trackingInfoCode": "HJ7788", "cargoCompany": "HepsiJET", "status": "Shipped"}]
        if path == "/api/v1.0/issues/551/answer" and request.method == "POST":
            _require(request.headers.get("content-type", "").startswith("multipart/form-data"), "Cevap multipart gönderilmeli")
            body = request.content.decode()
            _require('name="Answer"' in body, "Answer alanı eksik")
            received["text"] = body.split("\r\n\r\n", 1)[1].rsplit("\r\n--", 1)[0]
            return 200, {"isSuccess": True}
        raise ContractError(f"Tanımsız uç: {request.method} {host}{path}")

    adapter = HepsiburadaAdapter(ProofStorage(storage, HEPSIBURADA), transport=_server(routes, steps))
    messages, message, context, text = _walk(adapter)
    claim = next((m for m in messages if m.kind == "claim"), None)
    _require(claim and claim.id == "c-CLM-7781" and claim.subject == "Talep: Iade" and claim.received_at,
             "Talep alanları number/claimType/claimDate adlarıyla okunmalı")
    order = adapter.fetch_context(claim.id).data.get("order") or {}
    _require(order.get("items") == ["Bluetooth Kulaklık", "Taşıma Kılıfı"] and order.get("total") == 850.0,
             "Sipariş ürün adı 'name' alanından, tutar satırların toplamından okunmalı")
    _require(order.get("tracking_number") == "HJ7788", "Takip numarası paket ucundan okunmalı")
    return messages, message, context, text, received.get("text")


def _amazon(storage, steps):
    order_id = "171-2233445-6677889"
    raw = (f"From: Deniz Aydin - Amazon Marketplace <abc123@marketplace.amazon.com.tr>\r\nSubject: Siparis {order_id}\r\n"
           f"Message-ID: <relay@amazon>\r\nDate: {formatdate()}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
           "------------- Begin message -------------\r\nKargom nerede?\r\n------------- End message -------------\r\n"
           ).encode()
    outbox = []

    def routes(request):
        split = urlsplit(str(request.url))
        if split.netloc == "api.amazon.com":
            _require(b"grant_type=refresh_token" in request.content, "LWA isteği yanlış")
            return 200, {"access_token": "ornek-erisim", "expires_in": 3600}
        _require(split.netloc == "sellingpartnerapi-eu.amazon.com", "SP-API bölgesi yanlış")
        _require(request.headers.get("x-amz-access-token") == "ornek-erisim", "x-amz-access-token eksik")
        _require(request.headers.get("x-amz-date") and "MailBot" in request.headers.get("user-agent", ""),
                 "x-amz-date veya User-Agent eksik")
        if split.path == f"/orders/2026-01-01/orders/{order_id}":
            _require("PACKAGES" in request.url.params.get("includedData", ""), "includedData eksik")
            return 200, {"order": {
                "orderId": order_id, "buyer": {"buyerName": "Deniz Aydın"}, "fulfillment": {"fulfillmentStatus": "SHIPPED"},
                "proceeds": {"grandTotal": {"amount": "199.00", "currencyCode": "TRY"}},
                "orderItems": [{"product": {"title": "USB-C Şarj Kablosu"}}],
                "packages": [{"trackingNumber": "TBA3048812", "carrier": "Amazon Lojistik", "shipTime": _days_ago(5).isoformat()}]}}
        if split.path == "/orders/2026-01-01/orders":
            _require(request.url.params.get("marketplaceIds") == "A33AVAJ2PDY3EV", "marketplaceIds eksik")
            return 200, {"orders": [{"proceeds": {"grandTotal": {"amount": "199.00", "currencyCode": "TRY"}}}]}
        raise ContractError(f"Tanımsız uç: {request.method} {split.path}")

    adapter = AmazonAdapter(ProofStorage(storage, AMAZON), transport=_server(routes, steps),
                            imap_class=_fake_imap(raw, steps), smtp_class=_fake_smtp(outbox, steps))
    messages, message, context, text = _walk(adapter)
    _require(outbox and outbox[0]["To"] == message.sender and outbox[0]["In-Reply-To"] == "<relay@amazon>",
             "Cevap Amazon relay adresine aynı konuşmada gitmeli")
    return messages, message, context, text, outbox[0].get_content().strip()


def _ebay(storage, steps):
    received = {}

    class FakeEbayClient(EbayClient):
        def _send(self, req, context):
            url = urlsplit(req.full_url)
            data = None
            if url.path.endswith("/oauth2/token"):
                data = {"access_token": "ornek-erisim", "expires_in": 7200}
            elif url.path == "/commerce/message/v1/conversation":
                data = {"conversations": [{"conversationId": "conv-1", "conversationTitle": "Handmade ceramic mug", "latestMessage": {
                    "messageId": "m1", "senderUsername": "uk_buyer_22", "messageBody": "Hi, where is my order?",
                    "createdDate": _days_ago(0).isoformat()}}]}
            elif url.path == "/commerce/message/v1/conversation/conv-1":
                data = {"messages": []}
            elif url.path == "/sell/fulfillment/v1/order":
                data = {"orders": [{"orderId": "12-34567-89012", "buyer": {"username": "uk_buyer_22"}, "creationDate": _days_ago(14).isoformat(),
                                    "orderPaymentStatus": "PAID", "orderFulfillmentStatus": "FULFILLED",
                                    "pricingSummary": {"total": {"value": "12.99", "currency": "GBP"}},
                                    "fulfillmentStartInstructions": [{"shippingStep": {"shipTo": {"fullName": "Emma Clarke"}}}],
                                    "lineItems": [{"title": "Handmade ceramic mug"}]}]}
            elif url.path.endswith("/shipping_fulfillment"):
                data = {"fulfillments": [{"shipmentTrackingNumber": "AB123456789GB", "shippingCarrierCode": "ROYAL_MAIL",
                                          "shippedDate": _days_ago(13).isoformat()}]}
            elif url.path == "/commerce/message/v1/send_message":
                received["text"] = json.loads(req.data)["messageText"]
                data = {}
            elif url.path == "/commerce/message/v1/update_conversation":
                data = {}
            _require(data is not None, f"Tanımsız uç: {url.path}")
            steps.append({"what": f"{req.get_method()} {url.scheme}://{url.netloc}{url.path}", "result": "HTTP 200"})
            return data

    adapter = EbayAdapter(ProofStorage(storage, EBAY), client_factory=FakeEbayClient)
    return (*_walk(adapter), received.get("text"))


def _cankaya(storage, steps):
    raw = (f"From: Ali Yilmaz <ali@cankaya.edu.tr>\r\nSubject: CENG 407 ofis saati\r\nMessage-ID: <soru@cankaya.edu.tr>\r\n"
           f"Date: {formatdate()}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
           "Hocam CENG 407 ofis saatiniz ne zaman?").encode()
    outbox = []
    adapter = CankayaWebmailAdapter(ProofStorage(storage, {"webmail_host": ""}), _fake_imap(raw, steps), _fake_smtp(outbox, steps))
    adapter.connect("hoca@cankaya.edu.tr", "ornek")
    _require(adapter.is_live, adapter.error)
    messages = adapter.fetch_unread_messages()
    message = messages[0]
    context = adapter.fetch_context(message.id)
    text = adapter.draft(message, context, "template", "OFFICE_HOURS")["text"]
    _require(adapter.send_reply(message.id, text, dry_run=False).status == "sent", "Gönderilemedi")
    _require(outbox[0]["In-Reply-To"] == "<soru@cankaya.edu.tr>", "Cevap aynı konuşmada gitmeli")
    return messages, message, context, text, outbox[0].get_content().strip()


RUNNERS = {"ebay": _ebay, "trendyol": _trendyol, "hepsiburada": _hepsiburada, "amazon": _amazon, "cankaya": _cankaya}


def run(channel, storage):
    steps = []
    try:
        messages, message, context, text, delivered = RUNNERS[channel](storage, steps)
        _require(delivered == text.strip(), "Sunucuya ulaşan metin taslakla aynı değil")
    except Exception as e:  # a failed proof is a result to show, not a crash
        return {"ok": False, "channel": channel, "steps": steps, "message": f"Örnek akış başarısız: {e}"}
    order = context.data.get("order") or {}
    summary = f"{len(messages)} kayıt okundu, {len(steps)} istek doğrulandı"
    if order.get("tracking_number"):
        summary += f", sipariş eşleşti ({order['tracking_number']})"
    storage.add_log({"channel": channel, "from": message.sender_name, "subject": message.subject, "snippet": message.body[:200],
                     "reply_text": text, "status": "sample", "reason": f"{summary}. {NOTICE}", "model": "", "steps": steps})
    return {"ok": True, "channel": channel, "steps": steps, "message": f"{summary}. {NOTICE}"}


def seed(storage):
    """Gives every channel one real example in its records on first run."""
    for channel in RUNNERS:
        if not any(log.get("status") == "sample" for log in storage.get_logs(limit=1000, channel=channel)):
            run(channel, storage)
