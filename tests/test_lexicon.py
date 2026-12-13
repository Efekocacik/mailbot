"""Checks for the shared Turkish/English base-word lexicon (lexicon.json / lexicon.py): the table and its fallback,
stems and verb forms, a paired TR/EN corpus that must mean the same, language detection on labelled samples, the
wiring into the tone guard and adapters.detect_language, and a random-Unicode property test. Offline: no model calls.

Run: .venv/bin/python3 tests/test_lexicon.py
"""
import json
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
os.environ["MAILBOT_RAG_OFFLINE"] = "1"  # retrieval uses keyword search only: no Ollama in tests
os.environ["MAILBOT_NO_METRICS"] = "1"

import storage as storage_mod  # noqa: E402

tmp = tempfile.mkdtemp()
storage_mod.DATA_DIR = tmp
for name in ("SETTINGS", "LOGS", "SEEN", "REFUNDS"):
    setattr(storage_mod, f"{name}_FILE", os.path.join(tmp, f"{name.lower()}.json"))

import adapters as adapters_mod  # noqa: E402
import lexicon  # noqa: E402
import tones  # noqa: E402


def offline(settings, system, user, dummy):
    return dummy, "offline-dummy", True


tones.local_draft = offline  # nothing below may reach a real model
adapters_mod.local_draft = offline

