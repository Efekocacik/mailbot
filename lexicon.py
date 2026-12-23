"""Shared Turkish/English base-word lexicon: language detection, stems and the stance of a sentence.

The table lives in lexicon.json (local, editable). Decisions are made on base words and their forms, never on raw
keyword counts: "iade edilemiyor", "iade edilecek", "iade edildi" and "we cannot refund", "we will refund",
"we have refunded" all name the same concept (refund) with a different stance (no / yes / done).
"""
import copy
import json
import os
import re
import threading
import unicodedata

LEXICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lexicon.json")
LANGUAGES = ("tr", "en")
STANCES = ("yes", "no", "open", "done")
KINDS = ("promise", "decision", "verdict", "info")

# Built-in copy of lexicon.json, used when the file is missing or broken; a test keeps the two identical.
DEFAULTS = {'_note': 'Türkçe/İngilizce kök sözlüğü: yerel, düzenlenebilir veri. Dil tespiti, söz/karar duruşu (yes: söz '
                     'veriliyor, done: yapıldı, no: reddediliyor, open: soruluyor veya inceleniyor) ve tarih/sayı sözcükleri '
                     'buradan okunur. Türkçe ekler büyük harfli ses birimleriyle yazılır: E = e/a, I = ı/i/u/ü, D = d/t, K = '
                     'k/ğ, C = c/ç; karşılaştırma Türkçe harfler sadeleştirilerek yapılır. Kavram kalıplarında boşluk sözcük '
                     "ayırır, '|' seçenektir, '~2' araya en fazla iki sözcük girebilir demektir; Türkçe kökler ön ek olarak "
                     "eşleşir (sert ünsüz yumuşaması dahil), İngilizce sözcükler tam eşleşir, '*' ile biten ön ektir ve "
                     "'lemmas' içindeki bir ad o sözcüğün bütün biçimleridir.",
            'detect': {'min_score': 1.0,
                       'letter_weight': 0.4,
                       'letter_cap': 0.8,
                       'suffix_cap': 2.0,
                       'tr': {'words': {'ve': 2,
                                        'bir': 1,
                                        'bu': 1.5,
                                        'şu': 1,
                                        'için': 2,
                                        'ile': 1.5,
                                        'değil': 2,
                                        'mı': 1.5,
                                        'mi': 1.5,
                                        'mu': 1.5,
                                        'mü': 1.5,
                                        'çok': 1.5,
                                        'ama': 1.5,
                                        'fakat': 1.5,
                                        'ancak': 1.5,
                                        'gibi': 1.5,
                                        'da': 1,
                                        'de': 1,
                                        'ki': 1,
                                        'ne': 1,
                                        'var': 1,
                                        'yok': 1.5,
                                        'daha': 1,
                                        'kadar': 1,
                                        'sonra': 1,
                                        'önce': 1,
                                        'olarak': 1.5,
                                        'bize': 1.5,
                                        'siz': 1,
                                        'biz': 1,
                                        'sizin': 1,
                                        'bizim': 1,
                                        'nasıl': 1.5,
                                        'neden': 1,
                                        'nerede': 1.5,
                                        'zaman': 1,
                                        'hâlâ': 1,
                                        'hala': 1,
                                        'henüz': 1.5,
                                        'evet': 1.5,
                                        'hayır': 1.5,
                                        'tamam': 1.5,
                                        'maalesef': 2,
                                        'lütfen': 2,
                                        'merhaba': 2,
                                        'selam': 1.5,
                                        'selamlar': 1.5,
                                        'hocam': 2,
                                        'sayın': 2,
                                        'teşekkürler': 2,
                                        'teşekkür': 2,
                                        'rica': 1.5,
                                        'ederim': 1.5,
                                        'ederiz': 1.5,
                                        'iyi': 1,
                                        'günler': 1,
                                        'saygılarımla': 2,
                                        'sevgiler': 1.5,
                                        'kolay': 1,
                                        'gelsin': 1,
                                        'çalışmalar': 1,
                                        'sevgilerimle': 2,
                                        'saygılarımızla': 2,
                                        'görüşmek': 1.5,
                                        'üzere': 1.5,
                                        'hoşça': 1.5,
                                        'kalın': 1,
                                        'esenlikler': 1.5},
                              'stems': {'sipariş': 1,
                                        'kargo': 1,
                                        'ürün': 1,
                                        'iade': 1,
                                        'teslim': 1,
                                        'değiş': 1,
                                        'gönder': 1,
                                        'ödeme': 1,
                                        'fatura': 1,
                                        'takip': 1,
                                        'müşteri': 1,
                                        'mağaza': 1,
                                        'hoca': 1,
                                        'ders': 1,
                                        'sınav': 1,
                                        'ödev': 1,
                                        'öğrenci': 1,
                                        'devamsız': 1,
                                        'talep': 1,
                                        'yardım': 1,
                                        'teşekkür': 1,
                                        'indirim': 1,
                                        'ücret': 1,
                                        'süre': 1,
                                        'değerlendir': 1,
                                        'incele': 1,
                                        'inceli': 1,
                                        'kırık': 1,
                                        'bozuk': 1,
                                        'hasar': 1,
                                        'eksik': 1,
                                        'yanlış': 1,
                                        'farklı': 1,
                                        'acil': 1,
                                        'dönüş': 1},
                              'ascii_exceptions': ['sure', 'once', 'dege'],
                              'suffixes': {'InIz': 0.6,
                                           'InIzI': 0.6,
                                           'InIzE': 0.6,
                                           'InIzdEn': 0.6,
                                           'ImIz': 0.6,
                                           'ImIzI': 0.6,
                                           'sInIz': 0.6,
                                           'Iyor': 0.6,
                                           'IyorIz': 0.6,
                                           'IyorIm': 0.6,
                                           'EcEK': 0.6,
                                           'EcEğIz': 0.6,
                                           'EcEğIm': 0.6,
                                           'mIş': 0.6,
                                           'mIştIr': 0.6,
                                           'lErI': 0.6,
                                           'lErIn': 0.6,
                                           'DIğI': 0.6,
                                           'DIK': 0.6,
                                           'mEdI': 0.6,
                                           'mEK': 0.6,
                                           'mEsI': 0.6},
                              'verb_forms': 0.6},
                       'en': {'words': {'the': 2,
                                        'and': 1.5,
                                        'is': 1.5,
                                        'are': 1.5,
                                        'was': 1,
                                        'were': 1,
                                        'be': 1,
                                        'been': 1,
                                        'to': 1.5,
                                        'of': 1.5,
                                        'for': 1,
                                        'in': 1,
                                        'on': 1,
                                        'at': 1,
                                        'it': 1,
                                        'its': 1,
                                        "it's": 1,
                                        'this': 1,
                                        'that': 1,
                                        'with': 1,
                                        'you': 1.5,
                                        'your': 1.5,
                                        'we': 1,
                                        'our': 1,
                                        'i': 1,
                                        "i'm": 1,
                                        "i've": 1,
                                        "i'll": 1,
                                        'my': 1,
                                        'me': 1,
                                        'not': 1,
                                        'have': 1,
                                        'has': 1,
                                        'will': 1,
                                        'would': 1,
                                        'can': 1,
                                        'could': 1,
                                        'should': 1,
                                        'do': 1,
                                        'does': 1,
                                        'did': 1,
                                        "don't": 1,
                                        "can't": 1,
                                        'please': 1.5,
                                        'thanks': 1.5,
                                        'thank': 1.5,
                                        'hi': 1,
                                        'hello': 1.5,
                                        'dear': 1.5,
                                        'where': 1,
                                        'what': 1,
                                        'when': 1,
                                        'how': 1,
                                        'why': 1,
                                        'regards': 1.5,
                                        'sincerely': 1.5,
                                        'order': 1,
                                        'item': 1,
                                        'still': 1,
                                        'yet': 1,
                                        'just': 1,
                                        'about': 1,
                                        'from': 1,
                                        'if': 1,
                                        'but': 1,
                                        'or': 1,
                                        'an': 1,
                                        'a': 1,
                                        'as': 1,
                                        'so': 1,
                                        'there': 1,
                                        'they': 1,
                                        'all': 1,
                                        'any': 1,
                                        'once': 1,
                                        'yours': 1,
                                        'cheers': 1,
                                        'best': 1,
                                        'wishes': 1},
                              'stems': {},
                              'ascii_exceptions': [],
                              'suffixes': {'ing': 0.4,
                                           'tion': 0.4,
                                           'ly': 0.4,
                                           'ness': 0.4,
                                           'ed': 0.4,
                                           "'s": 0.4,
                                           "n't": 0.6,
                                           "'ll": 0.6,
                                           "'ve": 0.6,
                                           "'re": 0.6,
                                           "'m": 0.6}}},
            'morphology': {'tr': {'negation': ['mIyor',
                                               'mEyEcEK',
                                               'mEz',
                                               'mEdI',
                                               'mEmIş',
                                               'mEyIz',
                                               'mEyIn',
                                               'mEyIm',
                                               'mEmEktE'],
                                  'ability_negation': ['EmIyor', 'EmEyEcEK', 'EmEz', 'EmEdI', 'EmEm', 'EmEyIz', 'EmEmEktE'],
                                  'negation_final': ['mEm'],
                                  'future': ['EcEK', 'mEktE'],
                                  'present': ['Iyor'],
                                  'aorist': ['Er', 'Ir'],
                                  'ability': ['EbIlIr'],
                                  'person': ['Iz', 'sInIz', 'sIn'],
                                  'past': ['DI'],
                                  'past_tail': ['m', 'n', 'K', 'nIz', 'lEr'],
                                  'reported_past': ['mIş'],
                                  'reported_tail': ['DIr', 'Iz', 'Im', 'sInIz', 'lEr'],
                                  'negators': ['değil', 'yok', 'hayır', 'olanaksız', 'imkânsız', 'dışındadır'],
                                  'negator_tail': ['DIr', 'DI', 'Iz', 'Im', 'sIn', 'sInIz', 'lEr', 'mIş', 'mIştIr', 'DIrlEr'],
                                  'coordinators': ['ve', 'veya', 'yahut', 'ya', 'hem', 'ile'],
                                  'negating_after': ['yerine'],
                                  'soft_negators': ['maalesef'],
                                  'question': ['mı',
                                               'mi',
                                               'mu',
                                               'mü',
                                               'mısınız',
                                               'misiniz',
                                               'musunuz',
                                               'müsünüz',
                                               'mıdır',
                                               'midir',
                                               'mudur',
                                               'müdür'],
                                  'open': ['incele',
                                           'değerlendir',
                                           'kontrol',
                                           'araştır',
                                           'olup olmadığ',
                                           'olup olmayacağ',
                                           'olabil'],
                                  'request': ['talep', 'istek', 'başvuru', 'itiraz'],
                                  'sentence_open': ['eğer'],
                                  'clause_breaks': ['ama', 'fakat', 'ancak', 'çünkü', 'oysa'],
                                  'not_verbs': ['şimdi',
                                                'kendi',
                                                'hadi',
                                                'yedi',
                                                'kredi',
                                                'tamam',
                                                'tamamen',
                                                'ödeme',
                                                'ödemesi',
                                                'ödemeyi',
                                                'ödemeniz',
                                                'ödemenizi',
                                                'ödemem'],
                                  'stem_suffixes': ['lErImIz',
                                                    'lErInIz',
                                                    'lErI',
                                                    'lErE',
                                                    'lErDE',
                                                    'lEr',
                                                    'ImIzI',
                                                    'InIzI',
                                                    'InIzE',
                                                    'InIzDEn',
                                                    'ImIz',
                                                    'InIz',
                                                    'nIz',
                                                    'mIz',
                                                    'DIr',
                                                    'DEn',
                                                    'nIn',
                                                    'yI',
                                                    'yE',
                                                    'DE',
                                                    'In',
                                                    'Im',
                                                    'sI',
                                                    'nI',
                                                    'nE',
                                                    'I',
                                                    'E']},
                           'en': {'negators': ['not',
                                               'no',
                                               'never',
                                               'cannot',
                                               "can't",
                                               "won't",
                                               'unable',
                                               'ineligible',
                                               'nor',
                                               "n't",
                                               'cant',
                                               'wont',
                                               'dont',
                                               'didnt',
                                               'doesnt',
                                               'isnt',
                                               'arent',
                                               'wasnt',
                                               'werent',
                                               'couldnt',
                                               'wouldnt',
                                               'shouldnt',
                                               'havent',
                                               'hasnt',
                                               'impossible'],
                                  'negating_before': ['instead of', 'rather than', 'in place of', 'in lieu of'],
                                  'negating_after': ['out of the question', 'off the table'],
                                  'ellipsis': ['i',
                                               'we',
                                               'you',
                                               'they',
                                               'he',
                                               'she',
                                               'it',
                                               "i'm",
                                               "we're",
                                               "it's",
                                               "that's",
                                               'can',
                                               'could',
                                               'will',
                                               'would',
                                               'do',
                                               'does',
                                               'did',
                                               'is',
                                               'are',
                                               'am',
                                               'was',
                                               'were',
                                               'be',
                                               'able',
                                               'to',
                                               'so',
                                               'really',
                                               'sadly',
                                               'unfortunately',
                                               'afraid',
                                               'just',
                                               'still',
                                               'anymore',
                                               'now',
                                               'though'],
                                  'progressive': ['being'],
                                  'soft_negators': ['unfortunately', 'regrettably'],
                                  'future': ['will', "'ll", 'shall', 'going to', 'should', 'would'],
                                  'done': ['have', 'has', 'had', "'ve", 'was', 'were', 'been'],
                                  'past_verbs': ['issued',
                                                 'processed',
                                                 'sent',
                                                 'made',
                                                 'given',
                                                 'paid',
                                                 'completed',
                                                 'credited',
                                                 'arranged',
                                                 'done',
                                                 'applied',
                                                 'started',
                                                 'initiated',
                                                 'posted',
                                                 'returned'],
                                  'open': ['review*',
                                           'look* into',
                                           'check*',
                                           'consider*',
                                           'assess*',
                                           'investigat*',
                                           'eligib*',
                                           'may',
                                           'might',
                                           'possibl*'],
                                  'request': ['request*', 'claim*', 'application*', 'appeal*'],
                                  'sentence_open': ['if', 'whether', 'unless'],
                                  'clause_breaks': ['but',
                                                    'however',
                                                    'because',
                                                    'as',
                                                    'since',
                                                    'although',
                                                    'though',
                                                    'once',
                                                    'when',
                                                    'while',
                                                    'until',
                                                    'unless',
                                                    'if',
                                                    'whether',
                                                    'which',
                                                    'that',
                                                    'who'],
                                  'lemmas': {'refund': ['refund', 'refunds', 'refunded', 'refunding'],
                                             'reimburse': ['reimburse',
                                                           'reimburses',
                                                           'reimbursed',
                                                           'reimbursing',
                                                           'reimbursement'],
                                             'replace': ['replace',
                                                         'replaces',
                                                         'replaced',
                                                         'replacing',
                                                         'replacement',
                                                         'replacements'],
                                             'exchange': ['exchange', 'exchanges', 'exchanged', 'exchanging'],
                                             'grant': ['grant', 'grants', 'granted', 'granting'],
                                             'deny': ['deny', 'denies', 'denied', 'denying', 'denial'],
                                             'approve': ['approve', 'approves', 'approved', 'approving', 'approval'],
                                             'accept': ['accept', 'accepts', 'accepted', 'accepting'],
                                             'reject': ['reject', 'rejects', 'rejected', 'rejecting', 'rejection'],
                                             'decline': ['decline', 'declines', 'declined', 'declining'],
                                             'refuse': ['refuse', 'refuses', 'refused', 'refusing'],
                                             'extend': ['extend',
                                                        'extends',
                                                        'extended',
                                                        'extending',
                                                        'extension',
                                                        'extensions'],
                                             'ship': ['ship', 'ships', 'shipped', 'shipping', 'shipment', 'shipments'],
                                             'dispatch': ['dispatch', 'dispatches', 'dispatched', 'dispatching'],
                                             'deliver': ['deliver', 'delivers', 'delivered', 'delivering', 'delivery'],
                                             'change': ['change', 'changes', 'changed', 'changing'],
                                             'raise': ['raise', 'raises', 'raised', 'raising'],
                                             'excuse': ['excuse', 'excuses', 'excused', 'excusing'],
                                             'waive': ['waive', 'waives', 'waived', 'waiving'],
                                             'cover': ['cover', 'covers', 'covered', 'covering']},
                                  'irregular_past': ['sent',
                                                     'made',
                                                     'given',
                                                     'paid',
                                                     'done',
                                                     'gone',
                                                     'got',
                                                     'gave',
                                                     'took',
                                                     'taken']}},
            'concepts': {'refund': {'kind': 'promise',
                                    'label': {'tr': 'iade sözü', 'en': 'refund'},
                                    'tr': ['iade', 'geri öde', 'geri yatır', 'para|ücret|bedel|tutar ~2 geri'],
                                    'en': ['refund', 'reimburse', 'money back']},
                         'replacement': {'kind': 'promise',
                                         'label': {'tr': 'değişim sözü', 'en': 'replacement'},
                                         'tr': ['değişim',
                                                'ürün ~2 değiştir',
                                                'yenisi',
                                                'yeni ~1 ürün ~2 gönder|yolla',
                                                'yeni ~1 bir ~1 ürün ~2 gönder|yolla'],
                                         'en': ['replace', 'exchange', 'send ~2 new|another ~1 one|item|unit']},
                         'discount': {'kind': 'promise',
                                      'label': {'tr': 'indirim', 'en': 'discount'},
                                      'tr': ['indirim', 'kupon', 'hediye ~1 çek'],
                                      'en': ['discount*', 'voucher*', 'coupon*', 'gift card*', 'store credit']},
                         'free_shipping': {'kind': 'promise',
                                           'label': {'tr': 'ücret üstlenme', 'en': 'free of charge'},
                                           'tr': ['ücretsiz',
                                                  'bedava',
                                                  'kargo|gönderim|iade ~1 ücret|bedel|masraf ~3 karşıla',
                                                  'biz karşıla'],
                                           'en': ['free of charge',
                                                  'on us',
                                                  'at no ~1 cost|charge',
                                                  'for free',
                                                  'free return*|shipping|postage|delivery',
                                                  'cover ~2 cost|costs|postage|shipping|return|returns',
                                                  'pay ~2 postage|shipping']},
                         'extension': {'kind': 'decision',
                                       'label': {'tr': 'ek süre', 'en': 'extension'},
                                       'tr': ['ek süre', 'ek zaman', 'süre ~2 uzat', 'teslim ~2 ertele|uzat'],
                                       'en': ['extend', 'more|extra|additional time', 'deadline ~3 mov*|push*']},
                         'grade_change': {'kind': 'decision',
                                          'label': {'tr': 'not değişikliği', 'en': 'grade change'},
                                          'tr': ['not|notu|notum|notun|notla|harf ~2 değiş|yükselt|düzelt|artır|güncelle'],
                                          'en': ['grade|grades ~3 change|raise|revis*|updat*|amend*',
                                                 'change|raise|revis*|updat*|amend* ~2 grade|grades']},
                         'attendance_excuse': {'kind': 'decision',
                                               'label': {'tr': 'devamsızlık affı', 'en': 'attendance excuse'},
                                               'tr': ['devamsızl', 'yoklama'],
                                               'en': ['absence*', 'absent', 'attendance']},
                         'makeup_exam': {'kind': 'decision',
                                         'label': {'tr': 'mazeret sınavı', 'en': 'make-up exam'},
                                         'tr': ['mazeret ~1 sınav', 'telafi ~1 sınav', 'bütünleme'],
                                         'en': ['make up ~1 exam*|test*|quiz*|midterm*|final*',
                                                'makeup ~1 exam*|test*|quiz*|midterm*|final*',
                                                'resit*',
                                                'retake*']},
                         'approval': {'kind': 'verdict',
                                      'label': {'tr': 'onay', 'en': 'approval'},
                                      'tr': ['onayla', 'kabul ~1 ed|et|edil|olun', 'uygun ~1 gör|bul', 'izin ~1 ver'],
                                      'en': ['approve', 'accept', 'grant']},
                         'rejection': {'kind': 'verdict',
                                       'label': {'tr': 'ret', 'en': 'rejection'},
                                       'tr': ['redd', 'geri ~1 çevir', 'olumsuz ~1 sonuçlan|değerlendir|yanıtla'],
                                       'en': ['deny', 'reject', 'decline', 'refuse', 'turn* ~2 down']},
                         'shipment': {'kind': 'info',
                                      'label': {'tr': 'kargo', 'en': 'shipment'},
                                      'tr': ['kargo', 'gönderi', 'sevk', 'yola ~1 çık'],
                                      'en': ['ship', 'dispatch', 'deliver', 'parcel*', 'package*', 'on its|the way']}},
            'months': {'tr': {'ocak': 1,
                              'şubat': 2,
                              'mart': 3,
                              'nisan': 4,
                              'mayıs': 5,
                              'haziran': 6,
                              'temmuz': 7,
                              'ağustos': 8,
                              'eylül': 9,
                              'ekim': 10,
                              'kasım': 11,
                              'aralık': 12},
                       'en': {'january': 1,
                              'february': 2,
                              'march': 3,
                              'april': 4,
                              'may': 5,
                              'june': 6,
                              'july': 7,
                              'august': 8,
                              'september': 9,
                              'october': 10,
                              'november': 11,
                              'december': 12,
                              'jan': 1,
                              'feb': 2,
                              'mar': 3,
                              'apr': 4,
                              'jun': 6,
                              'jul': 7,
                              'aug': 8,
                              'sep': 9,
                              'oct': 10,
                              'nov': 11,
                              'dec': 12,
                              'sept': 9}},
            'weekdays': {'tr': {'pazartesi': 1,
                                'salı': 2,
                                'çarşamba': 3,
                                'perşembe': 4,
                                'cuma': 5,
                                'cumartesi': 6,
                                'pazar': 7},
                         'en': {'monday': 1,
                                'tuesday': 2,
                                'wednesday': 3,
                                'thursday': 4,
                                'friday': 5,
                                'saturday': 6,
                                'sunday': 7}},
            'numbers': {'_note': "'bir' / 'one' / 'on' yoktur: sayıdan çok tanımlık veya edat olarak geçerler. Sıra sayıları (üçüncü, third) da bilgi sayılır; 'birinci/first/second' gündelik dilde çok geçtiği için yoktur.",
                        'tr': {'iki': 2,
                               'üç': 3,
                               'dört': 4,
                               'beş': 5,
                               'altı': 6,
                               'yedi': 7,
                               'sekiz': 8,
                               'dokuz': 9,
                               'yirmi': 20,
                               'otuz': 30,
                               'kırk': 40,
                               'elli': 50,
                               'ikinci': 2,
                               'üçüncü': 3,
                               'dördüncü': 4,
                               'beşinci': 5,
                               'altıncı': 6,
                               'yedinci': 7,
                               'sekizinci': 8,
                               'dokuzuncu': 9,
                               'onuncu': 10},
                        'en': {'two': 2,
                               'three': 3,
                               'four': 4,
                               'five': 5,
                               'six': 6,
                               'seven': 7,
                               'eight': 8,
                               'nine': 9,
                               'ten': 10,
                               'eleven': 11,
                               'twelve': 12,
                               'thirteen': 13,
                               'fourteen': 14,
                               'fifteen': 15,
                               'sixteen': 16,
                               'seventeen': 17,
                               'eighteen': 18,
                               'nineteen': 19,
                               'twenty': 20,
                               'thirty': 30,
                               'forty': 40,
                               'fifty': 50,
                               'third': 3,
                               'fourth': 4,
                               'fifth': 5,
                               'sixth': 6,
                               'seventh': 7,
                               'eighth': 8,
                               'ninth': 9,
                               'tenth': 10}},
            'relative': {'tr': {'bugün': '0',
                                'yarın': '1',
                                'dün': '-1',
                                'gelecek hafta': 'w1',
                                'haftaya': 'w1',
                                'bu hafta': 'w0'},
                         'en': {'today': '0',
                                'tonight': '0n',
                                'tomorrow': '1',
                                'yesterday': '-1',
                                'next week': 'w1',
                                'this week': 'w0'}}}

