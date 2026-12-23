"""HTTP clients for the Trendyol, Hepsiburada and Amazon seller APIs.

Endpoints follow the sellers' official docs (checked December 2026): developers.trendyol.com,
developers.hepsiburada.com and the Amazon SP-API models. Each client takes an optional httpx transport,
which is how proof.py and the tests run this same code against a fake server.
"""
import statistics
import time
from datetime import datetime, timedelta, timezone

import httpx

TIMEOUT = 30
TRENDYOL_HOSTS = {"production": "https://apigw.trendyol.com/integration",
                  "stage": "https://stageapigw.trendyol.com/integration"}
HEPSIBURADA_HOSTS = {
    "production": {"questions": "https://api-asktoseller-merchant.hepsiburada.com", "orders": "https://oms-external.hepsiburada.com"},
    "sit": {"questions": "https://api-asktoseller-merchant-sit.hepsiburada.com", "orders": "https://oms-external-sit.hepsiburada.com"},
}
AMAZON_HOSTS = {"eu": "https://sellingpartnerapi-eu.amazon.com", "na": "https://sellingpartnerapi-na.amazon.com",
                "fe": "https://sellingpartnerapi-fe.amazon.com"}
AMAZON_TOKEN_URL = "https://api.amazon.com/auth/o2/token"
AMAZON_ORDERS = "/orders/2026-01-01/orders"
TRENDYOL_MIN_ANSWER, MAX_ANSWER = 10, 2000
SHOP_WINDOW_DAYS = 30
TRENDYOL_WINDOW_DAYS = 14  # Trendyol accepts at most two weeks between startDate and endDate
HEPSIBURADA_QUESTION_PAGES = 3
TRENDYOL_VOID = {"Cancelled", "UnPacked", "UnSupplied", "Returned"}  # packages that are not a sale
MAX_ORDER_PAGES = 20  # shortcut: 30-day totals stop at 20 pages per window, raise for a shop over about 4000 orders


class MarketplaceError(RuntimeError):
    pass


AUTH_HINTS = {
    "production": "API anahtarı/şifresi yanlış olabilir veya hesabın bu servise izni yok",
    "stage": ("Trendyol STAGE ortamı: çağrı yapılan IP adresinin Trendyol tarafından izin listesine alınması ve "
              "ayrı test hesabı bilgileri gerekir; canlı mağaza anahtarları burada çalışmaz"),
    "sit": ("Hepsiburada SIT (test) ortamı: Hepsiburada'dan alınan ayrı test mağazası (merchant) bilgileri gerekir; "
            "canlı mağaza bilgileri burada çalışmaz"),
}


class ApiClient:
    env_setting = ""  # the settings key that picks production or the test environment

    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport

    @property
    def env(self):
        value = self.settings.get(self.env_setting) if self.env_setting else ""
        return value if value in AUTH_HINTS else "production"

    def auth_hint(self):
        return AUTH_HINTS[self.env]

    def _field(self, name):
        return str(self.settings.get(name) or "").strip()

    def _call(self, method, url, context, **kwargs):
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT) as http:
                response = http.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise MarketplaceError(f"{context}: bağlantı kurulamadı ({type(e).__name__})") from None
        # Trendyol's stage gateway answers 503, not 403, to an IP address that is not on its list.
        if response.status_code in (401, 403) or (response.status_code == 503 and self.env == "stage"):
            # The hint comes before the body: metrics.short_detail keeps only the text up to "(HTTP nnn)".
            raise MarketplaceError(f"{context}: {self.auth_hint()} (HTTP {response.status_code}): {response.text[:300]}")
        if response.status_code >= 400:
            raise MarketplaceError(f"{context} (HTTP {response.status_code}): {response.text[:300]}")
        try:
            return response.json() if response.content else {}
        except ValueError:
            return {"text": response.text}


def _rows(data):
    """Hepsiburada's docs do not show the list envelope, so accept a bare list or the usual wrappers."""
    if isinstance(data, list):
        return data
    return next((data[key] for key in ("data", "items", "content", "issues", "claims") if isinstance(data.get(key), list)), [])


def parse_date(value):
    """Datetime from an ISO string or a Trendyol millisecond timestamp."""
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OSError):
        return None


def _money(value):
    """Amount from a plain number or a Money object {amount, currency}."""
    return value.get("amount") if isinstance(value, dict) else value