# ---- corpus ------------------------------------------------------------------------
# (Turkish, English, expected claims): the two sentences of a pair mean the same thing.
PAIRS = [
    # refund: future, done, negated and ability-negated forms, vowel-harmony variants
    ("İade edilecek.", "It will be refunded.", {("refund", "yes")}),
    ("Ücretiniz iade edilecektir.", "Your payment will be refunded.", {("refund", "yes")}),
    ("Ücretinizi iade edeceğiz.", "We will refund your payment.", {("refund", "yes")}),
    ("İade yarın yapılacak.", "The refund will be made tomorrow.", {("refund", "yes")}),
    ("İade iki gün içinde yapılacak.", "The refund will be made within two days.", {("refund", "yes")}),
    ("İade edilemiyor.", "It cannot be refunded.", {("refund", "no")}),
    ("İade edilmeyecek.", "It will not be refunded.", {("refund", "no")}),
    ("İade yapılamıyor.", "We are unable to refund it.", {("refund", "no")}),
    ("İade yapılmayacak.", "No refund will be made.", {("refund", "no")}),
    ("Maalesef iade yapamıyoruz.", "Unfortunately we cannot refund it.", {("refund", "no")}),
    ("İade mümkün değil.", "A refund is not possible.", {("refund", "no")}),
    ("İade yapılmadı.", "The refund has not been made.", {("refund", "no")}),
    ("Bu ürün için iade yok.", "There is no refund for this item.", {("refund", "no")}),
    ("İade edildi.", "It has been refunded.", {("refund", "done")}),
    ("Ücretinizi iade ettik.", "We have refunded your payment.", {("refund", "done")}),
    ("İadeniz 15 Ekim'de yapıldı.", "Your refund was made on 15 October.", {("refund", "done")}),
    ("İade talebinizi inceliyoruz.", "We are reviewing your refund request.", {("refund", "open")}),
    ("Ücret iadesi yapılabilir mi?", "Can the payment be refunded?", {("refund", "open")}),
    # decisions on a refund request
    ("İade talebiniz reddedildi.", "Your refund request was denied.", {("refund", "no"), ("rejection", "done")}),
    ("İade talebiniz onaylandı.", "Your refund request has been approved.", {("refund", "done"), ("approval", "done")}),
    # replacement, discount, free service
    ("Ürününüzü değiştireceğiz.", "We will replace your item.", {("replacement", "yes")}),
    ("Değişim yapılamıyor.", "A replacement is not possible.", {("replacement", "no")}),
    ("Yenisini gönderdik.", "We have sent a replacement.", {("replacement", "done")}),
    ("Size %10 indirim tanımlayacağız.", "We will give you a 10% discount.", {("discount", "yes")}),
    ("İndirim uygulanamaz.", "No discount can be applied.", {("discount", "no")}),
    ("Kupon kodunuz tanımlandı.", "Your coupon code has been issued.", {("discount", "done")}),
    ("Kargo ücretini biz karşılayacağız.", "We will cover the shipping cost.", {("free_shipping", "yes")}),
    ("Kargo ücretini karşılayamıyoruz.", "We cannot cover the shipping cost.", {("free_shipping", "no")}),
    ("Kargo ücretsizdir.", "Delivery is free of charge.", {("shipment", "yes"), ("free_shipping", "yes")}),
    # academic decisions: extension, grade, attendance, make-up exam
    ("Ek süre onaylandı.", "An extension has been granted.", {("extension", "done"), ("approval", "done")}),
    ("Ek süre veremem.", "I cannot give you an extension.", {("extension", "no")}),
    ("Size ek süre vereceğim.", "I will give you an extension.", {("extension", "yes")}),
    ("Haftaya ek süre vereceğim.", "I will give you an extension next week.", {("extension", "yes")}),
    ("Ek süre talebiniz değerlendirilecek.", "Your extension request will be reviewed.", {("extension", "open")}),
    ("Ek süre talebiniz reddedildi.", "Your extension request has been denied.",
     {("extension", "no"), ("rejection", "done")}),
    ("Notunuzu değiştiremem.", "I cannot change your grade.", {("grade_change", "no")}),
    ("Notunuzu yükselttim.", "I have raised your grade.", {("grade_change", "done")}),
    ("Not değişikliği yapılmayacak.", "Your grade will not be changed.", {("grade_change", "no")}),
    ("Devamsızlığınız affedildi.", "Your absence has been excused.", {("attendance_excuse", "done")}),
    ("Devamsızlığınız affedilemez.", "Your absence cannot be excused.", {("attendance_excuse", "no")}),
    ("Mazeret sınavına girebilirsiniz.", "You can take the make-up exam.", {("makeup_exam", "yes")}),
    ("Bütünleme sınavı yapılmayacak.", "There will be no resit exam.", {("makeup_exam", "no")}),
    ("Talebiniz kabul edildi.", "Your request has been accepted.", {("approval", "done")}),
    ("Talebiniz reddedildi.", "Your request has been rejected.", {("rejection", "done")}),
    ("Başvurunuz onaylanmadı.", "Your application was not approved.", {("approval", "no")}),
    # shipment, with weekday and relative-day words
    ("Siparişiniz kargoya verildi.", "Your order has been shipped.", {("shipment", "done")}),
    ("Siparişiniz Cuma günü kargoya verilecek.", "Your order will be shipped on Friday.", {("shipment", "yes")}),
    ("Kargonuz henüz gönderilmedi.", "Your parcel has not been shipped yet.", {("shipment", "no")}),
    # short texts
    ("İade?", "Refund?", {("refund", "open")}),
    ("İade yok.", "No refund.", {("refund", "no")}),
    ("İndirim var.", "There is a discount.", {("discount", "yes")}),
    # formal negatives (-mEmEktE, değildir / yoktur), -mEm, verb-final order, comma clauses, rejection wording
    ("İade hakkınız bulunmamaktadır.", "You are not entitled to a refund.", {("refund", "no")}),
    ("Bu ürün için iade yapılmamaktadır.", "Refunds are not offered for this item.", {("refund", "no")}),
    ("İade edilmemektedir.", "It is not refunded.", {("refund", "no")}),
    ("Mazeret sınavı hakkınız bulunmamaktadır.", "You are not entitled to a make-up exam.", {("makeup_exam", "no")}),
    ("Maalesef iade yapamamaktayız.", "Unfortunately we are unable to refund it.", {("refund", "no")}),
    ("İade mümkün değildir.", "A refund is impossible.", {("refund", "no")}),
    ("İade söz konusu değildir.", "A refund is out of the question.", {("refund", "no")}),
    ("İade hakkınız yoktur.", "You have no right to a refund.", {("refund", "no")}),
    ("Devamsızlık affı mümkün değildir.", "Your absence cannot be excused.", {("attendance_excuse", "no")}),
    ("İade, maalesef, yapılamıyor.", "We cannot, unfortunately, refund this order.", {("refund", "no")}),
    ("Ek süre, yönetmelik gereği, verilemez.", "We are not, under the rules, able to extend it.", {("extension", "no")}),
    ("İade, yarın, yapılacak.", "We will, of course, refund you tomorrow.", {("refund", "yes")}),
    ("İade gelecek hafta yapılmayacak.", "The refund will not be made next week.", {("refund", "no")}),
    ("İade gelecek ay yapılamaz.", "We cant refund it next month.", {("refund", "no")}),
    ("İade yerine indirim tanımlayabiliriz.", "Instead of a refund we can offer a discount.",
     {("refund", "no"), ("discount", "yes")}),
    ("İade talebiniz olumsuz sonuçlanmıştır.", "Your refund request has been turned down.",
     {("refund", "no"), ("rejection", "done")}),
    ("Ek süre vermem.", "I won't give you an extension.", {("extension", "no")}),
    ("İade etmem.", "I will not refund it.", {("refund", "no")}),
    ("Notunu değiştirmem.", "I won't change your grade.", {("grade_change", "no")}),
    ("İadeniz işleme alınıyor.", "Your refund is being processed.", {("refund", "yes")}),
]