_cache = {"key": None, "lex": None}
_lock = threading.Lock()


# ---- text helpers ------------------------------------------------------------------
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})
_ASCII = str.maketrans("ıİşŞğĞüÜöÖçÇâÂîÎûÛ", "iissgguuooccaaiiuu")
WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
TURKISH_LETTERS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")


def casefold(text):
    """Turkish lower case: 'İ' -> 'i', 'I' -> 'ı'; curly apostrophes become "'"."""
    text = unicodedata.normalize("NFC", str(text or "")).translate(_APOSTROPHES)
    return text.replace("İ", "i").replace("I", "ı").lower()


def fold(text):
    """casefold, then plain letters: 'Değiştireceğiz' and 'degistirecegiz' compare equal."""
    text = casefold(text).translate(_ASCII)
    if text.isascii():
        return text
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def tokens(text):
    """The words of text, Turkish-casefolded, apostrophes kept inside a word ("can't", "ekim'de")."""
    return WORD.findall(casefold(text))


# Archiphonemes in lexicon.json: E = e/a, I = ı/i/u/ü, D = d/t, K = k/ğ, C = c/ç (compared on folded text).
_ARCHI = {"E": "[ea]", "I": "[iu]", "D": "[dt]", "K": "[kg]", "C": "c"}


def _suffix_re(suffix):
    """A regex for one suffix written with archiphonemes ("mIyor" -> "m[iu]yor")."""
    out = []
    for ch in str(suffix):
        out.append(_ARCHI[ch] if ch in _ARCHI else re.escape(fold(ch)))
    return "".join(out)