def _shipped(value):
    shipped = parse_date(value)
    if not shipped:
        return {"shipped_date": "", "days_since_shipped": None}
    return {"shipped_date": shipped.date().isoformat(), "days_since_shipped": (datetime.now(timezone.utc) - shipped).days}


def _order(order_id, buyer, name, items, total, currency, status, tracking, carrier, shipped):
    """The same shape eBay's summarize_order returns, so the refund rules and templates work unchanged."""
    return {"order_id": str(order_id), "buyer_username": buyer, "buyer_full_name": name, "items": items, "total": total,
            "currency": currency, "payment_status": "PAID", "fulfillment_status": status, "tracking_number": tracking,
            "carrier": carrier, "already_refunded": False, **_shipped(shipped)}


def shop_from(totals):
    """Same two figures as ebay.shop_stats; None when the API gave no amounts, which makes the rules ask for evidence."""
    totals = [t for t in totals if t > 0]
    return {"sales_30d": sum(totals), "typical_order": statistics.median(totals)} if totals else None


# ---- Trendyol --------------------------------------------------------------------
class TrendyolClient(ApiClient):
    env_setting = "trendyol_env"

    def __init__(self, settings, transport=None):
        super().__init__(settings, transport)
        self.base = TRENDYOL_HOSTS.get(settings.get("trendyol_env"), TRENDYOL_HOSTS["production"])
        self.seller = self._field("trendyol_seller_id")

    def _api(self, method, path, context, **kwargs):
        headers = {"User-Agent": f"{self.seller} - SelfIntegration",
                   "storeFrontCode": self._field("trendyol_storefront") or "TR"}
        auth = (self._field("trendyol_api_key"), self._field("trendyol_api_secret"))
        return self._call(method, self.base + path, context, auth=auth, headers=headers, **kwargs)

    def questions(self):
        data = self._api("GET", f"/qna/sellers/{self.seller}/questions/filter", "Trendyol soruları okunamadı", params={
            "status": "WAITING_FOR_ANSWER", "size": 50, "page": 0, "orderByField": "CreatedDate", "orderByDirection": "DESC"})
        return data.get("content") or []

    def answer(self, question_id, text):
        return self._api("POST", f"/qna/sellers/{self.seller}/questions/{question_id}/answers", "Trendyol cevabı gönderilemedi",
                         json={"text": text[:MAX_ANSWER]})

    def claims(self):
        data = self._api("GET", f"/order/sellers/{self.seller}/claims", "Trendyol iade talepleri okunamadı",
                         params={"claimItemStatus": "WaitingInAction", "size": 50, "page": 0})
        return data.get("content") or []

    def _packages(self, context, **params):
        # v1 /orders was shut down on 15 October 2026; v2 is the only order list now.
        rows = []
        for page in range(MAX_ORDER_PAGES):
            data = self._api("GET", f"/order/sellers/{self.seller}/v2/orders", context,
                             params={**params, "size": 200, "page": page})
            rows += data.get("content") or []
            if page + 1 >= int(data.get("totalPages") or 0):
                break
        return rows

    @staticmethod
    def _windows():
        """The last 30 days in windows of at most two weeks, since Trendyol rejects a longer range.
        Windows are half-open (endDate is one ms before the next startDate) so no package is counted twice."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=SHOP_WINDOW_DAYS)
        while start < now:
            end = min(start + timedelta(days=TRENDYOL_WINDOW_DAYS), now)
            yield {"startDate": int(start.timestamp() * 1000), "endDate": int(end.timestamp() * 1000) - 1}
            start = end

    def order(self, order_number):
        """One order can be several packages (split shipment, part cancelled): the live ones are added up."""
        context = "Trendyol siparişi okunamadı"
        rows = self._packages(context, orderNumber=order_number)
        if not rows:  # without dates the service may only look at the last week
            rows = [row for window in self._windows() for row in self._packages(context, orderNumber=order_number, **window)]
        if not rows:
            return None
        packages = [r for r in rows if r.get("status") not in TRENDYOL_VOID] or rows[:1]
        order = self.summarize(packages[0])
        order["items"] = [line.get("productName", "") for r in packages for line in r.get("lines") or []]
        if len(packages) > 1:
            order["total"] = round(sum(float(self.amount(r) or 0) for r in packages), 2)
        return order

    def shop(self):
        return shop_from([float(self.amount(row) or 0) for window in self._windows()
                          for row in self._packages("Trendyol satışları okunamadı", **window)
                          if row.get("status") not in TRENDYOL_VOID])

    @staticmethod
    def amount(raw):
        """v2 packages carry packageTotalPrice (after discounts); the others are kept as fallbacks."""
        return next((raw[key] for key in ("packageTotalPrice", "packageGrossAmount", "totalPrice") if raw.get(key) is not None), None)

    @classmethod
    def summarize(cls, raw):
        # originShipmentDate is when the package was created, not shipped; the history has the real hand-over.
        shipped = next((h.get("createdDate") for h in raw.get("packageHistories") or [] if h.get("status") == "Shipped"), None)
        name = f"{raw.get('customerFirstName') or ''} {raw.get('customerLastName') or ''}".strip()
        return _order(raw.get("orderNumber"), name, name, [line.get("productName", "") for line in raw.get("lines") or []],
                      cls.amount(raw), raw.get("currencyCode") or "TRY", raw.get("status", ""),
                      raw.get("cargoTrackingNumber") or "", raw.get("cargoProviderName") or "", shipped)


# ---- Hepsiburada -----------------------------------------------------------------
class HepsiburadaClient(ApiClient):
    env_setting = "hepsiburada_env"

    def __init__(self, settings, transport=None):
        super().__init__(settings, transport)
        self.hosts = HEPSIBURADA_HOSTS.get(settings.get("hepsiburada_env"), HEPSIBURADA_HOSTS["production"])
        self.merchant = self._field("hepsiburada_merchant_id")

    def _api(self, method, host, path, context, **kwargs):
        headers = {"User-Agent": self._field("hepsiburada_user_agent"), "merchantId": self.merchant}
        auth = (self._field("hepsiburada_username") or self.merchant, self._field("hepsiburada_password"))
        return self._call(method, self.hosts[host] + path, context, auth=auth, headers=headers, **kwargs)

    def questions(self):
        """The list comes in a {data: [...], totalPageCount, ...} envelope; reads up to three pages."""
        rows = []
        for page in range(1, HEPSIBURADA_QUESTION_PAGES + 1):
            data = self._api("GET", "questions", "/api/v1.0/issues", "Hepsiburada soruları okunamadı", params={
                "status": 1, "page": page, "size": 50, "sortBy": 0, "desc": "true"})
            rows += _rows(data)
            more = isinstance(data, dict) and (page < int(data.get("totalPageCount") or 0) or bool(data.get("nextPage")))
            if not more:
                break
        return rows

    def answer(self, number, text):
        # The endpoint is multipart/form-data; (None, text) sends a plain field with no file.
        return self._api("POST", "questions", f"/api/v1.0/issues/{number}/answer", "Hepsiburada cevabı gönderilemedi",
                         files={"Answer": (None, text[:MAX_ANSWER])})

    def claims(self):
        now = datetime.now()  # AwaitingAction: settled claims are left out
        return _rows(self._api("GET", "orders", f"/claims/merchantId/{self.merchant}/status/AwaitingAction",
                               "Hepsiburada talepleri okunamadı", params={
                                   "beginDate": (now - timedelta(days=14)).strftime("%Y-%m-%d %H:%M"),
                                   "endDate": now.strftime("%Y-%m-%d %H:%M"), "offset": 0, "limit": 50}))

    def order(self, order_number):
        raw = self._api("GET", "orders", f"/orders/merchantid/{self.merchant}/ordernumber/{order_number}",
                        "Hepsiburada siparişi okunamadı")
        if not raw:
            return None
        order = self.summarize(raw, order_number)
        number = next((i["packageNumber"] for i in raw.get("items") or [] if i.get("packageNumber")), "")
        if number and not order["tracking_number"]:
            try:
                package = self._api("GET", "orders", f"/packages/merchantid/{self.merchant}/packagenumber/{number}",
                                    "Hepsiburada paketi okunamadı")
            except MarketplaceError:  # the order is still worth showing without its tracking number
                package = {}
            package = next(iter(package), {}) if isinstance(package, list) else package
            order["tracking_number"] = package.get("trackingInfoCode") or ""
            order["carrier"] = package.get("cargoCompany") or order["carrier"]
        return order

    @staticmethod
    def summarize(raw, order_number):
        # OrderRepresentation: items[].name and totalPrice as Money, one per line and no order total; the tracking
        # number is on the package endpoint, and no endpoint gives the ship date by order.
        items = raw.get("items") or []
        first = items[0] if items else {}
        price = raw.get("totalPrice") or first.get("totalPrice")
        lines = [_money(i.get("totalPrice")) for i in items]
        total = _money(raw.get("totalPrice"))
        if total is None and lines and None not in lines:
            total = round(sum(float(line) for line in lines), 2)
        customer = raw.get("customer") or {}
        name = customer.get("name") or raw.get("customerName") or ""
        currency = (price.get("currency") if isinstance(price, dict) else None) or raw.get("currency") or "TRY"
        return _order(order_number, name, name, [i.get("name") or i.get("productName") or "" for i in items],
                      total, currency, raw.get("status") or first.get("status") or "",
                      first.get("cargoTrackingNumber") or first.get("trackingNumber") or "",
                      first.get("cargoCompany") or "", first.get("shippedDate") or raw.get("shippedDate"))


# ---- Amazon ------------------------------------------------------------------------
_lwa_tokens = {}


class AmazonClient(ApiClient):
    """SP-API has no way to read buyer messages, so this client only supplies order details; the adapter
    reads and answers buyers through the seller's mailbox, the same relay Seller Central uses."""

    def __init__(self, settings, transport=None):
        super().__init__(settings, transport)
        self.host = AMAZON_HOSTS.get(settings.get("amazon_region"), AMAZON_HOSTS["eu"])
        self.marketplace = self._field("amazon_marketplace_id")

    def _token(self):
        refresh = self._field("amazon_refresh_token")
        cached = _lwa_tokens.get(refresh)
        if cached and cached[1] > time.time() + 60 and not self.transport:
            return cached[0]
        data = self._call("POST", AMAZON_TOKEN_URL, "Amazon girişi başarısız", data={
            "grant_type": "refresh_token", "refresh_token": refresh,
            "client_id": self._field("amazon_lwa_client_id"), "client_secret": self._field("amazon_lwa_client_secret")})
        token = data.get("access_token")
        if not token:
            raise MarketplaceError("Amazon girişi başarısız: erişim anahtarı dönmedi")
        if not self.transport:
            _lwa_tokens[refresh] = (token, time.time() + int(data.get("expires_in", 3600)))
        return token

    def _api(self, path, context, params):
        return self._call("GET", self.host + path, context, params=params,
                          headers={
                              "x-amz-access-token": self._token(), "Accept": "application/json",
                              "User-Agent": "MailBot/1.0 (Language=Python)",  # both are required by the SP-API docs
                              "x-amz-date": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")})

    def order(self, order_id):
        data = self._api(f"{AMAZON_ORDERS}/{order_id}", "Amazon siparişi okunamadı",
                         {"includedData": "BUYER,PROCEEDS,FULFILLMENT,PACKAGES"})
        raw = data.get("order") or data
        return self.summarize(raw) if raw.get("orderId") else None

    def shop(self):
        start = (datetime.now(timezone.utc) - timedelta(days=SHOP_WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {"createdAfter": start, "marketplaceIds": self.marketplace, "includedData": "PROCEEDS", "maxResultsPerPage": 100}
        orders = []
        for _ in range(MAX_ORDER_PAGES):  # also the burst limit of searchOrders
            data = self._api(AMAZON_ORDERS, "Amazon satışları okunamadı", params)
            orders += data.get("orders") or []
            token = (data.get("pagination") or {}).get("nextToken")
            if not token:
                break
            params["paginationToken"] = token
        return shop_from(float(((o.get("proceeds") or {}).get("grandTotal") or {}).get("amount") or 0) for o in orders)

    @staticmethod
    def summarize(raw):
        total = (raw.get("proceeds") or {}).get("grandTotal") or {}
        package = next(iter(raw.get("packages") or []), {})
        name = (raw.get("buyer") or {}).get("buyerName") or ""
        items = [(i.get("product") or {}).get("title") or "" for i in raw.get("orderItems") or []]
        return _order(raw.get("orderId"), name, name, items, total.get("amount"), total.get("currencyCode") or "",
                      (raw.get("fulfillment") or {}).get("fulfillmentStatus") or "", package.get("trackingNumber") or "",
                      package.get("carrier") or "", package.get("shipTime"))