# Texts in no single language: read with both languages' base words (lang "").
MIXED = [
    ("Refund talebiniz onaylandı.", {("refund", "done"), ("approval", "done")}),
    ("Merhaba, your refund will be processed yarın.", {("refund", "yes")}),
    ("Hi Ayşe, iade edilemiyor maalesef.", {("refund", "no")}),
    ("Şükrü Yılmaz", set()),
    ("Emma Clarke", set()),
    ("Kupa Dünyası", set()),
    ("", set()),
    ("Ok", set()),
    ("12-34567-89012", set()),
]

# Labelled language samples, the tricky ones included: Turkish names in English text, English product names in
# Turkish text, very short greetings, and texts too short or name-only to tell ("").
LANGUAGE_SAMPLES = [
    ("en", "Hi"), ("en", "Thanks!"), ("en", "Kind regards"), ("en", "Thank you so much"),
    ("en", "Hello Şükrü, your order shipped"), ("en", "Hi Gülşen, thanks for your message"),
    ("en", "Where is my order?"), ("en", "Hi, where is my order? Thanks"),
    ("en", "Dear Professor Yılmaz, could you share the slides?"),
    ("en", "The iPhone case I ordered from İstanbul has not arrived."),
    ("en", "Can I get a refund for the Kahve Dünyası mug?"), ("en", "I'm sorry, the parcel was delayed."),
    ("en", "Please cancel order 12-34567-89012"), ("en", "Good morning, is this still available?"),
    ("en", "Yours sincerely,\nAyşe Öztürk"), ("en", "Hi Çağrı, we cannot refund it."),
    ("en", "Your parcel will arrive on Pazartesi."), ("en", "Dear professor, could you share the slides? Thank you"),
    ("tr", "Merhaba"), ("tr", "Teşekkürler"), ("tr", "Hocam"), ("tr", "Selam"), ("tr", "tesekkurler hocam"),
    ("tr", "Merhaba Sarah, siparişiniz kargoda"), ("tr", "Sayın John Smith, siparişiniz yola çıktı."),
    ("tr", "Kargom nerede?"), ("tr", "Kargom nerede? Ürün hâlâ gelmedi."),
    ("tr", "Bluetooth headset siparişim ne zaman gelir?"), ("tr", "iPhone 15 Pro Max kılıfı hâlâ gelmedi."),
    ("tr", "Smart Watch ürünü iade etmek istiyorum."), ("tr", "Amazon'dan aldığım ürün kırık geldi"),
    ("tr", "Hi Hocam, ödevimi geç teslim edebilir miyim?"), ("tr", "Good morning hocam, notum neden düşük?"),
    ("tr", "Merhaba, bu ürün telefonuma uyar mı?"), ("tr", "Kargo ücreti ne kadar?"), ("tr", "Ek süre veremem."),
    ("tr", "Talebiniz reddedildi."), ("tr", "Notumu yükseltir misiniz?"), ("tr", "Bağlantı kesildi"),
    ("", ""), ("", "Ok"), ("", "😀"), ("", "TBA3048812"), ("", "12-34567-89012"), ("", "Emma Clarke"),
    ("", "Şükrü Yılmaz"), ("", "Ayşe Gül Çağlar Öztürk"), ("", "Good news: parcel left today. Tracking: TBA3048812."),
    # 'size' is an English word too; short Turkish complaints still read as Turkish
    ("en", "Re: Wrong size\nHi, wrong size arrived."), ("en", "What size is it?"), ("en", "Size M please"),
    ("en", "Hi Tom,\n\nSorry, wrong size sent. Correct size ships today.\n\nBest"),
    ("tr", "Rengi farklı"), ("tr", "Kırık"), ("tr", "Acil dönüş"), ("tr", "Yanlış ürün"), ("", "Size?"), ("", "Ben"),
]