def _alts(items):
    items = [i for i in items if i]
    return "|".join(sorted(items, key=len, reverse=True)) or r"(?!)"


# ---- loading -----------------------------------------------------------------------
def _same_type(default, value):
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def _clean_list(value):
    return [str(x) for x in value if isinstance(x, (str, int, float)) and not isinstance(x, bool) and str(x).strip()]


def _merge(default, value):
    """default with value's parts laid over it, where they have the right type. A dict whose default values all share
    one type (a word table, a lemma table) also takes new keys of that type."""
    if isinstance(default, dict):
        if not isinstance(value, dict):
            return copy.deepcopy(default)
        out = copy.deepcopy(default)
        number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
        kinds = {float if number(v) else type(v) for v in default.values()}
        open_table = len(kinds) == 1 and dict not in kinds
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                continue
            if key in default:
                out[key] = _merge(default[key], item)
            elif open_table and any(_same_type(v, item) for v in default.values()):
                sample = next(iter(default.values()))
                out[key] = _clean_list(item) if isinstance(item, list) else item if not isinstance(sample, str) \
                    else str(item)
        return out
    if isinstance(default, list):
        return _clean_list(value) if isinstance(value, list) else list(default)
    return value if _same_type(default, value) else default


def _normalise_concepts(base, data):
    concepts = data.get("concepts") if isinstance(data, dict) else None
    if not isinstance(concepts, dict):
        return
    for key, entry in concepts.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(entry, dict):
            continue
        fallback = base["concepts"].get(key) or {"kind": "info", "label": {"tr": key, "en": key}, "tr": [], "en": []}
        merged = _merge(fallback, entry)
        if merged.get("kind") not in KINDS:
            merged["kind"] = fallback["kind"]
        base["concepts"][key] = merged