# ---- 1 ------------------------------------------------------------------------------
def table_checks():
    with open(os.path.join(ROOT, "lexicon.json"), encoding="utf-8") as f:
        shipped = json.load(f)
    assert shipped == lexicon.DEFAULTS, "the built-in defaults must be identical to the shipped lexicon.json"
    table = lexicon.table()
    wanted = {"refund", "replacement", "discount", "free_shipping", "extension", "grade_change", "attendance_excuse",
              "makeup_exam", "approval", "rejection", "shipment"}
    assert wanted <= set(table["concepts"]), wanted - set(table["concepts"])
    for name, entry in table["concepts"].items():
        assert entry["kind"] in lexicon.KINDS and entry["tr"] and entry["en"], name
        assert entry["label"]["tr"] and entry["label"]["en"], name
    for kind in ("months", "weekdays", "numbers", "relative"):
        assert table[kind]["tr"] and table[kind]["en"], kind
    for key in ("negation", "ability_negation", "future", "past", "reported_past", "negators"):
        assert table["morphology"]["tr"][key], key
    print("OK  lexicon.json loads, matches the built-in copy, and maps Turkish and English to the same concept ids")


# ---- 2 ------------------------------------------------------------------------------
def fallback_checks():
    real = lexicon.LEXICON_FILE
    folder = tempfile.mkdtemp()
    expected = lexicon._normalise_table(lexicon.DEFAULTS)
    try:
        lexicon.LEXICON_FILE = os.path.join(folder, "missing.json")
        assert lexicon.table() == expected and lexicon.sentence_claims("İade edildi.") == [("refund", "done")]
        broken = os.path.join(folder, "broken.json")
        with open(broken, "w", encoding="utf-8") as f:
            f.write('{"concepts": {"refund": ')
        lexicon.LEXICON_FILE = broken
        assert lexicon.table() == expected
        partial = os.path.join(folder, "partial.json")
        with open(partial, "w", encoding="utf-8") as f:
            json.dump({"detect": {"tr": {"words": {"yahu": 3, "bozuk": "x"}}, "min_score": "high"},
                       "morphology": {"tr": {"negation": 5}},
                       "concepts": {"refund": {"en": ["refund", "payback"]}, "bogus": "x",
                                    "warranty": {"kind": "promise", "label": {"tr": "garanti"}, "tr": ["garanti"],
                                                 "en": ["warranty"]}},
                       "months": "none"}, f)
        lexicon.LEXICON_FILE = partial
        table = lexicon.table()
        assert table["detect"]["tr"]["words"]["yahu"] == 3 and "bozuk" not in table["detect"]["tr"]["words"]
        assert table["detect"]["min_score"] == lexicon.DEFAULTS["detect"]["min_score"]
        assert table["morphology"]["tr"]["negation"] == lexicon.DEFAULTS["morphology"]["tr"]["negation"]
        assert table["concepts"]["refund"]["en"] == ["refund", "payback"]
        assert table["concepts"]["refund"]["tr"] == lexicon.DEFAULTS["concepts"]["refund"]["tr"], "missing parts are filled"
        assert "bogus" not in table["concepts"] and table["months"] == lexicon.DEFAULTS["months"]
        assert ("warranty", "yes") in lexicon.sentence_claims("Garantiniz uzatılacak.")
        # The guard follows the edited table: a new English refund word is a refund promise.
        problems = tones.guard_problems("We are looking into it.", "We are looking into it. We will payback you.", "en")
        assert any(p.startswith("uydurma söz") for p in problems), problems
    finally:
        lexicon.LEXICON_FILE = real
    assert lexicon.table() == expected and "warranty" not in lexicon.table()["concepts"], "the cache follows the file"
    print("OK  a missing, broken or partial lexicon.json falls back to the built-in table, part by part")


# ---- 3 ------------------------------------------------------------------------------
def token_and_stem_checks():
    assert lexicon.tokens("İADE EDİLEMİYOR, I can’t") == ["iade", "edilemiyor", "ı", "can't"]
    assert lexicon.casefold("İSTANBUL IRMAK") == "istanbul ırmak" and lexicon.fold("Değiştireceğiz") == "degistirecegiz"
    for word, lang, base in (("siparişinizi", "tr", "sipariş"), ("kargoda", "tr", "kargo"), ("talebiniz", "tr", "talep"),
                             ("İndirimler", "", "indirim"), ("ödevlerimizi", "tr", "ödev"),
                             ("kitaplarınızdan", "tr", "kitap"), ("refunded", "en", "refund"),
                             ("replacement", "en", "replace"), ("shipping", "en", "ship"), ("boxes", "en", "box")):
        assert lexicon.stem(word, lang) == base, (word, lexicon.stem(word, lang), base)
    # Verb forms with every vowel-harmony variant; nouns that only look like verbs stay nouns.
    forms = {"neg": "edilemiyor yapılamıyor gönderilemiyor ödenmiyor edilmeyecek yapılmayacak edemez yapamaz "
                    "edilmedi yapılmadı edemedik yapamadık veremem yapamam edemeyiz yapılmamış",
             "future": "edilecek yapılacak edeceğiz yapacağız gönderilecek ödenecek edilecektir yapmaktayız",
             "present": "ediyoruz yapıyoruz gönderiyorum ödüyoruz",
             "aorist": "ederiz yaparız göndeririz edebiliriz yapılabilir",
             "past": "edildi yapıldı gönderildi ödendi ettik yaptık verdim ulaştı onaylandı tamamlandı",
             "reported": "edilmiş yapılmış gönderilmiştir",
             "": "ücreti hizmeti şimdi kendi tamam ödeme iade indirim kararım kargo"}
    for form, words in forms.items():
        for word in words.split():
            assert lexicon.tr_form(lexicon.fold(word)) == form, (word, lexicon.tr_form(lexicon.fold(word)), form)
    print("OK  tokens use Turkish case rules, stems drop suffixes, and verb forms are read with vowel harmony")


# ---- 4 ------------------------------------------------------------------------------
def paired_checks():
    assert len(PAIRS) >= 40, len(PAIRS)
    for tr, en, expected in PAIRS:
        for text, lang in ((tr, "tr"), (en, "en"), (tr, ""), (en, "")):
            got = set(lexicon.sentence_claims(text, lang))
            assert got == expected, (text, lang, got, expected)
        assert all(stance in lexicon.STANCES for _, stance in lexicon.sentence_claims(tr))
    for text, expected in MIXED:
        assert set(lexicon.sentence_claims(text)) == expected, (text, lexicon.sentence_claims(text))
    print(f"OK  {len(PAIRS)} Turkish/English sentence pairs give the same concept and stance; mixed and name-only "
          "texts too")