def _normalise_table(data):
    """A complete table from whatever the file holds: bad or missing parts take the built-in values."""
    if not isinstance(data, dict):
        return copy.deepcopy(DEFAULTS)
    base = _merge(DEFAULTS, {k: v for k, v in data.items() if k != "concepts"})
    _normalise_concepts(base, data)
    return base


class Lexicon:
    """lexicon.json compiled: word tables, suffix regexes and concept patterns."""

    def __init__(self, table):
        self.table = table
        detect, morph = table["detect"], table["morphology"]
        self.min_score = float(detect["min_score"])
        self.letter_weight, self.letter_cap = float(detect["letter_weight"]), float(detect["letter_cap"])
        self.suffix_cap = float(detect["suffix_cap"])
        en_words = {casefold(w).replace("ı", "i"): float(v) for w, v in detect["en"]["words"].items()}
        self.words = {"tr": {casefold(w): float(v) for w, v in detect["tr"]["words"].items()}, "en": en_words}
        # Turkish typed without its letters ("tesekkurler") still counts, unless the plain form is an English word.
        blocked = set(en_words) | {fold(w) for w in detect["tr"]["ascii_exceptions"]}
        self.tr_ascii = {fold(w): v for w, v in self.words["tr"].items()
                         if fold(w) != w and len(fold(w)) >= 4 and fold(w) not in blocked}
        self.stems = {lang: {casefold(s): float(v) for s, v in detect[lang]["stems"].items()} for lang in LANGUAGES}
        self.tr_stem_prefixes = [(variant, v) for s, v in self.stems["tr"].items() for variant in _tr_variants([s])]
        self.tr_stem_prefixes += [(variant, v) for s, v in self.stems["tr"].items() if len(fold(s)) >= 4
                                  and fold(s) not in blocked for variant in _tr_variants([fold(s)])]
        self.verb_weight = float(detect["tr"]["verb_forms"])
        self.tr_suffix = [(re.compile(rf"^\w{{2,}}(?:{_suffix_re(s)})$"), float(v))
                          for s, v in detect["tr"]["suffixes"].items()]
        self.en_suffix = [(fold(s), float(v)) for s, v in detect["en"]["suffixes"].items()]

        tr, en = morph["tr"], morph["en"]
        alt = lambda items: _alts(_suffix_re(s) for s in items)  # noqa: E731
        self.tr_neg = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['negation'] + tr['ability_negation'])})[a-z]{{0,6}}$")
        self.tr_future = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['future'])})[a-z]{{0,6}}$")
        self.tr_present = re.compile(rf"^[a-z]+(?:{alt(tr['present'])})[a-z]{{0,6}}$")
        self.tr_ability = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['ability'])})[a-z]{{0,6}}$")
        self.tr_aorist = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['aorist'])})(?:{alt(tr['person'])})$")
        self.tr_past = re.compile(rf"^([a-z]{{2,}})(?:{alt(tr['past'])})(?:{alt(tr['past_tail'])})?$")
        self.tr_reported = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['reported_past'])})(?:{alt(tr['reported_tail'])})?$")
        self.tr_negators = {fold(w) for w in tr["negators"]}
        # 'değildir', 'yoktur', 'değiliz': a negator with a copula or person ending; 'yoklama' / 'yoksa' are not.
        self.tr_negator_re = re.compile(rf"^(?:{_alts(re.escape(w) for w in self.tr_negators)})"
                                        rf"(?:{alt(tr['negator_tail'])})?$")
        # 'vermem', 'etmem' (I won't): only as the last word of a clause, since 'ödemem' / 'gelmem gerek' are nouns.
        self.tr_neg_final = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['negation_final'])})$")
        # A bare future participle ('gelecek hafta', 'edilecek tutar') before a noun is not the finite verb.
        self.tr_participle = re.compile(rf"^[a-z]{{2,}}(?:{alt(tr['future'][:1])})$")
        self.tr_coordinators = {fold(w) for w in tr["coordinators"]}
        self.tr_neg_after = {fold(w) for w in tr["negating_after"]}
        self.tr_soft = {fold(w) for w in tr["soft_negators"]}
        self.tr_question = {fold(w) for w in tr["question"]}
        self.tr_open = [[_tr_variants([w]) for w in fold(p).split()] for p in tr["open"]]
        self.tr_request = [fold(w) for w in tr["request"]]
        self.tr_sentence_open = {fold(w) for w in tr["sentence_open"]}
        self.tr_breaks = {fold(w) for w in tr["clause_breaks"]}
        self.tr_not_verbs = {fold(w) for w in tr["not_verbs"]}
        endings = tr["stem_suffixes"] + tr["person"] + tr["negation"] + tr["ability_negation"] + tr["future"] + \
            tr["present"] + tr["past"] + tr["reported_past"]
        self.tr_strip = [re.compile(rf"(?:{_suffix_re(s)})$") for s in sorted(set(endings), key=len, reverse=True)]

        self.en_negators = {fold(w) for w in en["negators"]}
        self.en_soft = {fold(w) for w in en["soft_negators"]}
        self.en_neg_before = [fold(w).split() for w in en["negating_before"]]
        self.en_neg_after = [fold(w).split() for w in en["negating_after"]]
        self.en_ellipsis = {fold(w) for w in en["ellipsis"]}
        self.en_progressive = {fold(w) for w in en["progressive"]}
        self.en_future = [fold(w).split() for w in en["future"]]
        self.en_done = {fold(w) for w in en["done"]}
        self.en_past = {fold(w) for w in en["past_verbs"] + en["irregular_past"]}
        self.en_open = [fold(w).split() for w in en["open"]]
        self.en_request = [fold(w) for w in en["request"]]
        self.en_sentence_open = {fold(w) for w in en["sentence_open"]}
        self.en_breaks = {fold(w) for w in en["clause_breaks"]}
        self.lemmas = {fold(k): [fold(f) for f in v] for k, v in en["lemmas"].items() if isinstance(v, list)}
        self.lemma_of = {f: k for k, forms in self.lemmas.items() for f in forms}

        self.concepts = {}
        self.phrases = {lang: [] for lang in LANGUAGES}  # [(concept, [(regex, gap)])], for _find
        for name, entry in table["concepts"].items():
            self.concepts[name] = {
                "kind": entry.get("kind", "info"),
                "label": entry.get("label") if isinstance(entry.get("label"), dict) else {},
                "tr": [self._phrase(p, "tr") for p in entry.get("tr", [])],
                "en": [self._phrase(p, "en") for p in entry.get("en", [])],
            }
            for lang in LANGUAGES:
                self.phrases[lang] += [(name, [(self._slot_re(o, lang), gap) for o, gap in phrase])
                                       for phrase in self.concepts[name][lang] if phrase]
        self.tables = {kind: {fold(w): v for lang in LANGUAGES for w, v in table[kind].get(lang, {}).items()}
                       for kind in ("months", "weekdays", "numbers", "relative")}
        self.words_of = {kind: [w for lang in LANGUAGES for w in table[kind].get(lang, {})]
                         for kind in ("months", "weekdays", "numbers", "relative")}
        # Every Turkish base word the table knows, by its surface forms: "taleb" (talebiniz) -> "talep".
        bases = [o for entry in table["concepts"].values() for p in entry.get("tr", []) for part in str(p).split()
                 if not part.startswith("~") for o in part.split("|") if o] + list(detect["tr"]["stems"])
        self.tr_bases = {}
        for base in sorted(bases, key=len, reverse=True):
            for variant in _tr_variants([fold(base)]):
                self.tr_bases.setdefault(variant, casefold(base))
        self.known_tr_stems = sorted(self.tr_bases, key=len, reverse=True)

    @staticmethod
    def _phrase(text, lang):
        """[(alternatives, gap before the next slot)] from "para|ücret ~2 geri"."""
        slots = []
        for part in str(text).split():
            if re.fullmatch(r"~\d+", part):
                if slots:
                    slots[-1] = (slots[-1][0], int(part[1:]))
                continue
            options = [fold(o) for o in part.split("|") if o]
            if lang == "tr":
                options = _tr_variants(options)
            slots.append((tuple(dict.fromkeys(options)), 0))
        return slots

    def _slot_re(self, options, lang):
        """One slot as a regex matched at the start of a folded token: Turkish stems are prefixes, English words
        are whole words, 'x*' is a prefix and a lemma name stands for all its forms."""
        parts = []
        for option in options:
            if lang == "tr":
                parts.append(re.escape(option))
            elif option.endswith("*"):
                parts.append(re.escape(option[:-1]))
            else:
                parts += [re.escape(f) + "$" for f in self.lemmas.get(option, [option])]
        return re.compile(_alts(parts))