# ---- 5 ------------------------------------------------------------------------------
def fact_word_checks():
    for kind, tr, en in (("months", "Ekim'de", "October"), ("months", "ŞUBAT", "feb"), ("weekdays", "Cuma'ya", "Friday"),
                         ("weekdays", "salı", "Tuesday"), ("numbers", "iki", "two"), ("numbers", "kırk", "forty"),
                         ("relative", "yarın", "tomorrow"), ("relative", "haftaya", "next week"),
                         ("relative", "bugün", "today")):
        assert lexicon.value(kind, tr) == lexicon.value(kind, en) is not None, (kind, tr, en)
    for tr, en in (("İki gün içinde gelir.", "It arrives within two days."),
                   ("15 Ekim 2026'da kargoda.", "Shipped on October 15, 2026."),
                   ("Cuma günü gönderilecek.", "It will be sent on Friday."),
                   ("Yarın elinizde.", "With you tomorrow."), ("Haftaya teslim.", "Delivered next week.")):
        assert set(tones.fact_map(tr)) == set(tones.fact_map(en)) != set(), (tr, en, tones.fact_map(tr), tones.fact_map(en))
    assert lexicon.value("numbers", "bir") is None and lexicon.value("numbers", "one") is None, "'bir'/'one' are articles"
    print("OK  number, month, weekday and relative-day words have one value in both languages (one source of truth)")


# ---- 6 ------------------------------------------------------------------------------
def language_checks():
    assert len(LANGUAGE_SAMPLES) >= 30
    right = {"tr": 0, "en": 0, "": 0}
    total = {"tr": 0, "en": 0, "": 0}
    wrong = []
    for label, text in LANGUAGE_SAMPLES:
        found, confidence = lexicon.detect_language(text)
        total[label] += 1
        assert 0.0 <= confidence <= 1.0 and (found or confidence == 0.0), (text, confidence)
        if found == label:
            right[label] += 1
        else:
            wrong.append((text, label, found, lexicon.scores(text)))
        assert adapters_mod.detect_language(text) == found, "adapters.detect_language delegates to the lexicon"
    accuracy = sum(right.values()) / len(LANGUAGE_SAMPLES)
    assert accuracy == 1.0, wrong
    print(f"OK  language detection: {sum(right.values())}/{len(LANGUAGE_SAMPLES)} labelled samples right "
          f"(tr {right['tr']}/{total['tr']}, en {right['en']}/{total['en']}, unclear {right['']}/{total['']})")


# ---- 7 ------------------------------------------------------------------------------
def guard_checks():
    def problems(original, candidate, language):
        return tones.guard_problems(original, candidate, language)

    def has(found, start):
        return any(p.startswith(start) for p in found)

    # Every refusal -> promise flip is caught in both languages, whichever form the promise takes.
    for refusal, promise, language in (("İade edilemiyor.", "İade edilecek.", "tr"),
                                       ("İade edilmeyecek.", "İade edildi.", "tr"),
                                       ("Ürününüzü değiştiremiyoruz.", "Ürününüzü değiştireceğiz.", "tr"),
                                       ("We cannot refund it.", "We will refund it.", "en"),
                                       ("No refund will be made.", "We have refunded you.", "en"),
                                       ("Your refund request was denied.", "Your refund request has been approved.", "en")):
        found = problems(refusal, promise, language)
        assert has(found, "uydurma söz") and has(found, "ret kaldırıldı"), (refusal, promise, found)
    # A promise said to be done already, and a promise dropped, are meaning changes too.
    assert has(problems("İade edilecek.", "İade edildi.", "tr"), "söz yapılmış gibi yazıldı")
    assert has(problems("We will refund you.", "We have refunded you.", "en"), "söz yapılmış gibi yazıldı")
    assert has(problems("We will refund you.", "We cannot refund you.", "en"), "söz kaldırıldı")
    assert has(problems("Ücretinizi iade edeceğiz.", "Talebinizi inceliyoruz.", "tr"), "söz kaldırıldı")
    # Decisions by meaning: 'approved' -> 'denied' and a new 'extension granted' are caught in both languages.
    assert has(problems("Talebiniz kabul edildi.", "Talebiniz reddedildi.", "tr"), "karar değişti")
    assert has(problems("Your request has been accepted.", "Your request has been rejected.", "en"), "karar değişti")
    assert has(problems("Talebinizi aldım.", "Size ek süre vereceğim.", "tr"), "uydurma karar")
    assert has(problems("I have received your email.", "I will give you an extension.", "en"), "uydurma karar")
    # The same meaning in other words passes.
    for original, candidate, language in (
            ("Ücretinizi iade edeceğiz.", "Ücretiniz tarafımızca iade edilecek.", "tr"),
            ("We will refund you.", "We'll refund you.", "en"),
            ("Maalesef iade edilemiyor.", "Üzgünüm, iade yapılamıyor.", "tr"),
            ("Unfortunately we cannot refund it.", "I'm afraid we are unable to refund it.", "en"),
            ("Your request has been accepted.", "I am glad to say that your request has been accepted.", "en"),
            ("Ek süre talebiniz değerlendirilecek.", "Ek süre talebinizi değerlendireceğim.", "tr")):
        assert problems(original, candidate, language) == [], (original, candidate, problems(original, candidate, language))
    # One implementation: the old regex tables are gone from tones.py and adapters.py.
    for module, names in ((tones, ("PROMISES", "REFUSAL", "OPEN", "MONTHS", "WEEKDAYS", "NUMBER_WORDS", "RELATIVE")),
                          (adapters_mod, ("TURKISH_WORDS", "ENGLISH_WORDS", "TURKISH_LETTERS"))):
        for name in names:
            assert not hasattr(module, name), f"{module.__name__}.{name} duplicates lexicon.json"
    print("OK  the tone guard compares concept stances: refusal/promise flips, done-claims and decisions in both languages")


# ---- 8 ------------------------------------------------------------------------------
def property_checks():
    rng = random.Random(407)
    pools = ["abcçdefgğhıijklmnoöprsştuüvyzABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ '’.,;:?!-\n0123456789",
             "̧̇̈ﬁẞİıÅ😀👍🏽​ \t«»“”"]
    for i in range(1500):
        if i % 3 == 0:
            text = "".join(chr(rng.randint(0, 0x10FFFF)) for _ in range(rng.randint(0, 40)))
        else:
            pool = pools[0] + (pools[1] if i % 2 else "")
            text = "".join(rng.choice(pool) for _ in range(rng.randint(0, 80)))
        words = lexicon.tokens(text)
        assert isinstance(words, list) and all(isinstance(w, str) and w for w in words)
        for word in words[:5] + [text]:
            for lang in ("tr", "en", ""):
                assert isinstance(lexicon.stem(word, lang), str)
        found, confidence = lexicon.detect_language(text)
        assert found in ("tr", "en", "") and 0.0 <= confidence <= 1.0
        for name, stance in lexicon.sentence_claims(text):
            assert name in lexicon.table()["concepts"] and stance in lexicon.STANCES
        lexicon.value("months", text)
    print("OK  tokens, stem, detect_language and sentence_claims never crash on 1500 random Unicode texts")