def _tr_variants(options):
    """A Turkish stem with its sound changes: consonant softening ("talep" -> "talebi", "uzat" -> "uzadı") and the
    narrowed vowel before -yor ("incele" -> "inceliyor", "karşıla" -> "karşılıyor")."""
    out = list(options)
    out += [o[:-1] + {"p": "b", "c": "c", "t": "d", "k": "g"}[o[-1]] for o in options if len(o) > 2 and o[-1] in "pctk"]
    out += [o[:-1] + v for o in options if len(o) > 3 and o[-1] in "ea" for v in "iu"]
    return list(dict.fromkeys(out))


def _compile(table):
    try:
        return Lexicon(table)
    except (KeyError, TypeError, ValueError, AttributeError, re.error):
        return Lexicon(copy.deepcopy(DEFAULTS))


def load():
    """The compiled lexicon, cached until lexicon.json changes. A missing or broken file gives the built-in table."""
    path = LEXICON_FILE
    try:
        stat = os.stat(path)
        key = (path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (path, None, None)
    with _lock:
        if _cache["key"] == key and _cache["lex"] is not None:
            return _cache["lex"]
        data = None
        if key[1] is not None:
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = None
        lex = _compile(_normalise_table(data))
        _cache.update(key=key, lex=lex)
        return lex


def table():
    """The normalised lexicon.json content."""
    return load().table


# ---- tables ------------------------------------------------------------------------
def words(kind):
    """Every month / weekday / number / relative-day word of both languages, as written in lexicon.json."""
    return list(load().words_of.get(kind, []))


def value(kind, word):
    """The shared value of a month, weekday, number or relative-day word in either language: ("months", "Ekim'de")
    and ("months", "October") both give 10."""
    text = fold(re.sub(r"'.*$", "", casefold(word)).rstrip("."))
    return load().tables.get(kind, {}).get(text)


def concept_names(kind=""):
    return [name for name, c in load().concepts.items() if not kind or c["kind"] == kind]


def concept_kind(name):
    return load().concepts.get(name, {}).get("kind", "")


def label(name, lang="tr"):
    labels = load().concepts.get(name, {}).get("label", {})
    return labels.get(lang) or labels.get("tr") or name


# ---- stems -------------------------------------------------------------------------
def stem(word, lang=""):
    """The base word: 'siparişinizi' -> 'sipariş', 'refunded' -> 'refund'. Never raises."""
    word = casefold(word).strip("'")
    if not word:
        return ""
    lex = load()
    lang = lang if lang in LANGUAGES else detect_language(word)[0] or "tr"
    plain = fold(word)
    same = len(plain) == len(word)
    if lang == "en":
        if plain in lex.lemma_of:
            return lex.lemma_of[plain]
        base = re.sub(r"n't$|'s$|'ll$|'ve$|'re$|'d$|'m$", "", plain)
        for suffix, repl, keep in (("ies", "y", 3), ("ing", "", 3), ("ed", "", 3), ("es", "", 3), ("s", "", 3)):
            if base.endswith(suffix) and len(base) - len(suffix) >= keep and not base.endswith("ss"):
                return base[: len(base) - len(suffix)] + repl
        return base
    base = re.sub(r"'.*$", "", word)
    plain = fold(base)
    for known in lex.known_tr_stems:
        if len(known) >= 3 and plain.startswith(known):
            return lex.tr_bases[known]
    cut = plain
    for _ in range(4):  # case, possessive, person and tense endings, outermost first
        for suffix in lex.tr_strip:
            m = suffix.search(cut)
            if m and m.start() >= 3:
                cut = cut[: m.start()]
                break
        else:
            break
    return base[: len(cut)] if same else cut


# ---- language ----------------------------------------------------------------------
def scores(text):
    """{'tr': score, 'en': score}: base words and stems, suffix patterns, and Turkish letters as a weak signal."""
    lex = load()
    tr = en = tr_suffix = en_suffix = 0.0
    letters, last = 0, 0
    text = unicodedata.normalize("NFC", str(text or "")).translate(_APOSTROPHES)
    for match in WORD.finditer(text):
        raw = match.group(0)
        # A capitalised word inside a sentence is a name ("Şükrü Yılmaz"): its ending is no evidence of Turkish.
        name = raw[:1].isupper() and last and not re.search(r"[.!?\n]", text[last:match.start()])
        last = match.end()
        token = casefold(raw)
        en_form, plain = token.replace("ı", "i"), fold(token)
        if TURKISH_LETTERS.search(raw):
            letters += 1
        if en_form in lex.words["en"]:
            en += lex.words["en"][en_form]
            continue
        hit = lex.words["tr"].get(token) or lex.tr_ascii.get(plain) or \
            next((v for s, v in lex.tr_stem_prefixes if token.startswith(s) or plain.startswith(s)), 0)
        if hit:
            tr += hit
            continue
        if name:
            continue
        tr_suffix += next((v for pattern, v in lex.tr_suffix if pattern.match(plain)), 0) or \
            (lex.verb_weight if plain.isalpha() and tr_form(plain) else 0)
        if len(plain) >= 4:
            en_suffix += next((v for suffix, v in lex.en_suffix if plain.endswith(suffix)), 0)
    tr += min(tr_suffix, lex.suffix_cap) + min(letters * lex.letter_weight, lex.letter_cap)
    en += min(en_suffix, lex.suffix_cap)
    return {"tr": round(tr, 2), "en": round(en, 2)}


# Common words of other languages that are not Turkish or English words: they only stop a wrong 'tr' or 'en'.
FOREIGN = frozenset("""hola gracias pedido donde dónde está todavía llegado quiero pero por porque mucho los las
ich nicht mein meine ist und wo bitte danke habe bestellung bonjour merci commande où est mon vous votre avec
il mio ordine dove grazie sono arrivato non che""".split())


def detect_language(text):
    """('tr' | 'en' | '', confidence 0-1). '' when the text is too short or too mixed to tell."""
    s = scores(text)
    top = max(s, key=s.get)
    other = s["en" if top == "tr" else "tr"]
    if s[top] < load().min_score or s[top] == other:
        return "", 0.0
    if sum(casefold(w) in FOREIGN for w in WORD.findall(str(text or ""))) >= max(2, s[top]):
        return "", 0.0
    confidence = (s[top] - other) / s[top] * min(1.0, s[top] / 4)
    return top, round(confidence, 2)


# ---- stance ------------------------------------------------------------------------
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
PIECE = re.compile(r"[^\W_]+(?:'[^\W_]+)*|[,;:?]|\s[-–—]\s|[–—]")


def _clauses(sentence, lex, joins=None):
    """Clauses of one sentence as lists of folded tokens: split at , ; : dashes and words like 'ama' / 'because'.
    joins, when given, receives one flag per clause boundary: True when only commas separate the two clauses."""
    out, current, soft = [], [], True
    for piece in PIECE.findall(casefold(sentence)):
        word = fold(piece)
        if not WORD.fullmatch(piece) or word in lex.tr_breaks or word in lex.en_breaks:
            if current:
                out.append(current)
                soft = True
            current = []
            soft = soft and piece == ","
            continue
        if not current and out and joins is not None:
            joins.append(soft)
        current.append(word)
    if current:
        out.append(current)
    return out


def _find(lex, clause, lang):
    """[(concept, start, end, bare)] of the concept phrases in one clause, longest first, never overlapping. bare:
    the last word is the stem alone ("indirim"), so its ending says nothing about tense ("indir-im" is not a verb)."""
    found, used = [], set()
    candidates = []
    for name, phrase in lex.phrases[lang]:
        first = phrase[0][0]
        for start, token in enumerate(clause):
            if first.match(token):
                end = _match_at(phrase, clause, start)
                if end:
                    last = phrase[-1][0].match(clause[end - 1])
                    candidates.append((end - start, start, end, name, last.end() == len(clause[end - 1])))
    for _, start, end, name, bare in sorted(candidates, key=lambda c: (-c[0], c[1])):
        span = set(range(start, end))
        if span & used:
            continue
        used |= span
        found.append((name, start, end, bare))
    return sorted(found, key=lambda f: f[1])


def _match_at(phrase, clause, start):
    """End index of phrase matched at clause[start], or 0."""
    pos = start
    for n, (slot, gap) in enumerate(phrase):
        if pos >= len(clause) or not slot.match(clause[pos]):
            return 0
        if n == len(phrase) - 1:
            return pos + 1
        nxt = phrase[n + 1][0]
        for skip in range(gap + 1):
            k = pos + 1 + skip
            if k < len(clause) and nxt.match(clause[k]):
                pos = k
                break
        else:
            return 0
    return 0


def tr_form(token):
    """'neg' | 'future' | 'present' | 'aorist' | 'past' | 'reported' | '' for one folded Turkish word."""
    lex = load()
    if token in lex.tr_not_verbs:
        return ""
    if lex.tr_neg.match(token):
        return "neg"
    if lex.tr_future.match(token):
        return "future"
    if lex.tr_present.match(token):
        return "present"
    if lex.tr_ability.match(token) or lex.tr_aorist.match(token):
        return "aorist"
    m = lex.tr_past.match(token)
    if m:
        # -DI is -tI only after a voiceless consonant: 'ücreti' (its fee) is a noun, 'etti' / 'edildi' are verbs.
        consonant = token[len(m.group(1))]
        voiceless = m.group(1)[-1] in "pctksfh"
        if (consonant == "t") == voiceless:
            return "past"
    if lex.tr_reported.match(token):
        return "reported"
    return ""


def _has_open(clause, patterns, past_ok):
    for i in range(len(clause)):
        for words in patterns:
            if all(i + k < len(clause) and _prefix_match(w, clause[i + k]) for k, w in enumerate(words)):
                if past_ok or not clause[i].endswith("ed"):
                    return True
    return False


def _prefix_match(pattern, token):
    return token.startswith(pattern[:-1]) if pattern.endswith("*") else token == pattern


def _tr_negator(lex, token):
    return token in lex.tr_negators or bool(lex.tr_negator_re.match(token))


def _tr_verb(lex, scan):
    """(form, negated) of the deciding word in scan, a run of folded tokens that ends a clause; ('', False) if none."""
    for j, token in enumerate(scan):
        if _tr_negator(lex, token):
            return "neg", True
        form = tr_form(token)
        if not form:
            if j == len(scan) - 1 and token not in lex.tr_not_verbs and lex.tr_neg_final.match(token):
                return "neg", True
            continue
        nxt = scan[j + 1] if j + 1 < len(scan) else ""
        if form == "future" and lex.tr_participle.match(token) and nxt and not tr_form(nxt) and \
                not _tr_negator(lex, nxt) and nxt not in lex.tr_coordinators and nxt not in lex.tr_question and \
                any(tr_form(t) or _tr_negator(lex, t) for t in scan[j + 2:]):
            continue  # 'gelecek hafta yapılmayacak': the verb comes at the end
        return form, form == "neg" or (bool(nxt) and _tr_negator(lex, nxt))
    return "", False


def _tr_stance(lex, clause, start, end, sentence_open, verdict=False, bare=False, tail=(), **_):
    """tail: the comma-joined clauses after this one that name no concept ('İade, maalesef, yapılamıyor')."""
    near = clause[end:end + 2]
    request = not verdict and any(t.startswith(r) for t in near for r in lex.tr_request)
    # 'iade yerine indirim' (instead of); 'yerine ulaştı' (reached its place) has a verb next
    if end + 1 < len(clause) and clause[end] in lex.tr_neg_after and not tr_form(clause[end + 1]):
        return "no"
    tam, neg = _tr_verb(lex, clause[end:] if bare else clause[end - 1:])
    context = list(clause)
    for extra in tail:  # Turkish is verb-final: a concept alone in its clause takes the verb of the next one
        if tam:
            break
        context += extra
        tam, neg = _tr_verb(lex, extra)
    if neg or tam == "neg":
        return "no"
    if sentence_open or request or _tr_open(lex, context):
        return "open"
    if tam in ("past", "reported"):
        return "done"
    if tam:
        return "yes"
    return "no" if any(t in lex.tr_soft for t in clause[:end] + context[len(clause):]) else "yes"


def _tr_open(lex, clause):
    for i in range(len(clause)):
        for words in lex.tr_open:
            if all(i + k < len(clause) and any(clause[i + k].startswith(v) for v in w) for k, w in enumerate(words)):
                if tr_form(clause[i + len(words) - 1]) not in ("past", "reported"):
                    return True
    return False


def _en_marker(lex, clause, k):
    token = clause[k]
    if any(words == clause[k:k + len(words)] for words in lex.en_future if len(words) > 1) or \
            any(len(words) == 1 and (token == words[0] or (words[0].startswith("'") and token.endswith(words[0])))
                for words in lex.en_future):
        return "future"
    if token in lex.en_progressive:  # "is being processed" is happening now, not done
        return "now"
    if token in lex.en_done or token.endswith("'ve") or token in lex.en_past:
        return "done"
    return ""


def _en_negator(lex, token):
    return token in lex.en_negators or token.endswith("n't")


def _en_phrase_near(clause, phrases, first, last):
    """True when one of phrases starts at an index in [first, last]."""
    return any(clause[i:i + len(words)] == words for words in phrases for i in range(max(0, first), last + 1))


def _en_stance(lex, clause, start, end, sentence_open, verdict=False, bare=False, before=(), after=(), **_):
    """before: the comma-joined clauses ahead of this one that name no concept, nearest last ('We cannot,
    unfortunately, refund'); after: the next clause when it only negates this one ('..., but we can't')."""
    left, right = range(max(0, start - 5), start), range(end, min(len(clause), end + 4))
    window = [clause[k] for k in list(left) + list(right)] + clause[start + 1:end - 1]  # "grade will not be changed"
    if any(_en_negator(lex, t) for t in window) or ("no" in window and "longer" in window):
        return "no"
    # "instead of a refund", "a refund is out of the question"
    if any(_en_phrase_near(clause, [w], start - len(w) - 2, start - len(w)) for w in lex.en_neg_before) or \
            _en_phrase_near(clause, lex.en_neg_after, end, end + 2):
        return "no"
    near = clause[max(0, start - 3):start] + clause[end:end + 2]
    request = not verdict and any(_prefix_match(r, t) for t in near for r in lex.en_request)
    if sentence_open or request or _has_open(clause, lex.en_open, past_ok=False):
        return "open"
    # A clause left hanging on its negator ("we cannot,"); a lone "not" ("if not,") is no subject plus verb.
    if any(len(c) >= 2 and _en_negator(lex, c[-1]) for c in before) or after:
        return "no"
    markers = [(start - k, _en_marker(lex, clause, k)) for k in left] + \
              [(k - end + 1, _en_marker(lex, clause, k)) for k in right]
    head = clause[end - 1]
    future_left = any(m in ("future", "now") and d <= 3 for d, m in markers[:len(left)])
    if (head.endswith("ed") or head in lex.en_past) and head in lex.lemma_of and not future_left:
        markers.append((0, "done"))
    markers = sorted((d, m) for d, m in markers if m)
    if markers:
        return "done" if markers[0][1] == "done" else "yes"
    if any(len(t) >= 5 and t.endswith("ed") for t in window):
        return "done"
    return "no" if any(t in lex.en_soft for t in clause[:start]) else "yes"


def _en_ellipsis(lex, clause):
    """'we can't', 'I'm afraid not': a clause that only negates the one before it."""
    return any(_en_negator(lex, t) for t in clause) and \
        all(_en_negator(lex, t) or t in lex.en_ellipsis for t in clause)


def _sentence_open(lex, sentence, clauses):
    words = [t for c in clauses for t in c]
    return "?" in sentence or any(t in lex.tr_question or t in lex.tr_sentence_open or t in lex.en_sentence_open
                                  for t in words)


def sentence_claims(text, lang=""):
    """[(concept, stance)] sentence by sentence, in order, without repeats. stance: 'yes' (promised or stated),
    'done' (said to have happened), 'no' (refused or negated) or 'open' (asked, requested or under review).
    lang 'tr' or 'en' uses that language's base words only; '' (default) uses both, for mixed text."""
    lex = load()
    langs = (lang,) if lang in LANGUAGES else LANGUAGES
    out = []
    for sentence in SENTENCE.split(str(text or "")):
        joins = []
        clauses = _clauses(sentence, lex, joins)
        sentence_open = _sentence_open(lex, sentence, clauses)
        found = [{language: _find(lex, clause, language) for language in langs} for clause in clauses]
        bare_clause = [not any(f.values()) for f in found]
        for i, clause in enumerate(clauses):
            # Comma-joined neighbours without a concept of their own may hold this clause's verb or negator.
            tail, k = [], i + 1
            while k < len(clauses) and joins[k - 1] and bare_clause[k]:
                tail.append(clauses[k])
                k += 1
            before, k = [], i - 1
            while k >= 0 and joins[k] and bare_clause[k]:
                before.insert(0, clauses[k])
                k -= 1
            after = i + 1 < len(clauses) and bare_clause[i + 1] and _en_ellipsis(lex, clauses[i + 1])
            claims = []
            for language in langs:
                for name, start, end, bare in found[i][language]:
                    analyse = _tr_stance if language == "tr" else _en_stance
                    verdict = lex.concepts[name]["kind"] == "verdict"
                    claims.append([name, analyse(lex, clause, start, end, sentence_open, verdict, bare, tail=tail,
                                                 before=before, after=after)])
            verdicts = [(n, s) for n, s in claims if lex.concepts[n]["kind"] == "verdict"]
            refused = any(n == "rejection" and s in ("yes", "done") for n, s in verdicts)
            granted = next((s for n, s in verdicts if n == "approval" and s in ("yes", "done")), "")
            for claim in claims:
                if lex.concepts[claim[0]]["kind"] == "verdict":
                    continue
                if refused:
                    claim[1] = "no"
                elif granted and claim[1] != "no":
                    claim[1] = granted
            for name, stance in claims:
                if (name, stance) not in out:
                    out.append((name, stance))
    return out