# ---- 9 ------------------------------------------------------------------------------
def wording_checks():
    def problems(original, candidate, language):
        return tones.guard_problems(original, candidate, language)

    for word in "bulunmamaktadır yapılmamaktadır edilmemektedir yapamamaktayız yapılamamaktadır".split():
        assert lexicon.tr_form(lexicon.fold(word)) == "neg", word
    # A refusal rewritten as a promise is caught, whichever wording the refusal used.
    for refusal, promise, language in (
            ("Merhaba. İade hakkınız bulunmamaktadır. İyi günler.", "Merhaba. İadeniz yapılacaktır. İyi günler.", "tr"),
            ("İade söz konusu değildir.", "İadeniz hemen yapılacak.", "tr"),
            ("İade hakkınız yoktur.", "İade hakkınız vardır, iade edeceğiz.", "tr"),
            ("İade gelecek hafta yapılmayacak.", "İade gelecek hafta yapılacak.", "tr"),
            ("İade talebiniz olumsuz sonuçlanmıştır.", "İadeniz yapılmıştır.", "tr"),
            ("We cannot, unfortunately, refund this order.", "We will, of course, refund this order.", "en"),
            ("We cant refund this order.", "We can refund this order.", "en"),
            ("Instead of a refund we can offer a discount.", "We can offer a refund and a discount.", "en")):
        found = problems(refusal, promise, language)
        assert any(p.startswith("ret kaldırıldı") for p in found), (refusal, promise, found)
    for refusal, granted in (("Mazeret sınavı hakkınız bulunmamaktadır.", "Mazeret sınavına girebilirsiniz."),
                             ("Devamsızlık affı mümkün değildir.", "Devamsızlık affı yapılacaktır."),
                             ("Ek süre, yönetmelik gereği, verilemez.", "Ek süre, yönetmelik gereği, verilecektir."),
                             ("Ek süre vermem.", "Ek süre veririm.")):
        found = problems(refusal, granted, "tr")
        assert any(p.startswith("karar değişti") for p in found), (refusal, granted, found)
    assert set(lexicon.sentence_claims("We would refund you, but we can't.")) == {("refund", "no")}
    assert set(lexicon.sentence_claims("Your extension request has been turned down.")) == \
        {("extension", "no"), ("rejection", "done")}
    # Faithful restyles pass: the same refusal or the same ongoing promise in other words.
    for original, candidate, language in (("İade yapamıyoruz.", "Maalesef iade yapamamaktayız.", "tr"),
                                          ("A refund is not possible.", "I'm afraid a refund is impossible.", "en"),
                                          ("We are processing your refund.", "Your refund is being processed.", "en"),
                                          ("We'll send a replacement today.", "A replacement is being sent today.", "en")):
        assert problems(original, candidate, language) == [], (original, candidate, problems(original, candidate, language))
    # The wider reach does not misread neighbours: own verbs, interjections, coordination and nouns stay as they were.
    for text, expected in (("Kargo ücretsiz, iade yapılamıyor.",
                            {("shipment", "yes"), ("free_shipping", "yes"), ("refund", "no")}),
                           ("No worries, we will refund you.", {("refund", "yes")}),
                           ("If not, we will refund you.", {("refund", "yes")}),
                           ("We will refund you, but not today.", {("refund", "yes")}),
                           ("İade ve değişim yapılamıyor.", {("refund", "no"), ("replacement", "no")}),
                           ("İade yapılacak ve hiçbir ücret ödemeyeceksiniz.", {("refund", "yes")}),
                           ("İade edilecek tutar yarın hesabınıza geçecek.", {("refund", "yes")}),
                           ("İade yapılamayacağını bildirmek isteriz.", {("refund", "no")}),
                           ("İadeniz yerine ulaştı.", {("refund", "done")}),
                           ("Ek süre vermem gerekirse veririm.", {("extension", "yes")}),
                           ("Your order is being refunded.", {("refund", "yes")})):
        assert set(lexicon.sentence_claims(text)) == expected, (text, lexicon.sentence_claims(text))
    # An English draft about a wrong size stays English, so the rewrite is not wrapped in Turkish.
    assert tones.text_language("Hi Tom,\n\nSorry, wrong size sent. Correct size ships today.\n\nBest") == "en"
    print("OK  formal negatives, negators with endings, comma clauses, verb-final order, contractions and "
          "'instead of' are read as refusals; faithful restyles pass")


def main():
    table_checks()
    fallback_checks()
    token_and_stem_checks()
    paired_checks()
    fact_word_checks()
    language_checks()
    guard_checks()
    property_checks()
    wording_checks()
    print("ALL LEXICON TESTS PASSED")


if __name__ == "__main__":
    main()
